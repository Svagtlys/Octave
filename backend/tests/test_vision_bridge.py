"""Vision bridge: text-only serving model + attached images → VL-served
descriptions on the wire (see pi_bridge/vision_bridge.py)."""

import pytest

from octave.db.model_tags import ModelTagStore
from octave.pi_bridge import vision_bridge
from octave.pi_bridge.runtime import PiRuntime


class FakeClient:
    def __init__(self, model_id: str | None = "qwen3-30b-a3b", state_ok: bool = True) -> None:
        self.model_id = model_id
        self.state_ok = state_ok

    async def request(self, command: str, timeout: float = 30.0, **fields):
        assert command == "get_state"
        if not self.state_ok:
            raise RuntimeError("pi gone")
        return {"model": {"id": self.model_id} if self.model_id else {}}


def _runtime(session_factory, client, base_url: str | None = "https://lemonade.internal/api/v1"):
    rt = PiRuntime.__new__(PiRuntime)
    rt._session_factory = session_factory
    rt._configured_base_url = lambda db: _ago(base_url)
    rt._live_client = lambda session_id: _ago(client)
    return rt


async def _ago(value):
    return value


IMAGES = [
    {"mimeType": "image/png", "data": "aW1n"},
    {"mimeType": "image/png", "data": "aW1n2"},
]


async def test_vision_tagged_model_passthrough(session_factory) -> None:
    from octave.db.models import InferenceConfig

    async with session_factory() as db:
        db.add(InferenceConfig(id="default", adapter="openai",
                               base_url="https://lemonade.internal/api/v1"))
        await db.flush()
        await ModelTagStore(db).create_tag_def(name="vision")
        await ModelTagStore(db).assign_tags(model_id="big-vision-model", tags=["vision"])
        await db.commit()
    rt = _runtime(session_factory, FakeClient("big-vision-model"))
    text, images = await rt._bridge_vision("s_1", "look", list(IMAGES))
    assert text == "look" and images == IMAGES


async def test_text_only_model_gets_descriptions(session_factory, monkeypatch) -> None:
    calls: dict = {}

    async def fake_ensure(*, base_url, model, **kw):
        calls["ensure"] = (base_url, model)

    async def fake_describe(images, *, base_url, model, **kw):
        calls["describe"] = len(images)
        return ["a red circle labeled START", "chart trending up"]

    monkeypatch.setattr(vision_bridge, "ensure_loaded", fake_ensure)
    monkeypatch.setattr(vision_bridge, "describe_images", fake_describe)

    rt = _runtime(session_factory, FakeClient("qwen3-30b-a3b"))
    text, images = await rt._bridge_vision("s_1", "what do you see?", list(IMAGES))
    assert images is None
    assert "what do you see?" in text
    assert "a red circle labeled START" in text
    assert "chart trending up" in text
    assert calls["ensure"][1] == vision_bridge.vision_model_name()
    assert calls["describe"] == 2


async def test_bridge_failure_still_sends_message_without_images(
    session_factory, monkeypatch
) -> None:
    async def boom(**kw):
        raise RuntimeError("VL offline")

    monkeypatch.setattr(vision_bridge, "ensure_loaded", boom)
    rt = _runtime(session_factory, FakeClient("qwen3-30b-a3b"))
    text, images = await rt._bridge_vision("s_1", "hi", list(IMAGES))
    assert images is None
    assert "vision helper was unavailable" in text and "hi" in text


async def test_no_images_or_stateless_never_touches_bridge(session_factory, monkeypatch) -> None:
    def explode(*a, **k):
        raise AssertionError("must not be called")

    monkeypatch.setattr(vision_bridge, "describe_images", explode)
    rt = _runtime(session_factory, FakeClient())
    # no images
    assert await rt._bridge_vision("s_1", "hi", None) == ("hi", None)
    # state unknown -> today's behavior (pass images through)
    rt2 = _runtime(session_factory, FakeClient(state_ok=False))
    text, images = await rt2._bridge_vision("s_1", "hi", list(IMAGES))
    assert images == IMAGES


def test_splice_shape() -> None:
    out = vision_bridge.splice_descriptions("base text", ["d1", "d2"])
    assert out.startswith("base text\n\n[image 1 description")
    assert "[image 2 description" in out and "d2" in out
