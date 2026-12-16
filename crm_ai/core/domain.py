from dataclasses import dataclass
from typing import Literal

MAX_PODS = 10
POD_NAME_MAX = 10
Layout = Literal["L1", "L2", "L3", "L4", "L5"]
Mood = Literal["HOT", "WARM", "COLD"]
Ratio = Literal["1:1", "4:3", "16:9"]
MAX_EXTRA_PRODUCT_IMAGES = 5

LAYOUT_DESCRIPTIONS: dict[str, str] = {
    "L1": "텍스트 중앙 정렬(상) + 풀폭 이미지(하) — 텍스트는 이미지 밖",
    "L2": "풀폭 이미지(상) + 좌측 정렬 텍스트(하) — 텍스트는 이미지 밖",
    "L3": "풀블리드 이미지 + 하단 텍스트 오버레이 — 텍스트가 이미지 위",
    "L4": "카드형: 둥근 이미지 카드 + 하단 텍스트 영역 — 텍스트는 이미지 밖",
    "L5": "2단 분할: 좌측 텍스트 / 우측 이미지 — 텍스트는 이미지 밖",
}

LAYOUT_RATIOS: dict[str, tuple[Ratio, ...]] = {
    "L1": ("16:9", "4:3"),
    "L2": ("16:9", "4:3"),
    "L3": ("16:9",),
    "L4": ("4:3", "1:1"),
    "L5": ("4:3", "1:1"),
}

NO_SAFE_ZONE = "없음 (텍스트는 이미지 외부 배치)"


@dataclass(frozen=True)
class PodRules:

    count: int
    min_moved: int
    min_layouts: int
    min_headline_types: int
    max_same_headline_type: int


def pod_rules(n: int) -> PodRules:
    ceil_08 = (4 * n + 4) // 5
    return PodRules(
        count=n,
        min_moved=(3 * n + 4) // 5 if n >= 2 else 0,
        min_layouts=min(5, ceil_08),
        min_headline_types=min(5, ceil_08),
        max_same_headline_type=max(2, (n + 4) // 5),
    )
