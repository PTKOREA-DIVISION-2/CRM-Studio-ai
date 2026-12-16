import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crm_ai.config import settings  # noqa: E402
from crm_ai.core.files import run_dir  # noqa: E402
from crm_ai.core.state import RunState  # noqa: E402
from crm_ai.providers.image import pool_ratio_tag  # noqa: E402

USAGE = "uv run python scripts/save_pool.py <run_id> [--selected]"


def load_run(run_id: str) -> RunState:
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
        row = db.execute("SELECT state FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        sys.exit(f"실행을 찾을 수 없습니다: {run_id}")
    return RunState.model_validate_json(row[0])


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(USAGE)
    run_id, selected_only = sys.argv[1], "--selected" in sys.argv[2:]
    run = load_run(run_id)
    saved = 0
    for pod, slot in run.steps["image"].slots.items():
        options = [slot.selected_option] if selected_only else slot.options
        for option in filter(None, options):
            source = run_dir(run.id) / "images" / Path(option.content["image_url"]).name
            folder = settings.image_pool_dir / run.input.pod(pod).key
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, folder / f"{pool_ratio_tag(option.content['brief']['ratio'])}_{source.name}")
            saved += 1
    print(f"{saved}장을 {settings.image_pool_dir}에 저장했습니다.")


if __name__ == "__main__":
    main()
