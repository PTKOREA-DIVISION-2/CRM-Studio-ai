from typing import Any, Literal

from pydantic import BaseModel, Field

from crm_ai.core.feedback import FeedbackOut
from crm_ai.core.profile import ProductProfile
from crm_ai.core.state import Option, RunState, SlotState
from crm_ai.steps.improve import ProposalDraft

TextStepName = Literal["pod", "copy"]
StepName = Literal["pod", "copy", "image"]


class GenerateRequest(BaseModel):
    run: RunState
    slots: list[str] = Field(min_length=1)
    feedback: str | None = None


class GenerateResponse(BaseModel):
    slots: dict[str, SlotState]


class ImageEvent(BaseModel):
    type: Literal["option", "failure", "done", "error"]
    slot: str | None = None
    option: Option | None = None
    detail: str | None = None


class CopyReviseRequest(BaseModel):
    run: RunState
    slot: str
    angle: str
    content: dict[str, Any]
    pods: list[str] = Field(min_length=1)
    request: str = Field(min_length=1)


class ImageReviseRequest(BaseModel):
    run: RunState
    slot: str
    angle: str
    content: dict[str, Any]
    request: str = Field(min_length=1)


class OptionItem(BaseModel):
    angle: str
    content: dict[str, Any]
    edited: bool = False


class OptionsRequest(BaseModel):
    run: RunState
    slot: str
    items: list[OptionItem] = Field(min_length=1)


class ProposeRequest(BaseModel):
    current: ProductProfile
    items: list[FeedbackOut] = Field(min_length=1)


class ProposeResponse(BaseModel):
    draft: ProposalDraft
    note: str


class Health(BaseModel):
    status: str
    llm_provider: str
    llm_model: str
    image_provider: str
    image_model: str
    images_today: int | None
