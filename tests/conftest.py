import os
import shutil
import tempfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

_ROOT = Path(tempfile.mkdtemp(prefix="crm-ai-test-"))
os.environ.update(
    LLM_PROVIDER="mock",
    IMAGE_PROVIDER="placeholder",
    DATA_DIR=str(_ROOT / "runs"),
    UPLOAD_DIR=str(_ROOT / "uploads"),
    PRODUCT_IMAGE_DIR=str(_ROOT / "product"),
    DB_PATH=str(_ROOT / "app.db"),
)

from fastapi.testclient import TestClient  # noqa: E402

from crm_ai.config import settings  # noqa: E402

assert settings.llm_provider == "mock" and settings.image_provider == "placeholder", "테스트는 mock 모드에서만 돈다"
assert settings.data_dir.is_relative_to(_ROOT)

from crm_ai.core.seed import FOLD_TEMPLATE  # noqa: E402
from crm_ai.core.state import RunInput, RunState  # noqa: E402
from crm_ai.main import app  # noqa: E402


def pytest_sessionfinish(session, exitstatus) -> None:
    shutil.rmtree(_ROOT, ignore_errors=True)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def fold_input(**overrides) -> dict:
    return {
        "persona": "출퇴근길에 영상을 많이 보는 직장인",
        "mood": "WARM",
        "product_name": FOLD_TEMPLATE["product_name"],
        "colors": FOLD_TEMPLATE["colors"],
        "pods": [{k: pod[k] for k in ("name", "key", "spec", "visual")} for pod in FOLD_TEMPLATE["pods"]],
        **overrides,
    }


def new_run(**overrides) -> RunState:
    now = datetime.now()
    return RunState(id=f"{now:%Y%m%d-%H%M%S}-test00", created_at=now, updated_at=now, input=RunInput.model_validate(fold_input(**overrides)))
