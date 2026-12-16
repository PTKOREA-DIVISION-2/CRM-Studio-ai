import asyncio

import httpx
import pytest
from conftest import fold_input
from pydantic import BaseModel, ValidationError

from crm_ai import llm
from crm_ai.core.domain import pod_rules
from crm_ai.core.state import RunInput
from crm_ai.llm import DuplicateOption, is_retryable
from crm_ai.steps import STEPS
from crm_ai.steps.copy import missing_conditions, split_sentences, unsourced_claims, unsourced_numbers
from crm_ai.steps.pod import PodOption, check_pod_plan


@pytest.mark.parametrize(
    ("n", "expected"),
    [
        (1, (0, 1, 1, 2)),
        (2, (2, 2, 2, 2)),
        (5, (3, 4, 4, 2)),
        (10, (6, 5, 5, 2)),
    ],
)
def test_pod_rules(n, expected):
    r = pod_rules(n)
    assert (r.min_moved, r.min_layouts, r.min_headline_types, r.max_same_headline_type) == expected


BASE = ["디자인", "디스플레이", "성능", "카메라", "Now nudge"]


def _plan(pairs):
    return PodOption.model_validate({"target_summary": "-", "items": [{"pod": p, "layout": lay, "reason": "-"} for p, lay in pairs], "rationale": "-"})


def test_check_pod_plan_ok():
    plan = _plan([("성능", "L1"), ("카메라", "L2"), ("디자인", "L3"), ("디스플레이", "L4"), ("Now nudge", "L5")])
    assert check_pod_plan(plan, BASE) == []


def test_check_pod_plan_warnings():
    plan = _plan([("디자인", "L1"), ("디스플레이", "L1"), ("성능", "L2"), ("카메라", "L3"), ("Now nudge", "L2")])
    warnings = check_pod_plan(plan, BASE)
    assert any("위치가 바뀐 Pod가 0개" in w for w in warnings)
    assert any("연속" in w for w in warnings)
    assert any("3종만" in w for w in warnings)


def test_check_pod_plan_missing_pod():
    plan = _plan([("디자인", "L1"), ("성능", "L2"), ("카메라", "L3"), ("Now nudge", "L4"), ("디자인", "L5")])
    assert any("한 번씩 들어 있지 않습니다" in w for w in check_pod_plan(plan, BASE))



BATTERY = "음악 재생 최대 6시간(충전 케이스와 함께 사용 시 최대 26시간)"


def test_missing_conditions_catches_dropped_condition():
    assert missing_conditions("하루 종일 음악", "ANC ON 기준 최대 26시간 음악을 들어보세요.", BATTERY)
    assert not missing_conditions("하루 종일 음악", "충전 케이스와 함께 쓰면 최대 26시간 들을 수 있어요.", BATTERY)
    assert not missing_conditions("음악 6시간", "한 번 충전으로 최대 6시간 들을 수 있어요.", BATTERY)


def test_unsourced_numbers():
    assert unsourced_numbers("80시간", "8시간") == ["80"]
    assert unsourced_numbers("3,000nits", "3000nits") == []
    assert unsourced_numbers("4,800mAh 배터리", "4,800mAh") == []


def test_unsourced_claims():
    assert unsourced_claims("배터리 걱정 없이 하루 종일", "4,800mAh") != []
    assert unsourced_claims("배터리 걱정 없이 하루 종일", "배터리 걱정 없는 4,800mAh, 하루 종일 사용") == []


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("가볍습니다. 얇습니다.", 2),
        ("두께 19.8%가 줄었어요. One UI 8.5를 담았어요.", 2),
        ("±0.5℃까지 지켜요! 정말요?", 2),
        ("마침표 없음", 1),
    ],
)
def test_split_sentences_keeps_decimals(text, count):
    assert len(split_sentences(text)) == count




def test_empty_spec_is_instruction_not_placeholder():
    pods = fold_input()["pods"]
    pods[1]["spec"] = ""
    text = RunInput.model_validate(fold_input(pods=pods)).format()
    assert "입력 데이터 없음" not in text
    assert f"{pods[1]['name']} : 스펙 미입력" in text


def test_run_input_rejects_duplicate_pods():
    pods = fold_input()["pods"]
    pods[1]["name"] = pods[0]["name"]
    with pytest.raises(ValidationError):
        RunInput.model_validate(fold_input(pods=pods))


class _Schema(BaseModel):
    x: int


def _validation_error() -> ValidationError:
    try:
        _Schema.model_validate({"x": "nope"})
    except ValidationError as e:
        return e
    raise AssertionError


@pytest.mark.parametrize(
    ("error", "retry"),
    [
        (TimeoutError(), True),
        (ConnectionError(), True),
        (httpx.ConnectError("x"), True),
        (_validation_error(), True),
        (DuplicateOption("겹침"), True),
        (FileNotFoundError("제품 사진 없음"), False),
        (PermissionError(), False),
        (RuntimeError("안전 필터"), False),
    ],
)
def test_is_retryable(error, retry):
    assert is_retryable(error) is retry


def test_with_retry_stops_on_permanent_error(monkeypatch):
    sleeps: list[float] = []

    async def no_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    step = STEPS["copy"]
    calls = 0

    async def permanent():
        nonlocal calls
        calls += 1
        raise FileNotFoundError("제품 사진 없음")

    async def flaky():
        nonlocal calls
        calls += 1
        raise TimeoutError

    with pytest.raises(FileNotFoundError):
        asyncio.run(step.with_retry(permanent, "x"))
    assert calls == 1 and sleeps == []

    calls = 0
    with pytest.raises(TimeoutError):
        asyncio.run(step.with_retry(flaky, "x"))
    assert calls == llm.ATTEMPTS and sleeps == [5, 10]
