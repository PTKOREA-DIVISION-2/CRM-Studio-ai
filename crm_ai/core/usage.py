import json
import logging
import os
import tempfile
import threading
from datetime import date
from pathlib import Path

from crm_ai.config import settings

_usage_lock = threading.Lock()
logger = logging.getLogger(__name__)


class UsageFileError(Exception):
    pass


def _usage_path() -> Path:
    return settings.data_dir.parent / "usage.json"


def _read_usage() -> int:
    try:
        usage = json.loads(_usage_path().read_text(encoding="utf-8"))
        return int(usage["images"]) if usage.get("date") == date.today().isoformat() else 0
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UsageFileError(str(exc)) from exc


def images_used_today() -> int | None:
    try:
        return _read_usage()
    except UsageFileError:
        logger.error("이미지 사용량 파일을 읽을 수 없습니다: %s", _usage_path(), exc_info=True)
        return None


def count_image_call() -> None:
    path = _usage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _usage_lock:
        try:
            used = _read_usage()
        except UsageFileError:
            logger.error("이미지 사용량 파일이 손상되어 한도를 다 쓴 것으로 기록합니다: %s", path, exc_info=True)
            used = settings.image_daily_limit - 1
        usage = {"date": date.today().isoformat(), "images": used + 1}
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="usage.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(usage))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
