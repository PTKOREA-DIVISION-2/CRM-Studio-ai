import json
from datetime import datetime
from uuid import uuid4

from conftest import new_run
from PIL import Image

from crm_ai.config import settings
from crm_ai.core.feedback import FeedbackOut
from crm_ai.core.profile import FOLD_PROFILE
from crm_ai.core.state import RunState, SlotState


def _generate(client, run: RunState, step: str) -> RunState:
    slots = ["main"]
    r = client.post(f"/steps/{step}/generate", json={"run": run.model_dump(mode="json"), "slots": slots})
    assert r.status_code == 200, r.text
    state = SlotState.model_validate(r.json()["slots"]["main"])
    assert len(state.options) == settings.num_options
    state.choose(0)
    run.steps[step].slots["main"] = state
    return run


def _ready_for_images(client) -> RunState:
    run = _generate(client, new_run(), "pod")
    return _generate(client, run, "copy")


def _image_events(client, run: RunState, slots: list[str]) -> list[dict]:
    with client.stream("POST", "/steps/image/generate", json={"run": run.model_dump(mode="json"), "slots": slots}) as r:
        assert r.status_code == 200
        return [json.loads(line) for line in r.iter_lines() if line]


def test_health(client):
    body = client.get("/health").json()
    assert body["llm_provider"] == "mock" and body["image_provider"] == "placeholder"


def test_generate_pod_and_copy(client):
    run = _ready_for_images(client)
    assert run.steps["copy"].slots["main"].options[0].content["pods"]


def test_unknown_slot_is_rejected(client):
    r = client.post("/steps/pod/generate", json={"run": new_run().model_dump(mode="json"), "slots": ["없는 슬롯"]})
    assert r.status_code == 400


def test_image_stream_reports_each_option(client):
    run = _ready_for_images(client)
    pods = [item["pod"] for item in run.selected("pod")["items"]]
    events = _image_events(client, run, pods[:2])
    options = [e for e in events if e["type"] == "option"]
    assert len(options) == 2 * settings.num_options
    assert events[-1] == {"type": "done"}
    for event in options:
        name = event["option"]["content"]["image_url"].rsplit("/", 1)[-1]
        assert (settings.data_dir / run.id / "images" / name).exists()


def test_image_revise_writes_new_file(client):
    run = _ready_for_images(client)
    pod = run.selected("pod")["items"][0]["pod"]
    option = next(e for e in _image_events(client, run, [pod]) if e["type"] == "option")["option"]
    body = {"run": run.model_dump(mode="json"), "slot": pod, "angle": "수정", "content": option["content"], "request": "더 밝게"}
    r = client.post("/steps/image/revise", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["content"]["image_url"] != option["content"]["image_url"]


def test_copy_revise_returns_option(client):
    run = _ready_for_images(client)
    copy = run.selected("copy")
    pod = copy["pods"][0]["pod"]
    body = {"run": run.model_dump(mode="json"), "slot": "main", "angle": "-", "content": copy, "pods": [pod], "request": "더 짧게"}
    r = client.post("/steps/copy/revise", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["content"]["pods"]


def test_edited_copy_gets_warnings(client):
    run = _ready_for_images(client)
    copy = run.selected("copy")
    copy["pods"][0]["headline"] = "가" * 40
    body = {"run": run.model_dump(mode="json"), "slot": "main", "items": [{"angle": "-", "content": copy, "edited": True}]}
    r = client.post("/steps/copy/options", json=body)
    assert r.status_code == 200, r.text
    assert any("20자" in w for w in r.json()[0]["warnings"])


def test_malformed_edit_is_422(client):
    run = _ready_for_images(client)
    body = {"run": run.model_dump(mode="json"), "slot": "main", "items": [{"angle": "-", "content": {"pods": "x"}, "edited": True}]}
    assert client.post("/steps/copy/options", json=body).status_code == 422


def test_profile_generate_reads_shared_uploads(client):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid4().hex}.png"
    Image.new("RGB", (64, 64), "white").save(settings.upload_dir / name)
    r = client.post("/profiles/generate", json={"product_name": "Galaxy Z Fold", "images": [name]})
    assert r.status_code == 200, r.text


def test_propose_returns_note(client):
    item = FeedbackOut(
        id=1, template_id=1, template_name="Fold", run_id="r", persona="p", username="u", step="copy", pod=None,
        content="헤드카피가 너무 길다", context="", source="manual", status="open", created_at=datetime(2026, 12, 16), mine=True,
    )
    body = {"current": FOLD_PROFILE.model_dump(mode="json"), "items": [item.model_dump(mode="json")]}
    r = client.post("/profiles/propose", json=body)
    assert r.status_code == 200, r.text
    assert "draft" in r.json() and isinstance(r.json()["note"], str)
