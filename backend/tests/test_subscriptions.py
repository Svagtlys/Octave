"""Subscription credential plumbing (S1): pihome auth.json API + routes.

Values must never round-trip through an API response — the tests assert
that hard, because this endpoint is the one place users paste plan keys.
"""

from __future__ import annotations

import json
import stat
import time
from pathlib import Path

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.pi_bridge.pihome import PihomeError, PihomeRenderer
from octave.routes.auth import router as auth_router
from octave.routes.settings_inference import router as inference_router

# -- renderer-level credential API --------------------------------------------


@pytest.fixture
def renderer(tmp_path: Path) -> PihomeRenderer:
    template = tmp_path / "tpl"
    template.mkdir()
    (template / "settings.json").write_text("{}")
    return PihomeRenderer(
        base_dir=tmp_path / "homes",
        template_dir=template,
        template_files=("settings.json",),
    )


def test_update_auth_env_creates_secret_file(renderer: PihomeRenderer) -> None:
    renderer.update_auth_env("u1", "anthropic", {"ANTHROPIC_API_KEY": "sk-ant-x"})
    path = renderer.paths("u1").root / "auth.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = json.loads(path.read_text())
    assert data["anthropic"]["env"]["ANTHROPIC_API_KEY"] == "sk-ant-x"
    assert data["anthropic"]["type"] == "api_key"


def test_update_preserves_siblings_and_pis_oauth_entries(
    renderer: PihomeRenderer,
) -> None:
    # Pre-seed as if pi's /login wrote an oauth entry + another provider.
    renderer.render("u1")
    (renderer.paths("u1").root / "auth.json").write_text(
        json.dumps(
            {
                "openai": {"type": "oauth", "refresh": "secret-refresh"},
                "xai": {"type": "api_key", "key": "xai-k"},
            }
        )
    )
    renderer.update_auth_env("u1", "anthropic", {"ANTHROPIC_API_KEY": "sk-ant"})
    data = json.loads((renderer.paths("u1").root / "auth.json").read_text())
    assert data["openai"] == {"type": "oauth", "refresh": "secret-refresh"}
    assert data["xai"] == {"type": "api_key", "key": "xai-k"}
    assert data["anthropic"]["env"]["ANTHROPIC_API_KEY"] == "sk-ant"
    # Second write merges into the same entry.
    renderer.update_auth_env(
        "u1", "anthropic", {"ANTHROPIC_OAUTH_TOKEN": "sk-ant-oat-y"}
    )
    data = json.loads((renderer.paths("u1").root / "auth.json").read_text())
    env = data["anthropic"]["env"]
    assert set(env) == {"ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN"}


def test_removal_shrinks_and_prunes_entry(renderer: PihomeRenderer) -> None:
    renderer.update_auth_env("u1", "zai", {"ZAI_API_KEY": "k1"})
    renderer.update_auth_env("u1", "zai", {"ZAI_API_KEY": ""})
    assert renderer.read_auth("u1") == {}


def test_read_auth_survives_garbage(renderer: PihomeRenderer) -> None:
    renderer.render("u1")
    (renderer.paths("u1").root / "auth.json").write_text("not json {{{")
    assert renderer.read_auth("u1") == {}


def test_provider_name_guard(renderer: PihomeRenderer) -> None:
    with pytest.raises(PihomeError):
        renderer.update_auth_env("u1", "../../evil", {"X": "y"})


# -- HTTP surface ---------------------------------------------------------------


async def _sub_app(
    tmp_path: Path, renderer: PihomeRenderer
) -> tuple[FastAPI, async_sessionmaker[AsyncSession]]:
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'subs.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.pi_renderer = renderer
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(inference_router, prefix="/api")
    return app, factory


@pytest.fixture
def subs(tmp_path: Path):
    template = tmp_path / "tpl"
    template.mkdir()
    renderer = PihomeRenderer(
        base_dir=tmp_path / "homes", template_dir=template, template_files=()
    )
    return tmp_path, renderer


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_set_key_status_never_leaks_values(subs) -> None:
    tmp_path, renderer = subs
    app, _factory = await _sub_app(tmp_path, renderer)
    async with _client(app) as c:
        r = await c.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
        assert r.status_code == 201
        r = await c.put(
            "/api/settings/inference/subscriptions",
            json={"provider": "anthropic", "api_key": "sk-ant-SECRET-abc"},
        )
        assert r.status_code == 200
        r = await c.get("/api/settings/inference/subscriptions")
        assert r.status_code == 200
        body = r.json()
        assert "SECRET" not in r.text
        anthropic = next(p for p in body if p["provider"] == "anthropic")
        assert anthropic["connected"] is True
        assert anthropic["credential_names"] == ["ANTHROPIC_API_KEY"]
        openai = next(p for p in body if p["provider"] == "openai-codex")
        assert openai["mode"] == "sign-in" and openai["connected"] is False


@pytest.mark.asyncio
async def test_env_whitelist_and_signin_rejection(subs) -> None:
    tmp_path, renderer = subs
    app, _factory = await _sub_app(tmp_path, renderer)
    async with _client(app) as c:
        await c.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
        r = await c.put(
            "/api/settings/inference/subscriptions",
            json={"provider": "nope", "api_key": "x"},
        )
        assert r.status_code == 400
        r = await c.put(
            "/api/settings/inference/subscriptions",
            json={"provider": "anthropic", "env": {"PATH": "/tmp"}},
        )
        assert r.status_code == 422
        r = await c.put(
            "/api/settings/inference/subscriptions",
            json={"provider": "openai-codex", "api_key": "nope"},
        )
        assert r.status_code == 422
        # The unofficial Claude-plan token IS on the whitelist.
        r = await c.put(
            "/api/settings/inference/subscriptions",
            json={"provider": "anthropic", "env": {"ANTHROPIC_OAUTH_TOKEN": "oat"}},
        )
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_503_without_runtime(tmp_path: Path) -> None:
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'subs2.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    app = FastAPI()
    app.state.db_session_factory = async_sessionmaker(
        engine, expire_on_commit=False
    )
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(inference_router, prefix="/api")
    async with _client(app) as c:
        await c.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
        r = await c.get("/api/settings/inference/subscriptions")
        assert r.status_code == 503


def test_template_bundles_pi_claude_pro() -> None:
    """The Claude-subscription bridge ships in the baked pi template —
    settings.json activates it for every home, npm manifest pre-resolves
    it so no home installs at spawn."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "runtime" / "pi-template"
    pkg = json.loads((root / "npm" / "package.json").read_text())
    assert pkg["dependencies"].get("pi-claude-pro"), "extension not pinned"
    settings = json.loads((root / "settings.json").read_text())
    assert "npm:pi-claude-pro" in settings["packages"]


# -- ChatGPT plan device-code sign-in -----------------------------------------

_DEVICE_START = "https://auth.openai.com/api/accounts/deviceauth/usercode"
_DEVICE_POLL = "https://auth.openai.com/api/accounts/deviceauth/token"
_TOKEN_URL = "https://auth.openai.com/oauth/token"


def test_set_oauth_credential_shape_and_mode(renderer: PihomeRenderer) -> None:
    renderer.set_oauth_credential(
        "u1", "openai-codex", access="at", refresh="rt", expires_ms=9999999999999
    )
    path = renderer.paths("u1").root / "auth.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    entry = json.loads(path.read_text())["openai-codex"]
    assert entry == {
        "type": "oauth",
        "access": "at",
        "refresh": "rt",
        "expires": 9999999999999,
    }


def test_set_oauth_preserves_credential_env(renderer: PihomeRenderer) -> None:
    renderer.update_auth_env("openai-codex-x" and "u1", "openai-codex", {"X": "y"})
    renderer.set_oauth_credential(
        "u1", "openai-codex", access="at", refresh="rt", expires_ms=111
    )
    entry = json.loads((renderer.paths("u1").root / "auth.json").read_text())[
        "openai-codex"
    ]
    assert entry["type"] == "oauth" and entry["env"] == {"X": "y"}


@respx.mock
@pytest.mark.asyncio
async def test_chatgpt_signin_full_device_flow(subs) -> None:
    tmp_path, renderer = subs
    app, _ = await _sub_app(tmp_path, renderer)
    respx.post(_DEVICE_START).mock(
        return_value=httpx.Response(
            200, json={"device_auth_id": "d1", "user_code": "ABCD-EFGH", "interval": 2}
        )
    )
    respx.post(_DEVICE_POLL).mock(
        side_effect=[
            httpx.Response(404),  # user hasn't approved yet
            httpx.Response(
                200, json={"authorization_code": "ac", "code_verifier": "cv"}
            ),
        ]
    )
    respx.post(_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
        )
    )
    async with _client(app) as c:
        await c.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
        start = await c.post("/api/settings/inference/subscriptions/chatgpt/start")
        assert start.status_code == 200
        body = start.json()
        assert body["user_code"] == "ABCD-EFGH"
        assert body["verification_uri"] == "https://auth.openai.com/codex/device"

        p1 = await c.post("/api/settings/inference/subscriptions/chatgpt/poll")
        assert p1.json()["status"] == "pending"
        p2 = await c.post("/api/settings/inference/subscriptions/chatgpt/poll")
        assert p2.json()["status"] == "connected"

        subs_r = await c.get("/api/settings/inference/subscriptions")
        codex = next(
            s for s in subs_r.json() if s["provider"] == "openai-codex"
        )
        assert codex["connected"] is True

        me = await c.get("/api/auth/me")
        uid = me.json()["id"]
    entry = renderer.read_auth(uid)["openai-codex"]
    assert entry["type"] == "oauth" and entry["access"] == "at"
    assert entry["expires"] > int(time.time() * 1000)


@respx.mock
@pytest.mark.asyncio
async def test_chatgpt_poll_without_start_is_none(subs) -> None:
    tmp_path, renderer = subs
    app, _ = await _sub_app(tmp_path, renderer)
    async with _client(app) as c:
        await c.post(
            "/api/auth/bootstrap",
            json={"username": "alice", "password": "pw", "display_name": "Alice"},
        )
        r = await c.post("/api/settings/inference/subscriptions/chatgpt/poll")
    assert r.json()["status"] == "none"
