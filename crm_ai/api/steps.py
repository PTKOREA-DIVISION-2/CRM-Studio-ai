import asyncio
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from crm_ai.core.state import Option
from crm_ai.schemas import (
    CopyReviseRequest,
    GenerateRequest,
    GenerateResponse,
    ImageEvent,
    ImageReviseRequest,
    OptionsRequest,
    StepName,
    TextStepName,
)
from crm_ai.steps import STEPS
from crm_ai.steps.copy import CopyOption, CopyStep
from crm_ai.steps.image import ImageOption, ImageStep

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/steps", tags=["steps"])


def _failed(what: str, error: Exception) -> HTTPException:
    logger.exception("%s 실패", what)
    return HTTPException(502, str(error) or type(error).__name__)


def _check_slots(step_name: StepName, body: GenerateRequest) -> None:
    allowed = STEPS[step_name].slots(body.run)
    if unknown := [s for s in body.slots if s not in allowed]:
        raise HTTPException(400, f"'{step_name}' 단계에 없는 슬롯입니다: {', '.join(unknown)}")


def _line(event: ImageEvent) -> bytes:
    return (event.model_dump_json(exclude_none=True) + "\n").encode()


@router.post("/image/generate", response_class=StreamingResponse)
async def generate_images(body: GenerateRequest) -> StreamingResponse:
    _check_slots("image", body)
    step = STEPS["image"]
    queue: asyncio.Queue[ImageEvent] = asyncio.Queue()

    async def on_option(slot: str, option: Option | None, failure: str | None) -> None:
        if option is not None:
            await queue.put(ImageEvent(type="option", slot=slot, option=option))
        if failure:
            await queue.put(ImageEvent(type="failure", slot=slot, detail=failure))

    async def run() -> None:
        try:
            await step.generate(body.run, body.slots, body.feedback, on_option)
        except Exception as e:
            logger.exception("image 생성 실패")
            await queue.put(ImageEvent(type="error", detail=str(e) or type(e).__name__))
        else:
            await queue.put(ImageEvent(type="done"))

    async def events() -> AsyncIterator[bytes]:
        task = asyncio.create_task(run())
        try:
            while True:
                event = await queue.get()
                yield _line(event)
                if event.type in ("done", "error"):
                    return
        finally:
            task.cancel()

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.post("/{step_name}/generate", response_model=GenerateResponse)
async def generate(step_name: TextStepName, body: GenerateRequest) -> GenerateResponse:
    _check_slots(step_name, body)
    try:
        slots = await STEPS[step_name].generate(body.run, body.slots, body.feedback)
    except Exception as e:
        raise _failed(f"{step_name} 생성", e) from e
    return GenerateResponse(slots=slots)


@router.post("/copy/revise", response_model=Option)
async def revise_copy(body: CopyReviseRequest) -> Option:
    step = STEPS["copy"]
    assert isinstance(step, CopyStep)
    copy = CopyOption.model_validate(body.content)
    try:
        revised = await step.revise_pods(body.run, copy, body.pods, body.request)
    except Exception as e:
        raise _failed("copy 수정 요청", e) from e
    return step.make_option(body.run, body.slot, body.angle, revised)


@router.post("/image/revise", response_model=Option)
async def revise_image(body: ImageReviseRequest) -> Option:
    step = STEPS["image"]
    assert isinstance(step, ImageStep)
    content = ImageOption.model_validate(body.content)
    try:
        revised = await step.revise_option(body.run, body.slot, content, body.request)
    except Exception as e:
        raise _failed("image 수정 요청", e) from e
    return step.make_option(body.run, body.slot, body.angle, revised)


@router.post("/{step_name}/options", response_model=list[Option])
def options(step_name: StepName, body: OptionsRequest) -> list[Option]:
    step = STEPS[step_name]
    out: list[Option] = []
    for item in body.items:
        try:
            if item.edited:
                out.append(step.make_edited_option(body.run, body.slot, item.angle, item.content))
            else:
                out.append(step.make_option(body.run, body.slot, item.angle, step.schema.model_validate(item.content)))
        except ValidationError as e:
            raise HTTPException(422, f"수정 내용 형식이 맞지 않습니다.\n{e}") from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    return out


