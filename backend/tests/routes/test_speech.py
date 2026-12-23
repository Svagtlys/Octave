"""Speech transcription route: proxy contract, limits, auth."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.speech import router as speech_router


async def _make_env(tmp_path: Path, transcriber=None, synth=None):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'speech.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    if transcriber is not None:
        app.state.speech_transcriber = transcriber
    if synth is not None:
        app.state.speech_synth = synth
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(speech_router, prefix="/api")
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await client.post(
        "/api/auth/bootstrap",
        json={"username": "alice", "password": "pw", "display_name": "Alice"},
    )
    assert r.status_code == 201
    return client


CLIP = b"fake-webm-bytes"


async def test_transcribe_roundtrip(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    async def fake(data: bytes, filename: str, model: str) -> str:
        seen.update(size=len(data), filename=filename, model=model)
        return "  hello from the mic  "

    client = await _make_env(tmp_path, transcriber=fake)
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("clip.webm", CLIP, "audio/webm")},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"text": "hello from the mic"}
    assert seen["size"] == len(CLIP)
    assert seen["model"] == "Whisper-Small"  # documented default
    await client.aclose()


async def test_model_override_reaches_engine(tmp_path: Path) -> None:
    captured: list[str] = []

    async def fake(data: bytes, filename: str, model: str) -> str:
        captured.append(model)
        return "ok"

    client = await _make_env(tmp_path, transcriber=fake)
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("clip.webm", CLIP, "audio/webm")},
        data={"model": "Whisper-Large-v3-Turbo"},
    )
    assert r.status_code == 200
    assert captured == ["Whisper-Large-v3-Turbo"]
    await client.aclose()


async def test_transcribe_requires_auth(tmp_path: Path) -> None:
    client = await _make_env(tmp_path, transcriber=lambda *a: "")  # not awaited
    # fresh client without the bootstrap cookie session state:
    transport = ASGITransport(app=client._transport.app)  # type: ignore[attr-defined]
    async with AsyncClient(transport=transport, base_url="http://test") as anon:
        r = await anon.post(
            "/api/speech/transcribe",
            files={"file": ("clip.webm", CLIP, "audio/webm")},
        )
        assert r.status_code == 401
    await client.aclose()


async def test_transcribe_rejects_junk(tmp_path: Path) -> None:
    async def fake(data: bytes, filename: str, model: str) -> str:
        return "ok"

    client = await _make_env(tmp_path, transcriber=fake)
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("x.txt", b"hello", "text/plain")},
    )
    assert r.status_code == 415
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("clip.webm", b"", "audio/webm")},
    )
    assert r.status_code == 422
    r = await client.post("/api/speech/transcribe", data={"nope": "1"})
    assert r.status_code == 422
    await client.aclose()


async def test_no_engine_configured_is_503(tmp_path: Path) -> None:
    client = await _make_env(tmp_path)  # no seam, no InferenceConfig row
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("clip.webm", CLIP, "audio/webm")},
    )
    assert r.status_code == 503
    await client.aclose()


async def test_blank_audio_sentinel_is_stripped(tmp_path: Path) -> None:
    """Whisper's silence sentinel never reaches the composer as text."""

    async def fake(data: bytes, filename: str, model: str) -> str:
        return "[BLANK_AUDIO]"

    client = await _make_env(tmp_path, transcriber=fake)
    r = await client.post(
        "/api/speech/transcribe",
        files={"file": ("clip.wav", CLIP, "audio/wav")},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"text": ""}
    await client.aclose()


# ---- text-to-speech ----


async def test_synthesize_roundtrip(tmp_path: Path) -> None:
    """Synthesize returns raw audio bytes with an audio content-type, the
    default kokoro recipe and voice reaching the engine seam."""
    seen: dict[str, str] = {}

    async def fake(text: str, voice: str, model: str) -> tuple[bytes, str]:
        seen.update(text=text, voice=voice, model=model)
        return b"\xff\xf3fake-mp3", "audio/mpeg"

    client = await _make_env(tmp_path, synth=fake)
    r = await client.post("/api/speech/synthesize", json={"text": "Hello there"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("audio/")
    assert r.content == b"\xff\xf3fake-mp3"
    assert seen["text"] == "Hello there"
    assert seen["model"] == "kokoro-v1"  # documented default
    assert seen["voice"] == "af_heart"
    await client.aclose()


async def test_synthesize_voice_and_model_override(tmp_path: Path) -> None:
    captured: list[tuple[str, str]] = []

    async def fake(text: str, voice: str, model: str) -> tuple[bytes, str]:
        captured.append((voice, model))
        return b"a", "audio/mpeg"

    client = await _make_env(tmp_path, synth=fake)
    r = await client.post(
        "/api/speech/synthesize",
        json={"text": "hi", "voice": "bm_daniel", "model": "kokoro-v1"},
    )
    assert r.status_code == 200
    assert captured == [("bm_daniel", "kokoro-v1")]
    await client.aclose()


async def test_synthesize_rejects_empty_and_oversize(tmp_path: Path) -> None:
    async def fake(text: str, voice: str, model: str) -> tuple[bytes, str]:
        return b"a", "audio/mpeg"

    client = await _make_env(tmp_path, synth=fake)
    assert (await client.post("/api/speech/synthesize", json={"text": "   "})).status_code == 422
    r = await client.post(
        "/api/speech/synthesize", json={"text": "x" * 8001}
    )
    assert r.status_code == 413
    await client.aclose()


async def test_synthesize_requires_auth(tmp_path: Path) -> None:
    client = await _make_env(tmp_path)
    transport = ASGITransport(app=client._transport.app)  # type: ignore[attr-defined]
    async with AsyncClient(transport=transport, base_url="http://test") as anon:
        r = await anon.post("/api/speech/synthesize", json={"text": "hi"})
        assert r.status_code == 401
    await client.aclose()


async def test_voices_endpoint_lists_curated_set(tmp_path: Path) -> None:
    client = await _make_env(tmp_path)
    r = await client.get("/api/speech/voices")
    assert r.status_code == 200
    body = r.json()
    ids = [v["id"] for v in body["voices"]]
    assert "af_heart" in ids
    assert body["default_voice"] == "af_heart"
    await client.aclose()


def test_strip_markdown_removes_spoken_markup() -> None:
    from octave.routes.speech import _strip_markdown

    md = "# Heading\n\nSome **bold** and `code` and a [link](https://x.y).\n\n- item one\n- item two\n\n```python\nprint('secret')\n```\n"
    out = _strip_markdown(md)
    assert "hash" not in out.lower()
    assert "#" not in out
    assert "**" not in out and "`" not in out
    assert "link" in out and "https://x.y" not in out
    assert "item one" in out
    assert "print" not in out and "secret" not in out  # fenced code dropped


async def test_synthesize_speaks_stripped_text(tmp_path: Path) -> None:
    seen: dict[str, str] = {}

    async def fake(text: str, voice: str, model: str) -> tuple[bytes, str]:
        seen["text"] = text
        return b"a", "audio/mpeg"

    client = await _make_env(tmp_path, synth=fake)  # type: ignore[arg-type]
    r = await client.post("/api/speech/synthesize", json={"text": "# Title\n\nhi"})
    assert r.status_code == 200
    assert seen["text"] == "Title\n\nhi"  # leading hash gone, prose kept
    await client.aclose()
