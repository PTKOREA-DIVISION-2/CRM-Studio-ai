from datetime import datetime
from typing import Literal

from pydantic import BaseModel

FeedbackStep = Literal["pod", "copy", "image", "result"]
FeedbackSource = Literal["manual", "regenerate", "revise"]
FeedbackStatus = Literal["open", "applied", "dismissed"]
STEP_LABELS = {"pod": "① Pod 순서", "copy": "② 카피", "image": "③ 이미지", "result": "④ 최종 시안"}
SOURCE_LABELS = {"manual": "직접 남김", "regenerate": "다시 생성 요청", "revise": "수정 요청"}


class FeedbackOut(BaseModel):
    id: int
    template_id: int | None
    template_name: str | None
    run_id: str
    persona: str
    username: str
    step: FeedbackStep
    pod: str | None
    content: str
    context: str
    source: FeedbackSource
    status: FeedbackStatus
    created_at: datetime
    mine: bool
