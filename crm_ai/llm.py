import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TypeVar, cast

import httpx
from google.genai import errors as genai_errors
from langchain_core.exceptions import ModelError, ModelRateLimitError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from crm_ai.config import settings
from crm_ai.core.prompts import load_prompt

logger = logging.getLogger(__name__)

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)

ATTEMPTS = 3
RETRY_BACKOFF = 5


class DuplicateOption(ValueError):
    pass


def _api_code(error: BaseException) -> int | None:
    for e in (error, error.__cause__):
        if isinstance(e, genai_errors.APIError):
            return e.code
    return None


def is_rate_limited(error: BaseException) -> bool:
    return isinstance(error, ModelRateLimitError) or _api_code(error) == 429


def is_retryable(error: BaseException) -> bool:
    if isinstance(error, ModelError):
        return error.is_retryable
    if (code := _api_code(error)) is not None:
        return code == 429 or code >= 500
    if isinstance(error, TimeoutError | ConnectionError | httpx.TransportError):
        return True
    return isinstance(error, ValueError)


def failure_reason(error: BaseException) -> str:
    text = str(error)
    if isinstance(error, TimeoutError | asyncio.TimeoutError):
        return "응답 시간 초과 (모델이 오래 응답하지 않음)"
    if is_rate_limited(error):
        return "모델 사용량 초과(429) — 잠시 뒤 다시 생성"
    if "이미지가 생성되지 않았습니다" in text:
        return f"{text[:150]} (안전 필터나 연출 문제일 수 있음)"
    return f"모델이 안을 만들지 못했습니다\n{text[:200] or type(error).__name__}"


async def retry(make: Callable[[], Awaitable[T]], what: str, attempts: int = ATTEMPTS) -> T:
    for attempt in range(1, attempts + 1):
        try:
            return await make()
        except Exception as e:
            if attempt == attempts or not is_retryable(e):
                raise
            logger.warning("%s 실패, 다시 시도합니다 (%d/%d)", what, attempt, attempts, exc_info=True)
            if not isinstance(e, DuplicateOption):
                await asyncio.sleep(RETRY_BACKOFF * attempt)
    raise AssertionError("unreachable")


def build_chat_model() -> BaseChatModel:
    if settings.llm_provider == "vertex":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.vertex_text_model,
            vertexai=True,
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            temperature=settings.llm_temperature,
            thinking_level=settings.vertex_thinking_level,
            max_retries=0,
        )

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key="EMPTY",
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout,
        max_retries=0,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}} if settings.llm_disable_thinking else None,
    )


class LLMClient:
    def __init__(self, model: BaseChatModel | None = None) -> None:
        self._model = model
        self._slots: asyncio.Semaphore | None = None

    @property
    def is_mock(self) -> bool:
        return settings.llm_provider == "mock"

    @property
    def model_name(self) -> str:
        return settings.vertex_text_model if settings.llm_provider == "vertex" else settings.llm_model

    def _chat_model(self) -> BaseChatModel:
        if self._model is None:
            self._model = build_chat_model()
        return self._model

    def _limit(self) -> asyncio.Semaphore:
        if self._slots is None:
            self._slots = asyncio.Semaphore(settings.llm_concurrency)
        return self._slots

    async def structured(
        self,
        schema: type[M],
        prompt: str | Sequence[BaseMessage],
        variables: dict[str, str] | None = None,
        *,
        mock: Callable[[], M] | None = None,
        check: Callable[[M], None] | None = None,
        timeout: float | None = None,
        attempts: int = 1,
        what: str | None = None,
    ) -> M:
        label = what or schema.__name__
        if self.is_mock:
            if mock is None:
                raise RuntimeError(f"mock 모드에서 쓸 예시가 없습니다: {label}")
            return mock()
        messages = load_prompt(prompt).format_messages(**(variables or {})) if isinstance(prompt, str) else list(prompt)
        model = self._chat_model().with_structured_output(schema, method="json_schema")

        async def once() -> M:
            async with self._limit():
                result = cast(M, await asyncio.wait_for(model.ainvoke(messages), timeout or settings.llm_timeout))
            if check:
                check(result)
            return result

        return await retry(once, label, attempts)


llm = LLMClient()
