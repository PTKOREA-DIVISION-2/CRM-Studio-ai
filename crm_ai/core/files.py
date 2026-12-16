import re
from pathlib import Path

from crm_ai.config import settings

_RUN_ID = re.compile(r"^[\w-]+$")
UPLOAD_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|jpeg|webp)$")
EXTRA_PREFIX = "extra_"


def run_dir(run_id: str) -> Path:
    if not _RUN_ID.match(run_id):
        raise ValueError(f"잘못된 run id: {run_id}")
    return settings.data_dir / run_id


def product_image_dir(run_id: str) -> Path:
    folder = run_dir(run_id) / "product"
    return folder if folder.is_dir() else settings.product_image_dir


def upload_path(name: str) -> Path:
    if not UPLOAD_NAME.match(name) or not (settings.upload_dir / name).exists():
        raise ValueError(f"올린 제품 사진을 찾을 수 없습니다: {name}")
    return settings.upload_dir / name
