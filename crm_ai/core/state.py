import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from crm_ai.core.domain import MAX_EXTRA_PRODUCT_IMAGES, MAX_PODS, Mood
from crm_ai.core.profile import FOLD_PROFILE, ProductProfile
from crm_ai.core.seed import FOLD_TEMPLATE

STEP_ORDER = ("pod", "copy", "image")
StepName = Literal["pod", "copy", "image"]

MAIN_SLOT = "main"


POD_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class PodInput(BaseModel):
    """이번 실행에 쓰는 Pod 하나. 템플릿에서 불러오고 실행마다 고칠 수 있다."""

    name: str = Field(min_length=1, max_length=30, description="Pod 이름. eyebrow와 슬롯 이름으로 그대로 쓴다")
    key: str = Field(
        default="", max_length=30, description="영문 이름 (HTML 합성용 이미지 파일명). 비우면 순서대로 pod1, pod2 …"
    )
    spec: str = Field(default="", description="Pod별 스펙(Fact)")
    visual: str = Field(default="", description="이미지 기본 연출 방향")

    @model_validator(mode="after")
    def _clean(self) -> "PodInput":
        self.name = self.name.strip()
        self.key = self.key.strip().lower()
        if self.key and not POD_KEY.match(self.key):
            raise ValueError(f"Pod '{self.name}'의 영문 이름은 영문 소문자·숫자·_·- 만 쓸 수 있습니다: {self.key}")
        return self


_HEX = re.compile(r"\(?\s*#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\s*\)?")


def normalize_hex(code: str) -> str:
    code = code.lstrip("#").upper()
    return "#" + ("".join(c * 2 for c in code) if len(code) == 3 else code)


def strip_hex(text: str) -> str:
    return _HEX.sub("", text).strip()


def parse_colors(colors: str) -> list[tuple[str, str | None]]:
    result = []
    for item in colors.split(","):
        match = _HEX.search(item)
        name = strip_hex(item)
        if name:
            result.append((name, normalize_hex(match.group(1)) if match else None))
    return result


class RunInput(BaseModel):
    template_id: int | None = Field(default=None, description="불러온 템플릿 (없으면 직접 입력)")
    target_id: str = Field(default="P1", description="타겟 구분 (P1/P2/P3)")
    persona: str = Field(min_length=1, description="타겟 페르소나 (관심사)")
    mood: Mood
    product_name: str = Field(min_length=1, description="공식 제품명 (영문명이 있으면 영문, 없으면 한국어 공식명)")
    colors: str = Field(min_length=1, description="컬러 라인업 (쉼표로 구분)")
    pods: list[PodInput] = Field(min_length=1, max_length=MAX_PODS, description="이번에 쓰는 Pod (기본 순서대로)")
    product_images: dict[str, str | None] = Field(
        default={}, description="공식 제품 사진 자리별 선택 (없으면 기본 사진)"
    )
    extra_product_images: list[str] = Field(
        default=[], max_length=MAX_EXTRA_PRODUCT_IMAGES, description="5자리 외에 더 올린 제품 사진 파일 이름"
    )
    profile: ProductProfile | None = Field(
        default=None, description="제품 프로필(프롬프트의 제품별 블록). 템플릿에서 불러오거나 AI가 만든다. 없으면 Fold"
    )
    profile_version: int | None = Field(
        default=None,
        description="불러온 템플릿 프로필의 버전. 실행을 그 템플릿에 덮어쓸 때 그 사이 규칙이 바뀌었는지 본다",
    )

    @model_validator(mode="before")
    @classmethod
    def _from_legacy_specs(cls, data: Any) -> Any:
        if isinstance(data, dict) and "pods" not in data and "specs" in data:
            specs = data["specs"]
            data = {
                **data,
                "pods": [{**pod, "spec": specs.get(pod["name"], "")} for pod in FOLD_TEMPLATE["pods"]],
            }
        return data

    @model_validator(mode="after")
    def _check_pods(self) -> "RunInput":
        names = [pod.name for pod in self.pods]
        if len(set(names)) < len(names):
            raise ValueError("Pod 이름이 겹칩니다.")
        for i, pod in enumerate(self.pods, 1):
            pod.key = pod.key or f"pod{i}"
        keys = [pod.key for pod in self.pods]
        if len(set(keys)) < len(keys):
            raise ValueError("Pod 영문 이름이 겹칩니다.")
        if not any(pod.spec.strip() for pod in self.pods):
            raise ValueError("Pod별 스펙을 하나 이상 입력해 주세요.")
        slots = set(self.product_profile.slot_labels())
        self.product_images = {k: v for k, v in self.product_images.items() if k in slots}
        return self

    @property
    def product_profile(self) -> ProductProfile:
        return self.profile or FOLD_PROFILE

    @property
    def pod_names(self) -> list[str]:
        return [pod.name for pod in self.pods]

    def pod(self, name: str) -> PodInput:
        return next(pod for pod in self.pods if pod.name == name)

    @property
    def color_list(self) -> list[str]:
        return [name for name, _ in parse_colors(self.colors)]

    def color_hex(self, name: str) -> str | None:
        target = strip_hex(name)
        return next((code for n, code in parse_colors(self.colors) if n == target), None)

    def format(self) -> str:
        empty = "스펙 미입력. 이 Pod는 수치·기능을 쓰지 않고 Pod명과 제품명만으로 씁니다"
        specs = "\n".join(f"  - {pod.name} : {pod.spec.strip() or empty}" for pod in self.pods)
        return "\n".join(
            [
                f"- 타겟 페르소나 : {self.persona}",
                f"- 소구 강도(무드) : {self.mood}",
                f"- 제품명 : {self.product_name}",
                f"- 컬러 라인업 : {', '.join(self.color_list)}",
                "- Pod별 스펙(Fact) :",
                specs,
            ]
        )


class Option(BaseModel):
    angle: str = Field(description="이 안을 만들 때 준 방향")
    content: dict[str, Any]
    warnings: list[str] = Field(default=[], description="코드로 검사한 규칙 위반")


class SlotState(BaseModel):
    """N개 안 중 하나를 고르는 단위."""

    options: list[Option] = []
    selected: int | None = None
    edited: Option | None = None
    kept_edits: dict[int, Option] = {}
    pending: int = 0
    stale: list[str] = []
    failures: list[str] = []

    def choose(self, index: int, edited: Option | None = None) -> None:
        if index == self.selected:
            self.edited = edited
            return
        if self.selected is not None and self.edited is not None:
            self.kept_edits[self.selected] = self.edited
        restored = self.kept_edits.pop(index, None)
        self.selected = index
        self.edited = edited if edited is not None else restored

    @property
    def selected_option(self) -> Option | None:
        if self.selected is None:
            return None
        return self.edited or self.options[self.selected]


class StepState(BaseModel):
    slots: dict[str, SlotState] = {}

    @property
    def complete(self) -> bool:
        return bool(self.slots) and all(slot.selected is not None for slot in self.slots.values())


class Job(BaseModel):
    """서버에서 백그라운드로 도는 생성·수정 작업. 요청은 바로 응답하고 화면은 실행을 다시 읽어 끝을 기다린다.
    이미지 한 Pod가 429 대기까지 겹치면 2분을 넘겨, 요청이 끝날 때까지 붙잡고 있으면 Cloudflare가 100초에서 끊었다(524)."""

    id: str
    kind: Literal["generate", "revise"]
    step: StepName
    slot: str | None = None
    slots: list[str] | None = None
    started_at: datetime
    error: str | None = None
    basis: str | None = None


class ImageAdjust(BaseModel):
    """④ 시안에서 이미지를 미세 조정한 값. 초점(x, y)을 중심으로 확대한다."""

    zoom: float = Field(default=1.0, ge=1.0, le=3.0, description="확대 배율 (1 = 원래 크기)")
    x: float = Field(default=50, ge=0, le=100, description="초점 가로 위치 (%)")
    y: float = Field(default=50, ge=0, le=100, description="초점 세로 위치 (%)")

    @property
    def is_default(self) -> bool:
        return self == ImageAdjust()


class UndoPoint(BaseModel):
    job_id: str
    kind: Literal["generate", "revise"]
    step: StepName
    slot: str | None = None
    steps: dict[str, StepState]
    html: str | None = None


class RunState(BaseModel):
    id: str
    created_at: datetime
    updated_at: datetime
    input: RunInput
    steps: dict[str, StepState] = Field(default_factory=lambda: {name: StepState() for name in STEP_ORDER})
    html: str | None = None
    image_adjust: dict[str, ImageAdjust] = {}
    job: Job | None = None
    undo: UndoPoint | None = None
    name: str | None = None
    archived: bool = False

    def selected(self, step_name: str, slot: str = MAIN_SLOT) -> dict[str, Any]:
        option = self.steps[step_name].slots[slot].selected_option
        assert option is not None, f"{step_name}/{slot} 단계가 선택되지 않았다"
        return option.content

    def is_complete(self, step_name: str) -> bool:
        state = self.steps[step_name]
        if step_name == "image" and state.complete:
            return set(state.slots) >= {item["pod"] for item in self.selected("pod")["items"]}
        return state.complete

    def previous_step(self, step_name: str) -> str | None:
        index = STEP_ORDER.index(step_name)
        return STEP_ORDER[index - 1] if index > 0 else None

    def reset_after(self, step_name: str) -> None:
        for name in STEP_ORDER[STEP_ORDER.index(step_name) + 1 :]:
            self.steps[name] = StepState()
        self.html = None
