from statistics import mean
from typing import Any

from crm_ai.core.domain import pod_rules
from crm_ai.core.state import RunInput, RunState
from crm_ai.steps.copy import (
    BODY_MAX,
    HEADLINE_MAX,
    CopyOption,
    check_copy,
    copy_sources,
    missing_conditions,
    unsourced_claims,
    unsourced_numbers,
)
from crm_ai.steps.image import ImageBrief, check_brief
from crm_ai.steps.pod import PodOption, check_pod_plan

_COPY_WARNING_KINDS = {
    "copy.unsourced_factcheck": "입력 스펙에 없는 근거",
    "copy.missing_scene": "타겟 사용 장면이 없습니다",
    "copy.headline_type_violations": "헤드카피 구조 유형을",
    "copy.headline_type_overuse": "같은 헤드카피 유형을",
    "copy.order_mismatch": "Pod 순서가 ①에서 고른 순서와 다릅니다",
}

METRIC_DIRECTION: dict[str, int] = {
    "pod.options": +1,
    "pod.failures": -1,
    "pod.warnings": -1,
    "pod.layout_kinds": +1,
    "pod.unique_orders": +1,
    "pod.unique_layout_sequences": +1,
    "copy.options": +1,
    "copy.failures": -1,
    "copy.warnings": -1,
    "copy.headline_over": -1,
    "copy.body_over": -1,
    "copy.unsourced_numbers": -1,
    "copy.unsourced_claims": -1,
    "copy.missing_conditions": -1,
    **{name: -1 for name in _COPY_WARNING_KINDS},
    "copy.headline_types": +1,
    "copy.ending_dup_rate": -1,
    "copy.scene_rate": +1,
    "copy.headline_len": 0,
    "copy.body_len": 0,
    "brief.warnings": -1,
    "brief.prompt_len": 0,
    "time.pod_sec": 0,
    "time.copy_sec": 0,
    "time.brief_sec": 0,
    "judge.overall": +1,
    "judge.타겟 적합": +1,
    "judge.소구 강도": +1,
    "judge.자연스러움": +1,
    "judge.다양성": +1,
    "judge.정보 밀도": +1,
    "error": -1,
}


def pod_option_metrics(content: dict[str, Any], run_input: RunInput) -> dict[str, float]:
    plan = PodOption.model_validate(content)
    return {
        "pod.warnings": len(check_pod_plan(plan, run_input.pod_names)),
        "pod.layout_kinds": len({item.layout for item in plan.items}),
    }


def pod_slot_metrics(options: list[dict[str, Any]], run_input: RunInput) -> dict[str, float]:
    plans = [PodOption.model_validate(o) for o in options]
    return {
        "pod.unique_orders": len({tuple(i.pod for i in p.items) for p in plans}),
        "pod.unique_layout_sequences": len({tuple(i.layout for i in p.items) for p in plans}),
    }


def copy_option_metrics(content: dict[str, Any], run: RunState, plan_pods: list[str]) -> dict[str, float]:
    copy = CopyOption.model_validate(content)
    sources = copy_sources(run)
    warnings = check_copy(copy.model_copy(deep=True), plan_pods, sources)
    metrics: dict[str, float] = {
        "copy.warnings": len(warnings),
        "copy.headline_over": sum(len(p.headline) > HEADLINE_MAX for p in copy.pods),
        "copy.body_over": sum(len(p.body) > BODY_MAX for p in copy.pods),
        "copy.unsourced_numbers": sum(
            len(unsourced_numbers(f"{p.headline} {p.body}", sources.get(p.pod, ""))) for p in copy.pods
        ),
        "copy.unsourced_claims": sum(
            len(unsourced_claims(f"{p.headline} {p.body}", sources.get(p.pod, ""))) for p in copy.pods
        ),
        "copy.missing_conditions": sum(
            len(missing_conditions(p.headline, p.body, sources.get(p.pod, ""))) for p in copy.pods
        ),
        "copy.headline_types": len({p.headline_type for p in copy.pods}),
        "copy.ending_dup_rate": 1 - len({p.ending_order for p in copy.pods}) / len(copy.pods) if copy.pods else 0,
        "copy.scene_rate": mean(
            not any(f"[{p.pod}]" in w and _COPY_WARNING_KINDS["copy.missing_scene"] in w for w in warnings)
            for p in copy.pods
        )
        if copy.pods
        else 0,
        "copy.headline_len": mean(len(p.headline) for p in copy.pods) if copy.pods else 0,
        "copy.body_len": mean(len(p.body) for p in copy.pods) if copy.pods else 0,
    }
    for name, marker in _COPY_WARNING_KINDS.items():
        metrics[name] = sum(marker in w for w in warnings)
    return metrics


def brief_metrics(brief: dict[str, Any], prompt: str, layout: str, run_input: RunInput) -> dict[str, float]:
    parsed = ImageBrief.model_validate(brief)
    return {
        "brief.warnings": len(check_brief(parsed, layout, run_input.color_list, run_input.mood)),
        "brief.prompt_len": len(prompt),
    }


def average(rows: list[dict[str, float]]) -> dict[str, float]:
    names = dict.fromkeys(name for row in rows for name in row)
    return {name: mean(row[name] for row in rows if name in row) for name in names}


def rule_reference(run_input: RunInput) -> dict[str, int]:
    rules = pod_rules(len(run_input.pods))
    return {
        "pods": rules.count,
        "min_moved": rules.min_moved,
        "min_layouts": rules.min_layouts,
        "min_headline_types": rules.min_headline_types,
    }
