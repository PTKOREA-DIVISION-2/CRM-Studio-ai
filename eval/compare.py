import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from crm_ai.config import settings
from eval import judge as judges
from eval.metrics import METRIC_DIRECTION
from eval.run_eval import load_inputs

KEY_METRICS = ["pod.warnings", "copy.warnings", "copy.unsourced_claims", "copy.missing_conditions", "brief.warnings", "judge.overall"]
EPS = 1e-9


def load(folder: Path) -> dict[str, Any]:
    if not (folder / "metrics.json").exists():
        sys.exit(f"eval 결과 폴더가 아닙니다 (metrics.json 없음): {folder}")
    runs = {}
    for path in sorted((folder / "runs").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        runs[(record["input"], record["repeat"])] = record
    return {
        "name": folder.name,
        "meta": json.loads((folder / "meta.json").read_text(encoding="utf-8")),
        "metrics": json.loads((folder / "metrics.json").read_text(encoding="utf-8")),
        "runs": runs,
    }


def verdict(name: str, before: float | None, after: float | None, noise: float = 0.0) -> str:
    if before is None or after is None:
        return "—"
    direction = METRIC_DIRECTION.get(name, 0)
    diff = after - before
    if abs(diff) < EPS or direction == 0:
        return "=" if abs(diff) < EPS else "참고"
    if abs(diff) <= noise:
        return "잡음 범위"
    return "개선" if diff * direction > 0 else "**악화**"


def fmt(value: float | None, spread: float | None = None) -> str:
    if value is None:
        return "—"
    text = f"{value:.2f}"
    return f"{text} ±{spread:.2f}" if spread else text


def metric_table(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    ma, mb = a["metrics"]["overall"], b["metrics"]["overall"]
    sa, sb = a["metrics"].get("spread", {}), b["metrics"].get("spread", {})
    names = [n for n in dict.fromkeys([*ma, *mb]) if not n.startswith("time.")]
    names += [n for n in dict.fromkeys([*ma, *mb]) if n.startswith("time.")]
    lines = ["| 지표 | 이전 | 이후 | 차이 | 판정 |", "|---|---:|---:|---:|---|"]
    for n in names:
        before, after = ma.get(n), mb.get(n)
        diff = f"{after - before:+.2f}" if before is not None and after is not None else "—"
        lines.append(f"| `{n}` | {fmt(before, sa.get(n))} | {fmt(after, sb.get(n))} | {diff} | {verdict(n, before, after, max(sa.get(n, 0), sb.get(n, 0)))} |")
    return lines


def input_table(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    ia, ib = a["metrics"]["inputs"], b["metrics"]["inputs"]
    shown = [m for m in KEY_METRICS if any(m in row for row in [*ia.values(), *ib.values()])]
    lines = ["| 입력 | " + " | ".join(f"`{m}`" for m in shown) + " |", "|---|" + "---:|" * len(shown)]
    for name in dict.fromkeys([*ia, *ib]):
        cells = []
        for m in shown:
            before, after = ia.get(name, {}).get(m), ib.get(name, {}).get(m)
            mark = " ▼" if verdict(m, before, after) == "**악화**" else ""
            cells.append(f"{fmt(before)} → {fmt(after)}{mark}")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return lines


def _score(row: dict[str, float]) -> float:
    return sum(row.get(m, 0) for m in ("pod.warnings", "copy.warnings", "brief.warnings", "error"))


def worst_examples(a: dict[str, Any], b: dict[str, Any], limit: int = 3) -> list[str]:
    ia, ib = a["metrics"]["inputs"], b["metrics"]["inputs"]
    worse = sorted(
        ((_score(ib[n]) - _score(ia[n]), n) for n in ib if n in ia and _score(ib[n]) - _score(ia[n]) > EPS), reverse=True
    )[:limit]
    if not worse:
        return ["경고가 늘어난 입력이 없습니다."]
    lines = []
    for diff, name in worse:
        lines.append(f"**{name}** (단계별 경고 합 {diff:+.2f})")
        record = b["runs"].get((name, 1)) or next(r for (n, _), r in b["runs"].items() if n == name)
        if record.get("error"):
            lines.append(f"- 실패: {record['error']}")
        for stage in ("pod", "copy"):
            slot = record.get(stage)
            if not slot or slot.get("selected") is None:
                continue
            option = slot["options"][slot["selected"]]
            for w in option["warnings"][:5]:
                lines.append(f"- ({stage}) {w}")
            if stage == "copy":
                heads = " / ".join(p["headline"] for p in option["content"]["pods"][:3])
                lines.append(f"- 헤드카피 앞 3개: {heads}")
        lines.append("")
    return lines


def _selected_copy(record: dict[str, Any]) -> dict[str, Any] | None:
    slot = record.get("copy")
    if not slot or slot.get("selected") is None:
        return None
    return slot["options"][slot["selected"]]["content"]


async def pairwise(a: dict[str, Any], b: dict[str, Any], model: str, temperature: float) -> list[dict[str, Any]]:
    inputs = load_inputs()
    pairs = [
        (key, ca, cb)
        for key, ra in a["runs"].items()
        if key in b["runs"] and (ca := _selected_copy(ra)) and (cb := _selected_copy(b["runs"][key]))
    ]
    results = await asyncio.gather(
        *(judges.compare_copies(inputs[key[0]], ca, cb, model, temperature) for key, ca, cb in pairs if key[0] in inputs)
    )
    return [{"input": key[0], "repeat": key[1], **r} for (key, _, _), r in zip(pairs, results)]


def pairwise_lines(results: list[dict[str, Any]]) -> list[str]:
    if not results:
        return ["비교할 카피 쌍이 없습니다."]
    wins = sum(r["winner"] == "after" for r in results)
    losses = sum(r["winner"] == "before" for r in results)
    ties = len(results) - wins - losses
    rate = (wins + 0.5 * ties) / len(results)
    mock = " (mock — 가짜 판정)" if any(r["mock"] for r in results) else ""
    lines = [
        f"새 버전 승 {wins} · 패 {losses} · 무 {ties} / {len(results)}쌍 → 승률(무=0.5) **{rate:.0%}** "
        f"{'통과' if rate >= 0.5 else '**미달**'} (기준 50%){mock}",
        "",
        "| 입력 | 결과 | 1차(A=이전) | 2차(A=이후) |",
        "|---|---|---|---|",
    ]
    label = {"after": "이후 승", "before": "이전 승", "tie": "무"}
    for r in results:
        lines.append(f"| {r['input']} r{r['repeat']} | {label[r['winner']]} | {label[r['votes'][0]]} | {label[r['votes'][1]]} |")
    return lines


def meta_lines(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    ma, mb = a["meta"], b["meta"]
    rows = [
        ("폴더", a["name"], b["name"]),
        ("설명", ma.get("label") or "—", mb.get("label") or "—"),
        ("커밋", ma.get("git_sha", "") + (" (수정 중)" if ma.get("git_dirty") else ""), mb.get("git_sha", "") + (" (수정 중)" if mb.get("git_dirty") else "")),
        ("모델", f"{ma['llm_provider']} {ma['text_model']}", f"{mb['llm_provider']} {mb['text_model']}"),
        ("단계 · 반복", f"{'→'.join(ma['stages'])} · {ma['repeat']}회", f"{'→'.join(mb['stages'])} · {mb['repeat']}회"),
    ]
    lines = ["| | 이전 | 이후 |", "|---|---|---|", *(f"| {k} | {x} | {y} |" for k, x, y in rows)]
    changed = [
        name
        for key in ("prompt_hashes", "judge_prompt_hashes")
        for name in dict.fromkeys([*ma.get(key, {}), *mb.get(key, {})])
        if ma.get(key, {}).get(name) != mb.get(key, {}).get(name)
    ]
    lines += ["", f"바뀐 프롬프트 파일: {', '.join(f'`{n}`' for n in changed) if changed else '없음'}"]
    if ma.get("inputs") != mb.get("inputs"):
        lines.append("주의: 두 결과의 골든 입력 목록이 다릅니다. 전체 평균은 공통 입력끼리 비교한 것이 아닙니다.")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before", type=Path, help="기준 결과 폴더")
    parser.add_argument("after", type=Path, help="새 결과 폴더")
    parser.add_argument("--judge", action="store_true", help="② 선택 카피 A/B 비교 심사 (Vertex, 비용 발생)")
    parser.add_argument("--judge-model", default=judges.DEFAULT_JUDGE_MODEL)
    parser.add_argument("--judge-temperature", type=float, default=0.0)
    parser.add_argument("--out", type=Path, default=None, help="리포트를 파일로도 저장")
    args = parser.parse_args()
    a, b = load(args.before), load(args.after)

    report = [f"# eval 비교: {a['name']} → {b['name']}", "", *meta_lines(a, b), "", "## 전체 지표 (입력별 평균의 평균)", ""]
    report += metric_table(a, b)
    report += ["", "판정: 지표마다 좋은 방향(eval/metrics.py METRIC_DIRECTION) 기준. ±는 반복 간 표준편차이고, 차이가 그 안이면 '잡음 범위'.", ""]
    report += ["## 입력별 핵심 지표 (이전 → 이후, ▼ 악화)", "", *input_table(a, b), ""]
    report += ["## 악화된 입력 대표 예", "", *worst_examples(a, b), ""]
    if args.judge:
        if settings.llm_provider not in ("vertex", "mock"):
            sys.exit("--judge는 LLM_PROVIDER=vertex(회사 GCP)에서만 쓴다 (mock은 가짜 판정)")
        results = asyncio.run(pairwise(a, b, args.judge_model, args.judge_temperature))
        (args.after / f"pairwise_vs_{a['name']}.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        report += [f"## ② 카피 A/B 심사 ({args.judge_model}, 순서를 바꿔 2회 · 둘 다 이겨야 승)", "", *pairwise_lines(results), ""]

    text = "\n".join(report)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
