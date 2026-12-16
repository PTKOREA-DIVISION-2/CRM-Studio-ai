import asyncio
import html
import io
import logging
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from crm_ai.config import settings
from crm_ai.core.domain import MAX_PODS, POD_NAME_MAX
from crm_ai.llm import llm
from crm_ai.steps.copy import unsourced_numbers

logger = logging.getLogger(__name__)

PAGE_HOSTS = ("www.samsung.com", "samsung.com")
_REDIRECT_HOST_SUFFIXES = (".samsung.com", ".queue-it.net")
IMAGE_HOST = "images.samsung.com"
_SUB_PAGES = ("", "specs/", "buy/")
_PAGE_NAMES = {"": "제품 정보 페이지", "specs/": "스펙 페이지", "buy/": "구매 페이지"}
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)
_MAX_REDIRECTS = 8
_MAX_PAGE_BYTES = 8 * 1024 * 1024
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_TEXT_BUDGET = 80_000
_PAGE_TEXT_LIMIT = {"specs/": 30_000, "buy/": 8_000}
_CHROME_RUN = 6
_MIN_PAGE_TEXT = 200
_MIN_SPECS_TEXT = 2_000
_HEAD_BYTES = 256 * 1024
_MAX_PROBE = 120
MAX_CANDIDATES = 60
MIN_LONG_SIDE = 600
MIN_SHORT_SIDE = 300
_MAX_ASPECT = 3

_IMAGE_URL = re.compile(r"(?:https:)?//images\.samsung\.com/[^\s\"'()<>\\]+?\.(?:png|jpe?g|webp)", re.IGNORECASE)
_SKIP_IMAGE = re.compile(
    r"(-mo[.\-_]|_mo[.\-_]|lowband|thumbnail|icon|logo|qrcode|banner|bubble|badge|sprite|-text|/_pub/|/kdp/event/|/kdp/common/)",
    re.IGNORECASE,
)


MODEL_CODE = re.compile(r"^[A-Z]{1,4}(-[A-Z]{0,2})?[0-9][A-Z0-9-]{4,}$")


class PageError(ValueError):
    pass




def page_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in PAGE_HOSTS:
        raise PageError("삼성닷컴 제품 페이지 주소만 가져올 수 있습니다 (예: https://www.samsung.com/sec/smartphones/galaxy-z-fold8/).")
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    if path.count("/") < 4:
        raise PageError("제품 하나의 페이지 주소를 넣어 주세요.")
    return urlunsplit(("https", "www.samsung.com", path, "", ""))


def product_base_url(url: str) -> str:
    url = page_url(url)
    return re.sub(r"(specs|buy|reviews|compare)/$", "", url)




async def _get(
    client: httpx.AsyncClient, url: str, max_bytes: int, truncate: bool = False
) -> tuple[str, bytes] | None:
    for _ in range(_MAX_REDIRECTS):
        async with client.stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                host = (urlsplit(url).hostname or "").lower()
                if urlsplit(url).scheme != "https" or not (host in PAGE_HOSTS or host.endswith(_REDIRECT_HOST_SUFFIXES)):
                    logger.warning("허용하지 않은 곳으로 리다이렉트: %s", url)
                    return None
                continue
            if response.status_code != 200:
                return None
            body = b""
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    return (url, body[:max_bytes]) if truncate else None
            return url, body
    return None


def page_text(raw: str) -> str:
    text = re.sub(r"(?is)<!--.*?-->|<script\b.*?</script>|<style\b.*?</style>|<noscript\b.*?</noscript>|<svg\b.*?</svg>", " ", raw)
    text = re.sub(r"(?is)<img\b[^>]*?\balt=\"([^\"]{8,})\"[^>]*>", r"\n\1\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    lines: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return "\n".join(lines)


def drop_site_chrome(pages: dict[str, list[str]]) -> dict[str, list[str]]:
    if len(pages) < 2:
        return pages
    n = _CHROME_RUN
    shingle_sets = [
        {tuple(lines[i : i + n]) for i in range(len(lines) - n + 1)} for lines in pages.values()
    ]
    common = set.intersection(*shingle_sets)
    out: dict[str, list[str]] = {}
    for sub, lines in pages.items():
        drop = [False] * len(lines)
        for i in range(len(lines) - n + 1):
            if tuple(lines[i : i + n]) in common:
                drop[i : i + n] = [True] * n
        out[sub] = [line for line, d in zip(lines, drop) if not d]
    return out


def image_urls(raw: str) -> list[str]:
    found: dict[str, None] = {}
    for match in _IMAGE_URL.findall(raw):
        url = "https:" + match if match.startswith("//") else match
        if not _SKIP_IMAGE.search(url):
            found[url] = None
    return list(found)


class FetchedPages(BaseModel):
    base_url: str
    texts: dict[str, str]
    image_urls: list[str]


def page_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": _USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"},
        timeout=httpx.Timeout(20, connect=10),
        follow_redirects=False,
    )


def _same_path(a: str, b: str) -> bool:
    return urlsplit(a).path.rstrip("/") == urlsplit(b).path.rstrip("/")


async def fetch_pages(url: str) -> FetchedPages:
    first_url = page_url(url)
    async with page_client() as client:
        first = await _get(client, first_url, _MAX_PAGE_BYTES)
        moved = first and "queue-it.net" not in first[0] and "/all-" not in urlsplit(first[0]).path
        landed = first[0] if moved else first_url
        if not moved:
            first = None
        base = product_base_url(landed)
        rest = [sub for sub in _SUB_PAGES if not (first and _same_path(landed, base + sub))]
        results = await asyncio.gather(
            *(_get(client, base + sub, _MAX_PAGE_BYTES) for sub in rest), return_exceptions=True
        )
    fetched = dict(zip(rest, results))
    if first and (sub := next((s for s in _SUB_PAGES if _same_path(landed, base + s)), None)) is not None:
        fetched[sub] = first
    lines: dict[str, list[str]] = {}
    images: dict[str, list[str]] = {}
    for sub in _SUB_PAGES:
        result = fetched.get(sub)
        if isinstance(result, BaseException) or result is None:
            if isinstance(result, BaseException):
                logger.warning("페이지 받기 실패 %s%s: %s", base, sub, result)
            continue
        final_url, body = result
        if "queue-it.net" in final_url or not _same_path(final_url, base + sub):
            continue
        raw = body.decode("utf-8", errors="ignore")
        lines[sub] = page_text(raw).splitlines()
        images[sub] = image_urls(raw)
    texts: dict[str, str] = {}
    for sub, kept in drop_site_chrome(lines).items():
        text = "\n".join(kept)
        if len(text) >= _MIN_PAGE_TEXT:
            texts[sub] = text
    has_specs = len(texts.get("specs/", "")) >= _MIN_SPECS_TEXT
    for sub in ("specs/", "buy/"):
        if sub in texts:
            limit = _PAGE_TEXT_LIMIT["specs/"] if sub == "buy/" and not has_specs else _PAGE_TEXT_LIMIT[sub]
            texts[sub] = texts[sub][:limit]
    if "" in texts:
        texts[""] = texts[""][: _TEXT_BUDGET - sum(len(t) for s, t in texts.items() if s)]
    if not texts:
        raise PageError(
            "페이지를 받지 못했습니다. 주소가 맞는지 확인해 주세요. "
            "출시 직후라 접속 대기열이 걸려 있으면 잠시 뒤 다시 시도해 주세요."
        )
    ordered = [*images.get("buy/", []), *images.get("", []), *images.get("specs/", [])]
    return FetchedPages(base_url=base, texts=texts, image_urls=list(dict.fromkeys(ordered)))




class ImageCandidate(BaseModel):
    url: str
    width: int
    height: int


def _image_size(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except (OSError, UnidentifiedImageError):
        return None


async def download_image(client: httpx.AsyncClient, url: str, head_only: bool = False) -> bytes | None:
    if (urlsplit(url).hostname or "").lower() != IMAGE_HOST or urlsplit(url).scheme != "https":
        return None
    if head_only:
        result = await _get(client, url, _HEAD_BYTES, truncate=True)
    else:
        result = await _get(client, url, _MAX_IMAGE_BYTES)
    if result is None or (urlsplit(result[0]).hostname or "").lower() != IMAGE_HOST:
        return None
    return result[1]


async def image_candidates(urls: list[str]) -> list[ImageCandidate]:
    semaphore = asyncio.Semaphore(8)

    async def probe(client: httpx.AsyncClient, url: str) -> ImageCandidate | None:
        async with semaphore:
            try:
                data = await download_image(client, url, head_only=True)
            except httpx.HTTPError:
                return None
        size = _image_size(data) if data else None
        if size is None or max(size) < MIN_LONG_SIDE or min(size) < MIN_SHORT_SIDE:
            return None
        if max(size) > _MAX_ASPECT * min(size):
            return None
        return ImageCandidate(url=url, width=size[0], height=size[1])

    async with page_client() as client:
        probed = await asyncio.gather(*(probe(client, url) for url in urls[:_MAX_PROBE]))
    return [c for c in probed if c][:MAX_CANDIDATES]




class PagePod(BaseModel):
    name: str = Field(description="Pod 이름. [지금 Pod]가 있으면 그 이름 그대로")
    key: str = Field(description="영문 소문자·숫자·_ 이름 (예: design, camera)")
    spec: str = Field(description="이 Pod의 스펙(Fact). 페이지 원문에 있는 사실만, 수치·공식 표기는 원문 그대로")


class PageInfo(BaseModel):
    product_name: str = Field(description="공식 제품명. 영문명이 있으면 영문(Galaxy Z Fold8), 없으면 한국어(양문형 냉장고 846L). 모델 코드 금지")
    colors: list[str] = Field(description="이 모델의 컬러 이름, 페이지 표기 그대로 (한국어)")
    pods: list[PagePod]
    warnings: list[str] = Field(default=[], description="한국어. 페이지에서 찾지 못한 것, 헷갈린 것")


class PageImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    pods: list[str] = Field(default=[], max_length=MAX_PODS, description="입력 화면의 지금 Pod 이름 (스펙을 이 Pod별로 나눈다)")


class PageImportResult(BaseModel):
    base_url: str
    product_name: str
    colors: str
    pods: list[PagePod]
    images: list[ImageCandidate]
    warnings: list[str]


def _pages_block(pages: FetchedPages) -> str:
    return "\n\n".join(f"===== {_PAGE_NAMES[sub]} ({pages.base_url}{sub}) =====\n{text}" for sub, text in pages.texts.items())


async def _ask(request: PageImportRequest, pages: FetchedPages) -> PageInfo:
    pods = "\n".join(f"- {name}" for name in request.pods) or "(없음 — 페이지 내용으로 4~6개를 제안)"
    return await llm.structured(
        PageInfo,
        "product_page",
        {
            "url": pages.base_url,
            "pods": pods,
            "pages": _pages_block(pages),
            "max_pods": str(MAX_PODS),
            "pod_name_max": str(POD_NAME_MAX),
        },
        mock=lambda: _mock_info(request, pages),
        timeout=settings.llm_timeout * 2,
        attempts=2,
        what="제품 페이지 정리",
    )


def _mock_info(request: PageImportRequest, pages: FetchedPages) -> PageInfo:
    title = next((line for line in pages.texts.get("", "").splitlines() if line.startswith("Galaxy")), "")
    return PageInfo(
        product_name=title or "[mock] 제품",
        colors=[],
        pods=[PagePod(name=name, key="", spec="") for name in request.pods],
        warnings=["[예시] mock 모드라 페이지를 정리하지 않았습니다. 제품명만 채웠습니다."],
    )


def _check(info: PageInfo, pages: FetchedPages, request: PageImportRequest) -> list[str]:
    source = "\n".join(pages.texts.values())
    warnings = list(info.warnings)
    for pod in info.pods:
        if missing := unsourced_numbers(pod.spec, source):
            warnings.append(f"{pod.name}: 페이지에서 찾지 못한 수치가 있습니다 ({', '.join(missing)}). 확인해 주세요.")
    if request.pods:
        got = {pod.name for pod in info.pods}
        if empty := [name for name in request.pods if name not in got]:
            warnings.append(f"페이지에서 스펙을 찾지 못한 Pod: {', '.join(empty)}")
    if long := [pod.name for pod in info.pods if pod.name not in request.pods and len(pod.name) > POD_NAME_MAX]:
        warnings.append(f"Pod 이름이 {POD_NAME_MAX}자를 넘어 시안 제목으로 길 수 있습니다: {', '.join(long)}")
    if MODEL_CODE.match(info.product_name.strip()):
        warnings.append(f"제품명이 모델 코드({info.product_name.strip()})로 보입니다. 카피·시안 제목에 그대로 쓰이니 공식 제품명으로 바꿔 주세요.")
    if len(pages.texts.get("specs/", "")) < _MIN_SPECS_TEXT:
        used = " · ".join(_PAGE_NAMES[sub] for sub in pages.texts if sub != "specs/")
        warnings.append(f"스펙 페이지에서 스펙 표를 읽지 못해 {used}만 보고 정리했습니다. 수치를 한 번 더 확인해 주세요.")
    return warnings


async def import_product_page(request: PageImportRequest) -> PageImportResult:
    pages = await fetch_pages(request.url)
    info, images = await asyncio.gather(_ask(request, pages), image_candidates(pages.image_urls))
    if request.pods:
        by_name = {pod.name: pod for pod in info.pods}
        pods = [by_name[name] for name in request.pods if name in by_name]
    else:
        pods = info.pods[:MAX_PODS]
    return PageImportResult(
        base_url=pages.base_url,
        product_name=info.product_name.strip(),
        colors=", ".join(dict.fromkeys(c.strip() for c in info.colors if c.strip())),
        pods=pods,
        images=images,
        warnings=_check(info.model_copy(update={"pods": pods}), pages, request),
    )
