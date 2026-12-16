import asyncio
import base64
import io
import logging

from langchain_core.messages import BaseMessage, HumanMessage
from PIL import Image
from pydantic import BaseModel, Field

from crm_ai.config import settings
from crm_ai.core.domain import MAX_EXTRA_PRODUCT_IMAGES
from crm_ai.core.files import upload_path
from crm_ai.core.profile import FOLD_PROFILE, PhotoSlot, ProductProfile, ProductState
from crm_ai.core.prompts import load_prompt
from crm_ai.core.state import parse_colors
from crm_ai.llm import ATTEMPTS, llm

logger = logging.getLogger(__name__)

MAX_PROFILE_IMAGES = 10
_LLM_IMAGE_SIDE = 1024


class PhotoAssignment(BaseModel):
    image_index: int = Field(description="첨부 사진 번호 (1부터)")
    slot: str = Field(description="배정한 사진 자리 key")


class PodVisual(BaseModel):
    pod: str
    visual: str


class ProfileDraft(BaseModel):
    profile: ProductProfile
    photo_assignments: list[PhotoAssignment]
    pod_visuals: list[PodVisual] = []
    warnings: list[str] = []


class ProfilePod(BaseModel):
    name: str
    spec: str = ""


class ProfileRequest(BaseModel):
    product_name: str = Field(min_length=1)
    colors: str = ""
    pods: list[ProfilePod] = []
    images: list[str] = Field(min_length=1, max_length=MAX_PROFILE_IMAGES, description="올린 사진 파일 이름")


class ProfileResult(BaseModel):
    """입력 화면에 바로 채울 수 있는 모양."""

    profile: ProductProfile
    product_images: dict[str, str]
    extra_product_images: list[str]
    pod_visuals: dict[str, str]
    warnings: list[str]


def _image_block(name: str) -> dict:
    with Image.open(upload_path(name)) as image:
        image = image.convert("RGB")
        image.thumbnail((_LLM_IMAGE_SIDE, _LLM_IMAGE_SIDE))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=85)
    data = base64.b64encode(buffer.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


async def _messages(request: ProfileRequest) -> list[BaseMessage]:
    pods = "\n".join(f"  - {pod.name} : {pod.spec.strip() or '(입력 데이터 없음)'}" for pod in request.pods)
    system, human = load_prompt("profile").format_messages(
        example=FOLD_PROFILE.model_dump_json(indent=1),
        product_name=request.product_name,
        colors=", ".join(name for name, _ in parse_colors(request.colors)) or "(없음)",
        pods=pods or "  (없음)",
        count=str(len(request.images)),
    )
    blocks = await asyncio.to_thread(lambda: [_image_block(name) for name in request.images])
    content: list[dict] = [{"type": "text", "text": str(human.content)}]
    for i, block in enumerate(blocks, 1):
        content += [{"type": "text", "text": f"[사진 {i}]"}, block]
    return [system, HumanMessage(content=content)]


def _mock_draft(request: ProfileRequest) -> ProfileDraft:
    return ProfileDraft(
        profile=ProductProfile(
            device_noun=f"[mock] {request.product_name}",
            device_rules="- [mock] Keep the exact shape shown in the product photo.\n- Body color exactly [제품 컬러].",
            usage="[예시] 손에 쥐거나 옆에 두고 씀",
            check="the side named above facing the camera · its own proportion",
            edit_rules="- Keep the exact shape, proportion and body color of the product photo.",
            photo_slots=[PhotoSlot(key="front", label="정면", caption="[Product reference — FRONT.]", required=True)],
            states=[
                ProductState(
                    key="front", label="정면", brief_hint="[예시] 제품 정면이 보임", rules="# This view: FRONT",
                    shows_screen=False, orientation="any", photos=["front"],
                )
            ],
            reference_color=next((name for name, _ in parse_colors(request.colors)), ""),
        ),
        photo_assignments=[PhotoAssignment(image_index=1, slot="front")],
        pod_visuals=[PodVisual(pod=pod.name, visual=f"[예시] {pod.name}이 돋보이는 장면") for pod in request.pods],
        warnings=["[예시] mock 모드라 사진을 보지 않고 첫 사진만 정면으로 썼습니다."],
    )


def _to_result(request: ProfileRequest, draft: ProfileDraft) -> ProfileResult:
    profile = draft.profile
    slots = set(profile.slot_labels())
    product_images: dict[str, str] = {}
    used: set[int] = set()
    for assignment in draft.photo_assignments:
        index = assignment.image_index - 1
        if assignment.slot in slots and assignment.slot not in product_images and 0 <= index < len(request.images):
            product_images[assignment.slot] = request.images[index]
            used.add(index)
    extras = [name for i, name in enumerate(request.images) if i not in used]
    warnings = list(draft.warnings)
    if len(extras) > MAX_EXTRA_PRODUCT_IMAGES:
        warnings.append(f"자리에 배정되지 않은 사진이 많아 {MAX_EXTRA_PRODUCT_IMAGES}장만 추가 사진으로 보냅니다.")
    pod_names = {pod.name for pod in request.pods}
    return ProfileResult(
        profile=profile,
        product_images=product_images,
        extra_product_images=extras[:MAX_EXTRA_PRODUCT_IMAGES],
        pod_visuals={v.pod: v.visual for v in draft.pod_visuals if v.pod in pod_names},
        warnings=warnings,
    )


def _check_draft(request: ProfileRequest, draft: ProfileDraft) -> None:
    assigned = {a.slot for a in draft.photo_assignments if 1 <= a.image_index <= len(request.images)}
    if not assigned:
        raise ValueError("사진을 하나도 자리에 배정하지 않았습니다.")
    mains = {state.photos[0] for state in draft.profile.states}
    if not mains & assigned:
        raise ValueError("어떤 제품 상태도 주 참조 사진이 없습니다.")


async def _draft(request: ProfileRequest) -> ProfileDraft:
    if llm.is_mock:
        return _mock_draft(request)
    messages = await _messages(request)
    try:
        return await llm.structured(
            ProfileDraft,
            messages,
            check=lambda draft: _check_draft(request, draft),
            timeout=settings.llm_timeout * 3,
            attempts=ATTEMPTS,
            what="제품 프로필",
        )
    except Exception as e:
        raise RuntimeError(f"제품 프로필을 만들지 못했습니다: {e}") from e


async def generate_profile(request: ProfileRequest) -> ProfileResult:
    result = _to_result(request, await _draft(request))
    states = [s for s in result.profile.states if s.photos[0] in result.product_images]
    if dropped := [s.label for s in result.profile.states if s not in states]:
        result.warnings.append(f"주 참조 사진이 없어 뺀 상태: {', '.join(dropped)}")
        result.profile = result.profile.model_copy(update={"states": states})
    return result
