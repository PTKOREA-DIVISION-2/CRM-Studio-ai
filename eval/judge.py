import asyncio
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from crm_ai.config import settings
from crm_ai.core.state import RunInput
from crm_ai.llm import ATTEMPTS, RETRY_BACKOFF, build_chat_model, is_retryable

JUDGE_DIR = Path(__file__).resolve().parent / "judges"
CRITERIA = ["타겟 적합", "소구 강도", "자연스러움", "다양성", "정보 밀도"]
DEFAULT_JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "gemini-3.1-pro-preview")


class Criterion(BaseModel):
    name: str = Field(description="기준 이름 그대로")
    quote: str = Field(description="근거가 된 카피 구절 그대로")
    reason: str = Field(description="이유 한두 문장")
    score: int = Field(ge=1, le=5)


class CopyJudgement(BaseModel):
    criteria: list[Criterion] = Field(description="5개 기준, 프롬프트의 순서대로")
    overall: int = Field(ge=1, le=5)


class PairwiseJudgement(BaseModel):
    reason: str = Field(description="두 안의 결정적 차이 2~3문장")
    winner: Literal["A", "B", "tie"]


def load_judge_prompt(name: str) -> ChatPromptTemplate:
    text = (JUDGE_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, body = text.split("## system", 1)
    system, human = body.split("## human", 1)
    return ChatPromptTemplate.from_messages([("system", system.strip()), ("human", human.strip())])


@lru_cache
def _judge_model(model: str, temperature: float) -> BaseChatModel:
    if settings.llm_provider != "vertex":
        raise RuntimeError("LLM 심사는 회사 GCP Vertex(LLM_PROVIDER=vertex)로만 돌린다")
    return build_chat_model().model_copy(update={"model": model, "temperature": temperature})


@lru_cache
def _slots() -> asyncio.Semaphore:
    return asyncio.Semaphore(settings.llm_concurrency)


async def _ask(prompt: str, schema: type[BaseModel], variables: dict[str, str], model: str, temperature: float) -> Any:
    chain = load_judge_prompt(prompt) | _judge_model(model, temperature).with_structured_output(
        schema, method="json_schema"
    )
    for attempt in range(1, ATTEMPTS + 1):
        try:
            async with _slots():
                return await asyncio.wait_for(chain.ainvoke(variables), settings.llm_timeout * 2)
        except Exception as e:
            if attempt == ATTEMPTS or not is_retryable(e):
                raise
            await asyncio.sleep(RETRY_BACKOFF * attempt)
    raise AssertionError("unreachable")


def format_specs(run_input: RunInput) -> str:
    return "\n".join(f"- {pod.name}: {pod.spec.strip() or '(스펙 미입력)'}" for pod in run_input.pods)


def format_copy(copy: dict[str, Any]) -> str:
    return "\n".join(
        f"{i}. [{p['pod']}] (헤드 유형 {p.get('headline_type', '?')}) 헤드: {p['headline']}\n   바디: {p['body']}"
        for i, p in enumerate(copy["pods"], 1)
    )


def _base_vars(run_input: RunInput) -> dict[str, str]:
    return {
        "persona": run_input.persona,
        "mood": run_input.mood,
        "product_name": run_input.product_name,
        "specs": format_specs(run_input),
    }


async def score_copy(
    run_input: RunInput, copy: dict[str, Any], model: str = DEFAULT_JUDGE_MODEL, temperature: float = 0.0
) -> dict[str, Any]:
    if settings.llm_provider == "mock":
        result = CopyJudgement(
            criteria=[Criterion(name=c, quote="", reason="[mock] 모델을 부르지 않은 가짜 판정", score=3) for c in CRITERIA],
            overall=3,
        )
    else:
        result = await _ask("copy_judge", CopyJudgement, {**_base_vars(run_input), "copy": format_copy(copy)}, model, temperature)
    scores: dict[str, float] = {"overall": result.overall}
    for c in result.criteria:
        if c.name in CRITERIA:
            scores[c.name] = c.score
    return {
        "scores": scores,
        "criteria": [c.model_dump() for c in result.criteria],
        "model": model,
        "mock": settings.llm_provider == "mock",
    }


async def compare_copies(
    run_input: RunInput,
    before: dict[str, Any],
    after: dict[str, Any],
    model: str = DEFAULT_JUDGE_MODEL,
    temperature: float = 0.0,
) -> dict[str, Any]:
    if settings.llm_provider == "mock":
        first = second = PairwiseJudgement(reason="[mock] 모델을 부르지 않은 가짜 판정", winner="tie")
    else:
        base = _base_vars(run_input)
        first, second = await asyncio.gather(
            _ask(
                "copy_pairwise",
                PairwiseJudgement,
                {**base, "copy_a": format_copy(before), "copy_b": format_copy(after)},
                model,
                temperature,
            ),
            _ask(
                "copy_pairwise",
                PairwiseJudgement,
                {**base, "copy_a": format_copy(after), "copy_b": format_copy(before)},
                model,
                temperature,
            ),
        )
    votes = [
        {"A": "before", "B": "after"}.get(first.winner, "tie"),
        {"A": "after", "B": "before"}.get(second.winner, "tie"),
    ]
    winner = votes[0] if votes[0] == votes[1] else "tie"
    return {
        "winner": winner,
        "votes": votes,
        "reasons": [first.reason, second.reason],
        "model": model,
        "mock": settings.llm_provider == "mock",
    }
