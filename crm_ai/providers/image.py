import asyncio
import logging
import mimetypes
import random
import shutil
import time
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from crm_ai.config import settings
from crm_ai.core.usage import count_image_call

IMAGE_SIZES: dict[str, tuple[int, int]] = {"1:1": (1024, 1024), "4:3": (1024, 768), "16:9": (1344, 768)}

logger = logging.getLogger(__name__)

_RATE_LIMIT_WAITS = (5, 15)
_primary_blocked_until = 0.0
_POOL_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
_PALETTES = [("#f6d365", "#fda085"), ("#a1c4fd", "#c2e9fb"), ("#d4fc79", "#96e6a1"), ("#fbc2eb", "#a6c1ee")]


@dataclass(frozen=True)
class Reference:

    path: Path
    caption: str


class ImageProvider(Protocol):
    async def generate(
        self, prompt: str, references: list[Reference], out_dir: Path, ratio: str, label: str, seed: int, pod: str
    ) -> Path:
        ...

    async def edit(
        self,
        source: Path,
        request: str,
        references: list[Reference],
        out_dir: Path,
        ratio: str,
        seed: int,
        pod: str,
        keep_rules: str = "",
    ) -> Path:
        ...


class PlaceholderProvider:

    async def generate(
        self, prompt: str, references: list[Reference], out_dir: Path, ratio: str, label: str, seed: int, pod: str
    ) -> Path:
        width, height = IMAGE_SIZES[ratio]
        start, end = _PALETTES[seed % len(_PALETTES)]
        text = escape(f"{ratio} · " + label[:50] + ("…" if len(label) > 50 else ""))
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="{start}"/><stop offset="1" stop-color="{end}"/></linearGradient></defs>
<rect width="100%" height="100%" fill="url(#g)"/>
<text x="50%" y="50%" text-anchor="middle" font-family="sans-serif" font-size="28" fill="#333">{text}</text>
</svg>"""
        path = out_dir / f"{uuid4().hex[:8]}.svg"
        path.write_text(svg, encoding="utf-8")
        return path

    async def edit(
        self,
        source: Path,
        request: str,
        references: list[Reference],
        out_dir: Path,
        ratio: str,
        seed: int,
        pod: str,
        keep_rules: str = "",
    ) -> Path:
        return await self.generate("", references, out_dir, ratio, f"수정: {request}", seed, pod)


def pool_ratio_tag(ratio: str) -> str:
    return ratio.replace(":", "x")


def _images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in _POOL_SUFFIXES)


class PoolProvider:

    async def generate(
        self, prompt: str, references: list[Reference], out_dir: Path, ratio: str, label: str, seed: int, pod: str
    ) -> Path:
        pod_images = _images(settings.image_pool_dir / pod)
        same_ratio = [p for p in pod_images if p.name.startswith(f"{pool_ratio_tag(ratio)}_")]
        pool = same_ratio or pod_images or _images(settings.image_pool_dir)
        if not pool:
            raise RuntimeError(f"이미지 풀이 비어 있습니다: {settings.image_pool_dir}")
        source = random.Random(seed).choice(pool)
        path = out_dir / f"{uuid4().hex[:8]}{source.suffix.lower()}"
        await asyncio.to_thread(shutil.copyfile, source, path)
        return path

    async def edit(
        self,
        source: Path,
        request: str,
        references: list[Reference],
        out_dir: Path,
        ratio: str,
        seed: int,
        pod: str,
        keep_rules: str = "",
    ) -> Path:
        return await self.generate("", references, out_dir, ratio, "", seed + 1, pod)


@lru_cache
def _vertex_client() -> genai.Client:
    return genai.Client(
        vertexai=True,
        project=settings.google_cloud_project or None,
        location=settings.google_cloud_location,
    )


@lru_cache
def _vertex_slots() -> asyncio.Semaphore:
    return asyncio.Semaphore(settings.image_concurrency)


_EDIT_PROMPT = """Edit the FIRST attached image according to the request below.

- Change only what the request asks for. Keep everything else — composition, framing, lighting, mood — as it is.
- The device must stay exactly the one shown in the other attached official product images.
{keep_rules}
- Keep exactly ONE device.
- Output ONE continuous photograph. No collage, borders, bars, or panels.
- Render NO text, letters, numbers, logos, or watermarks.

Request: {request}
"""


def _reference_parts(references: list[Reference]) -> list[types.Part | str]:
    parts: list[types.Part | str] = []
    for reference in references:
        parts += [reference.caption, _image_part(reference.path)]
    return parts


class VertexGeminiProvider:

    async def generate(
        self, prompt: str, references: list[Reference], out_dir: Path, ratio: str, label: str, seed: int, pod: str
    ) -> Path:
        _require_references(references)
        parts: list[types.Part | str] = [*await asyncio.to_thread(_reference_parts, references), prompt]
        response = await self._call_with_backoff(parts, ratio, seed)
        return await asyncio.to_thread(_save_image, response, out_dir)

    async def edit(
        self,
        source: Path,
        request: str,
        references: list[Reference],
        out_dir: Path,
        ratio: str,
        seed: int,
        pod: str,
        keep_rules: str = "",
    ) -> Path:
        _require_references(references)
        source_part, reference_parts = await asyncio.to_thread(lambda: (_image_part(source), _reference_parts(references)))
        parts: list[types.Part | str] = [
            "[Image to edit]",
            source_part,
            *reference_parts,
            _EDIT_PROMPT.format(request=request, keep_rules=keep_rules.strip()),
        ]
        response = await self._call_with_backoff(parts, ratio, seed)
        return await asyncio.to_thread(_save_image, response, out_dir)

    async def _call_with_backoff(
        self, parts: list[types.Part | str], ratio: str, seed: int
    ) -> types.GenerateContentResponse:
        global _primary_blocked_until
        fallback = settings.vertex_image_fallback_model
        if fallback and fallback != settings.vertex_image_model:
            if time.monotonic() < _primary_blocked_until:
                return await self._call_model(fallback, parts, ratio, seed)
            try:
                return await self._call_model(settings.vertex_image_model, parts, ratio, seed)
            except genai_errors.ClientError as e:
                if e.code != 429:
                    raise
                _primary_blocked_until = time.monotonic() + settings.image_fallback_minutes * 60
                logger.warning(
                    "%s 429가 계속되어 %s로 대체합니다 (%g분간)",
                    settings.vertex_image_model,
                    fallback,
                    settings.image_fallback_minutes,
                )
                return await self._call_model(fallback, parts, ratio, seed)
        return await self._call_model(settings.vertex_image_model, parts, ratio, seed)

    async def _call_model(
        self, model: str, parts: list[types.Part | str], ratio: str, seed: int
    ) -> types.GenerateContentResponse:
        for wait in (*_RATE_LIMIT_WAITS, None):
            try:
                async with _vertex_slots():
                    response = await asyncio.wait_for(
                        _vertex_client().aio.models.generate_content(
                            model=model,
                            contents=parts,
                            config=types.GenerateContentConfig(
                                response_modalities=["TEXT", "IMAGE"],
                                image_config=types.ImageConfig(aspect_ratio=ratio),
                                seed=seed,
                            ),
                        ),
                        settings.image_timeout,
                    )
                count_image_call()
                return response
            except genai_errors.ClientError as e:
                if e.code != 429 or wait is None:
                    raise
                logger.warning("Vertex 이미지 429 (%s), %d초 뒤 다시 시도합니다", model, wait)
                await asyncio.sleep(wait)
        raise AssertionError("unreachable")


def _require_references(references: list[Reference]) -> None:
    if not references:
        raise RuntimeError(
            "이 장면의 제품 상태에 필요한 공식 제품 사진(그 상태의 주 참조 사진)이 없습니다. "
            f"입력 화면에서 사진을 올리거나 {settings.product_image_dir}에 넣고 다시 시작해 주세요."
        )


def _image_part(path: Path) -> types.Part:
    return types.Part.from_bytes(data=path.read_bytes(), mime_type=mimetypes.guess_type(path.name)[0] or "image/png")


def _save_image(response: types.GenerateContentResponse, out_dir: Path) -> Path:
    candidate = response.candidates[0] if response.candidates else None
    for part in candidate.content.parts if candidate and candidate.content else []:
        if part.inline_data and part.inline_data.data:
            suffix = mimetypes.guess_extension(part.inline_data.mime_type or "image/png") or ".png"
            path = out_dir / f"{uuid4().hex[:8]}{suffix}"
            path.write_bytes(part.inline_data.data)
            return path
    reason = (response.text or "").strip() or (candidate.finish_reason if candidate else "응답 없음")
    raise RuntimeError(f"이미지가 생성되지 않았습니다: {reason}")


def get_image_provider() -> ImageProvider:
    providers: dict[str, type[ImageProvider]] = {
        "placeholder": PlaceholderProvider,
        "pool": PoolProvider,
        "vertex": VertexGeminiProvider,
    }
    return providers[settings.image_provider]()


def active_image_model() -> str:
    if settings.vertex_image_fallback_model and time.monotonic() < _primary_blocked_until:
        return f"{settings.vertex_image_fallback_model} (대체 중: {settings.vertex_image_model} 429)"
    return settings.vertex_image_model
