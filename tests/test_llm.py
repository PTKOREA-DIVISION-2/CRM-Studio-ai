import asyncio

import pytest
from pydantic import BaseModel

from crm_ai import llm as llm_module
from crm_ai.config import settings
from crm_ai.llm import LLMClient, llm
from crm_ai.steps import copy as copy_step
from crm_ai.steps.copy import CopyOption, FactCheck, PodCopy


class Answer(BaseModel):
    value: int


class FakeModel:
    def __init__(self, answers: list[object]) -> None:
        self.answers = answers
        self.calls = 0

    def with_structured_output(self, schema, method):
        return self

    async def ainvoke(self, messages):
        answer = self.answers[self.calls]
        self.calls += 1
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def real_provider(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(llm_module.asyncio, "sleep", no_sleep)


def client_with(answers: list[object]) -> tuple[LLMClient, FakeModel]:
    model = FakeModel(answers)
    return LLMClient(model), model


def test_mock_mode_uses_example():
    assert asyncio.run(llm.structured(Answer, [], mock=lambda: Answer(value=7))).value == 7


def test_mock_mode_without_example_fails():
    with pytest.raises(RuntimeError):
        asyncio.run(llm.structured(Answer, []))


def test_check_failure_is_retried(real_provider):
    client, model = client_with([Answer(value=1), Answer(value=2)])

    def check(answer: Answer) -> None:
        if answer.value < 2:
            raise ValueError("too small")

    result = asyncio.run(client.structured(Answer, [], check=check, attempts=3))
    assert result.value == 2 and model.calls == 2


def test_permanent_error_is_not_retried(real_provider):
    client, model = client_with([PermissionError(), Answer(value=1)])
    with pytest.raises(PermissionError):
        asyncio.run(client.structured(Answer, [], attempts=3))
    assert model.calls == 1


def test_single_attempt_by_default(real_provider):
    client, model = client_with([TimeoutError(), Answer(value=1)])
    with pytest.raises(TimeoutError):
        asyncio.run(client.structured(Answer, []))
    assert model.calls == 1


def _copy() -> CopyOption:
    return CopyOption(
        pods=[
            PodCopy(
                pod="디자인",
                eyebrow="디자인",
                headline="세상에서 가장 완벽한 최고의 폴더블 디자인입니다",
                headline_type="a",
                body="역대 최고의 압도적인 디자인. 누구보다 완벽한 경험을 해 보세요. 지금 바로 만나 보세요.",
                ending_order="습니다→보세요→보세요",
                factcheck=[FactCheck(expression="디자인", source="디자인")],
            )
        ],
        rationale="",
    )


def test_polish_failure_keeps_copy(real_provider, monkeypatch):
    calls = 0

    async def broken(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("모델 오류")

    monkeypatch.setattr(copy_step.llm, "structured", broken)
    copy = _copy()
    before = copy.model_dump()
    asyncio.run(copy_step.polish_copy(copy, {"디자인": "접었을 때 두께 8.9mm"}))
    assert calls >= 2
    assert copy.model_dump() == before
