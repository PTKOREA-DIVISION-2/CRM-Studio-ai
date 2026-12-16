import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, TypeVar

from pydantic import BaseModel

from crm_ai.config import settings
from crm_ai.core.state import MAIN_SLOT, Option, RunState, SlotState
from crm_ai.llm import failure_reason, llm, retry

logger = logging.getLogger(__name__)

T = TypeVar("T")

OnOption = Callable[[str, Option | None, str | None], Awaitable[None]]


def option_label(angle: str, feedback: str | None) -> str:
    return f"{angle} · 요청: {feedback}" if feedback else angle


def with_feedback(angle: str, feedback: str | None) -> str:
    if not feedback:
        return angle
    return f"{angle}\n\n[사람의 수정 요청 — 위 방향보다 우선해 반드시 반영]\n{feedback}"


class Step(ABC):

    name: ClassVar[str]
    schema: ClassVar[type[BaseModel]]
    angles: ClassVar[list[str]]

    def slots(self, run: RunState) -> list[str]:
        return [MAIN_SLOT]

    @abstractmethod
    def build_context(self, run: RunState, slot: str) -> dict[str, str]:
        ...

    @abstractmethod
    async def generate_option(
        self, run: RunState, slot: str, context: dict[str, str], angle: str, index: int
    ) -> BaseModel:
        ...

    def check_output(self, run: RunState, slot: str, content: BaseModel) -> None:  # noqa: B027
        ...

    def postprocess(self, run: RunState, slot: str, content: BaseModel) -> list[str]:
        return []

    async def generate_slot(
        self, run: RunState, slot: str, feedback: str | None = None, on_option: OnOption | None = None
    ) -> SlotState:
        context = self.build_context(run, slot)
        angles = [self.angles[i % len(self.angles)] for i in range(settings.num_options)]
        jobs = [
            (
                option_label(angle, feedback),
                lambda i=i, angle=angle: self.generate_option(run, slot, context, with_feedback(angle, feedback), i),
            )
            for i, angle in enumerate(angles)
        ]
        return await self.collect_options(run, slot, jobs, on_option)

    async def collect_options(
        self,
        run: RunState,
        slot: str,
        jobs: list[tuple[str, Callable[[], Awaitable[BaseModel]]]],
        on_option: OnOption | None = None,
    ) -> SlotState:
        done: list[Option] = []
        failures: list[str] = []

        async def one(index: int, label: str, make: Callable[[], Awaitable[BaseModel]]) -> None:
            try:
                content = await self.with_retry(make, f"{slot} 안 {index + 1}")
            except Exception as e:
                failures.append(f"안 {index + 1}: {failure_reason(e)}")
                logger.warning("%s/%s 안 %d 끝내 실패: %s", self.name, slot, index + 1, failures[-1])
                if on_option:
                    await on_option(slot, None, failures[-1])
                raise
            option = self.make_option(run, slot, label, content)
            done.append(option)
            if on_option:
                await on_option(slot, option, None)

        results = await asyncio.gather(*(one(i, label, make) for i, (label, make) in enumerate(jobs)), return_exceptions=True)
        if not done:
            raise next(r for r in results if isinstance(r, BaseException))
        return SlotState(options=done, failures=failures)

    async def with_retry(self, make: Callable[[], Awaitable[T]], what: str) -> T:
        return await retry(make, f"{self.name}/{what}")

    async def generate(
        self, run: RunState, slots: list[str], feedback: str | None = None, on_option: OnOption | None = None
    ) -> dict[str, SlotState]:
        try:
            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(self.generate_slot(run, slot, feedback, on_option)) for slot in slots]
        except BaseExceptionGroup as group:
            raise group.exceptions[0] from group
        return {slot: task.result() for slot, task in zip(slots, tasks)}

    def make_option(self, run: RunState, slot: str, angle: str, content: BaseModel) -> Option:
        warnings = self.postprocess(run, slot, content)
        return Option(angle=angle, content=content.model_dump(), warnings=warnings)

    def make_edited_option(self, run: RunState, slot: str, angle: str, edited: dict[str, Any]) -> Option:
        content = self.schema.model_validate(edited)
        self.check_output(run, slot, content)
        return self.make_option(run, slot, angle, content)


class TextStep(Step):

    prompt_name: ClassVar[str]

    @abstractmethod
    def mock_option(self, run: RunState, slot: str, angle: str, index: int) -> BaseModel:
        ...

    async def generate_option(
        self, run: RunState, slot: str, context: dict[str, str], angle: str, index: int
    ) -> BaseModel:
        return await llm.structured(
            self.schema,
            self.prompt_name,
            {**context, "angle": angle},
            mock=lambda: self.mock_option(run, slot, angle, index),
            check=lambda content: self.check_output(run, slot, content),
            what=f"{self.name}/{slot} 안 {index + 1}",
        )
