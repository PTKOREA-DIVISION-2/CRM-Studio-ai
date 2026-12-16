import argparse
import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import pstdev
from typing import Any

from crm_ai.config import settings
from crm_ai.core.prompts import PROMPT_DIR
from crm_ai.core.state import MAIN_SLOT, Option, RunInput, RunState, SlotState
from crm_ai.steps.copy import CopyStep
from crm_ai.steps.image import ImageStep, build_image_prompt, check_brief, normalize_brief
from crm_ai.steps.pod import PodStep
from eval import judge as judges
from eval.metrics import (
    average,
    brief_metrics,
    copy_option_metrics,
    pod_option_metrics,
    pod_slot_metrics,
    rule_reference,
)

EVAL_DIR = Path(__file__).resolve().parent
INPUT_DIR = EVAL_DIR / "inputs"
RESULTS_DIR = EVAL_DIR / "results"
STAGES = ("pod", "copy", "brief")

logger = logging.getLogger("eval")


def load_inputs(names: list[str] | None = None) -> dict[str, RunInput]:
    paths = sorted(INPUT_DIR.glob("*.json"))
    if names:
        wanted = set(names)
        paths = [p for p in paths if p.stem in wanted]
        if missing := wanted - {p.stem for p in paths}:
            sys.exit(f"골든 입력이 없습니다: {', '.join(sorted(missing))}")
    return {p.stem: RunInput.model_validate_json(p.read_text(encoding="utf-8")) for p in paths}


def pick(slot: SlotState) -> int:
    return min(range(len(slot.options)), key=lambda i: len(slot.options[i].warnings))


def _dump_slot(slot: SlotState, metrics: list[dict[str, float]]) -> dict[str, Any]:
    return {
        "selected": slot.selected,
        "failures": slot.failures,
        "options": [{**o.model_dump(), "metrics": m} for o, m in zip(slot.options, metrics)],
    }


async def _briefs(run: RunState, record: dict[str, Any]) -> list[dict[str, float]]:
    step = ImageStep()
    angles = [step.angles[i % len(step.angles)] for i in range(settings.num_options)]
    profile = run.input.product_profile
    rows: list[dict[str, float]] = []
    record["brief"] = {}
    for item in run.selected("pod")["items"]:
        pod, layout = item["pod"], item["layout"]
        briefs = await step.with_retry(lambda pod=pod, layout=layout: step._write_briefs(run, pod, layout, angles, None), f"{pod} 연출안")
        options, metrics = [], []
        for angle, brief in zip(angles, briefs):
            normalize_brief(brief, layout, profile)
            prompt = build_image_prompt(run, pod, layout, brief)
            content = {"brief": brief.model_dump(), "prompt": prompt, "image_url": ""}
            options.append(Option(angle=angle, content=content, warnings=check_brief(brief, layout, run.input.color_list, run.input.mood)))
            metrics.append(brief_metrics(content["brief"], prompt, layout, run.input))
        slot = SlotState(options=options)
        slot.choose(pick(slot))
        run.steps["image"].slots[pod] = slot
        record["brief"][pod] = _dump_slot(slot, metrics)
        rows += metrics
    return rows


async def evaluate(name: str, run_input: RunInput, repeat: int, stages: set[str], judge: dict | None) -> dict[str, Any]:
    now = datetime.now()
    run = RunState(id=f"eval-{name}-r{repeat}", created_at=now, updated_at=now, input=run_input.model_copy(deep=True))
    record: dict[str, Any] = {"input": name, "repeat": repeat, "error": None, "rules": rule_reference(run_input)}
    metrics: dict[str, float] = {}
    try:
        started = time.perf_counter()
        slot = await PodStep().generate_slot(run, MAIN_SLOT)
        metrics["time.pod_sec"] = time.perf_counter() - started
        slot.choose(pick(slot))
        run.steps["pod"].slots[MAIN_SLOT] = slot
        rows = [pod_option_metrics(o.content, run.input) for o in slot.options]
        record["pod"] = _dump_slot(slot, rows)
        metrics |= average(rows) | pod_slot_metrics([o.content for o in slot.options], run.input)
        metrics |= {"pod.options": len(slot.options), "pod.failures": len(slot.failures)}

        if "copy" in stages:
            started = time.perf_counter()
            slot = await CopyStep().generate_slot(run, MAIN_SLOT)
            metrics["time.copy_sec"] = time.perf_counter() - started
            slot.choose(pick(slot))
            run.steps["copy"].slots[MAIN_SLOT] = slot
            plan_pods = [item["pod"] for item in run.selected("pod")["items"]]
            rows = [copy_option_metrics(o.content, run, plan_pods) for o in slot.options]
            record["copy"] = _dump_slot(slot, rows)
            metrics |= average(rows) | {"copy.options": len(slot.options), "copy.failures": len(slot.failures)}

        if "brief" in stages:
            started = time.perf_counter()
            metrics |= average(await _briefs(run, record))
            metrics["time.brief_sec"] = time.perf_counter() - started

        if judge is not None and "copy" in stages:
            result = await judges.score_copy(run.input, run.selected("copy"), **judge)
            record["judge"] = result
            metrics |= {f"judge.{k}": v for k, v in result["scores"].items()}
    except Exception as e:
        logger.exception("%s r%d 실패", name, repeat)
        record["error"] = f"{type(e).__name__}: {e}"
    metrics["error"] = int(record["error"] is not None)
    record["metrics"] = metrics
    return record


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=EVAL_DIR, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _hashes(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:12] for p in sorted(folder.glob("*.md"))}


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_input: dict[str, list[dict[str, float]]] = {}
    for r in records:
        by_input.setdefault(r["input"], []).append(r["metrics"])
    inputs = {name: average(rows) for name, rows in by_input.items()}
    summary: dict[str, Any] = {"overall": average(list(inputs.values())), "inputs": inputs}
    repeats = sorted({r["repeat"] for r in records})
    if len(repeats) > 1:
        per_repeat = [average([r["metrics"] for r in records if r["repeat"] == k]) for k in repeats]
        summary["spread"] = {m: pstdev([row[m] for row in per_repeat if m in row]) for m in summary["overall"]}
    return summary


async def run_all(inputs: dict[str, RunInput], repeat: int, stages: set[str], judge: dict | None, parallel: int) -> list[dict]:
    gate = asyncio.Semaphore(parallel)

    async def one(name: str, run_input: RunInput, k: int) -> dict:
        async with gate:
            record = await evaluate(name, run_input, k, stages, judge)
            status = "실패 " + record["error"] if record["error"] else f"안당 경고 ①{record['metrics'].get('pod.warnings', 0):.1f} ②{record['metrics'].get('copy.warnings', 0):.1f}"
            print(f"  {name} r{k}: {status}", flush=True)
            return record

    return await asyncio.gather(*(one(n, i, k) for k in range(1, repeat + 1) for n, i in inputs.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", default="pod,copy", help="pod,copy,brief 중 쉼표로 (기본 pod,copy). 뒤 단계는 앞 단계를 포함")
    parser.add_argument("--inputs", default="", help="골든 입력 이름(파일명) 쉼표로. 비우면 전부")
    parser.add_argument("--repeat", type=int, default=1, help="입력마다 반복 횟수 (기본 1, 비교용은 2 권장)")
    parser.add_argument("--label", default="", help="이번 실행 설명 (예: 바꾼 프롬프트)")
    parser.add_argument("--judge", action="store_true", help="② 선택 카피를 Vertex 루브릭으로 심사 (비용 발생)")
    parser.add_argument("--judge-model", default=judges.DEFAULT_JUDGE_MODEL)
    parser.add_argument("--judge-temperature", type=float, default=0.0)
    parser.add_argument("--parallel", type=int, default=2, help="동시에 돌리는 입력 수 (모델 호출 수는 LLM_CONCURRENCY가 제한)")
    parser.add_argument("--out", type=Path, default=None, help="결과 폴더 (기본 eval/results/<타임스탬프>)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    stages = {s.strip() for s in args.stage.split(",") if s.strip()}
    if unknown := stages - set(STAGES):
        sys.exit(f"알 수 없는 단계: {', '.join(unknown)}")
    stages = set(STAGES[: max(STAGES.index(s) for s in stages) + 1])
    if args.judge and settings.llm_provider not in ("vertex", "mock"):
        sys.exit("--judge는 LLM_PROVIDER=vertex(회사 GCP)에서만 쓴다 (mock은 가짜 판정)")
    inputs = load_inputs([n.strip() for n in args.inputs.split(",") if n.strip()] or None)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out: Path = args.out or RESULTS_DIR / stamp
    (out / "runs").mkdir(parents=True, exist_ok=False)
    judge = {"model": args.judge_model, "temperature": args.judge_temperature} if args.judge else None
    meta = {
        "timestamp": stamp,
        "label": args.label,
        "git_sha": _git("rev-parse", "--short", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", "--", str(PROMPT_DIR), str(EVAL_DIR / "judges"))),
        "stages": [s for s in STAGES if s in stages],
        "repeat": args.repeat,
        "inputs": list(inputs),
        "llm_provider": settings.llm_provider,
        "text_model": {"vertex": settings.vertex_text_model, "openai": settings.llm_model}.get(settings.llm_provider, "-"),
        "llm_temperature": settings.llm_temperature,
        "num_options": settings.num_options,
        "judge": judge,
        "prompt_hashes": _hashes(PROMPT_DIR),
        "judge_prompt_hashes": _hashes(EVAL_DIR / "judges"),
    }
    print(f"eval: {len(inputs)}개 입력 × {args.repeat}회, 단계 {'→'.join(meta['stages'])}, {settings.llm_provider} → {out}")
    started = time.perf_counter()
    records = asyncio.run(run_all(inputs, args.repeat, stages, judge, args.parallel))
    meta["elapsed_sec"] = round(time.perf_counter() - started, 1)

    for r in records:
        path = out / "runs" / f"{r['input']}__r{r['repeat']}.json"
        path.write_text(json.dumps(r, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    summary = summarize(records)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n완료 {meta['elapsed_sec']}초 · 실패 {sum(r['error'] is not None for r in records)}/{len(records)}")
    for name, value in summary["overall"].items():
        if not name.startswith("time."):
            print(f"  {name:32} {value:8.3f}")
    print(f"\n결과: {out}")


if __name__ == "__main__":
    main()
