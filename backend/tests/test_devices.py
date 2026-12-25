"""Device pairing flow: codes, tokens, bundle auth, dial-in WS, transport."""

from __future__ import annotations

import io
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from octave.auth.config import AuthSettings
from octave.auth.passwords import DummyHasher
from octave.db._bootstrap import create_sqlite_engine
from octave.db.device_store import DeviceStore, slugify_device_name
from octave.db.models import Base
from octave.middleware import add_error_handlers
from octave.routes.auth import router as auth_router
from octave.routes.devices import router as devices_router
from octave.routes.devices import ws_router as devices_ws_router


@pytest_asyncio.fixture
async def app_and_factory(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'devices.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    from octave.pi_bridge.device_registry import DeviceRegistry

    app.state.pi_device_registry = DeviceRegistry()
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(devices_router, prefix="/api")
    app.include_router(devices_ws_router)
    yield app, factory
    await engine.dispose()


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _bootstrap_owner(client: AsyncClient) -> str:
    r = await client.post(
        "/api/auth/bootstrap",
        json={
            "username": "owner",
            "password": "pw12345678",
            "display_name": "Owner",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# -- store-level ----------------------------------------------------------------


def test_slugify():
    assert slugify_device_name("Study PC!") == "Study_PC".lower()
    assert slugify_device_name("!!!") == "device"
    assert slugify_device_name("a" * 100)[:64]


async def test_pair_code_single_use(app_and_factory) -> None:
    _, factory = app_and_factory
    from octave.db.models.base import utcnow

    async with factory() as session:
        store = DeviceStore(session)
        pair = await store.create_pair_code(created_by="owner-1")
        await session.commit()
    code = pair.code
    assert len(code) >= 8 and pair.expires_at > utcnow()

    async with factory() as session:
        result = await DeviceStore(session).redeem_pair_code(
            code, device_name="Study PC"
        )
        assert result is not None
        runner, token = result
        assert runner.kind == "device" and runner.name == "study_pc"
        await session.commit()

    async with factory() as session:
        # single use
        assert (
            await DeviceStore(session).redeem_pair_code(code, device_name="x")
        ) is None
        # token verifies, wrong token doesn't
        assert (await DeviceStore(session).verify_device_token(token)).id == (
            runner.id
        )
        assert await DeviceStore(session).verify_device_token(token + "x") is None
        assert await DeviceStore(session).verify_device_token("") is None

    async with factory() as session:
        store = DeviceStore(session)
        # expired code: force expiry back
        from octave.db.models import PairingCode

        row = await session.get(PairingCode, _sha(code))
        row.expires_at = utcnow() - timedelta(seconds=1)
        await session.commit()
        assert (
            await store.redeem_pair_code(code, device_name="late")
        ) is None


def _sha(s: str) -> str:
    import hashlib

    return hashlib.sha256(s.encode()).hexdigest()


async def test_device_routing_helpers(app_and_factory) -> None:
    _, factory = app_and_factory
    async with factory() as session:
        store = DeviceStore(session)
        pair = await store.create_pair_code(created_by="o")
        runner, _ = await store.redeem_pair_code(pair.code, device_name="PC A")
        await session.commit()
        rid = runner.id
    async with factory() as session:
        store = DeviceStore(session)
        assert await store.device_for_user("user-9") is None
        assert await store.assign_user(rid, "user-9") is True
        assert (await store.device_for_user("user-9")).id == rid
        assert await store.assign_user(rid, None) is True
        assert await store.device_for_user("user-9") is None
        assert await store.delete_device(rid) is True
        assert await store.get_device(rid) is None


# -- HTTP surface ---------------------------------------------------------------


async def test_pair_code_requires_owner(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as anon:
        r = await anon.post("/api/devices/pair-codes")
    assert r.status_code == 401


async def test_pair_flow_http(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        minted = await client.post("/api/devices/pair-codes")
        assert minted.status_code == 201
        body = minted.json()
        assert body["pi_download_url"].endswith("releases/latest")
        # Downloads come from the server itself — no npm package exists.
        assert body["pair_command"].startswith("curl -fsSL ")
        assert "/api/devices/host.mjs" in body["pair_command"]
        assert body["pair_command"].endswith(body["code"])
        assert body["host_script_url"].endswith("/api/devices/host.mjs")
        assert body["binaries"] == []  # no OCTAVE_PI_HOST_DIST under pytest
        assert body["host_script_url"] == "/api/devices/host.mjs"
        assert body["code"]

        script = await client.get("/api/devices/host.mjs")
        assert script.status_code == 200
        assert script.headers["content-type"].startswith("text/javascript")
        assert 'filename="octave-pi-host.mjs"' in script.headers["content-disposition"]
        assert "async function main(" in script.text
        assert "extractStoredZip" in script.text
        # The module must be self-contained: no relative imports left over.
        assert '"./unzip.js"' not in script.text
        assert script.headers["cache-control"] == "no-cache"

        unknown = await client.get("/api/devices/host-bin/totally-safe.exe")
        assert unknown.status_code == 404
        unbuilt = await client.get("/api/devices/host-bin/octave-pi-host-linux-x64")
        assert unbuilt.status_code == 404

        paired = await client.post(
            "/api/devices/pair",
            json={"code": body["code"], "device_name": "Partner PC"},
        )
        assert paired.status_code == 201
        device = paired.json()
        assert device["ws_path"] == "/ws/pi-host"
        assert len(device["device_token"]) >= 32



        again = await client.post(
            "/api/devices/pair", json={"code": body["code"], "device_name": "x"}
        )
        assert again.status_code == 400

        listed = await client.get("/api/devices")
        views = listed.json()["devices"]
        assert [d["name"] for d in views] == ["partner_pc"]
        # no secrets in the view
        assert "device_token" not in listed.text
        assert "token_hash" not in listed.text
        assert views[0]["online"] is False

        # Paired devices are claimed by the code's minter, so the
        # unassigned-409 path needs an explicit un-claim first.
        owner_id = (await client.get("/api/auth/me")).json()["id"]
        unclaimed = await client.put(
            f"/api/devices/{views[0]['id']}/assign", json={"user_id": None}
        )
        assert unclaimed.status_code == 200
        bundle = await client.get(
            "/api/devices/bundle",
            headers={"Authorization": f"Bearer {device['device_token']}"},
        )
        assert bundle.status_code == 409

        # assign to owner -> bundle renders via the runtime
        assign = await client.put(
            f"/api/devices/{views[0]['id']}/assign", json={"user_id": owner_id}
        )
        assert assign.status_code == 200

        class _RT:
            async def device_bundle(
                self, uid: str, *, server_url: str = "", device_token: str = ""
            ) -> dict[str, bytes]:
                # The route MUST pass the server origin + the caller's
                # plaintext token (the device bridge's whole identity).
                assert server_url and device_token
                return {
                    "settings.json": b"{}",
                    "mcp.json": b"{}",
                    "octave-recall-bridge.js": b"// bridge",
                    "skills/x/SKILL.md": b"# x",
                    "extensions/octave-gate.ts": b"// gate",
                }

        app.state.pi_runtime = _RT()
        ok = await client.get(
            "/api/devices/bundle",
            headers={"Authorization": f"Bearer {device['device_token']}"},
        )
        assert ok.status_code == 200, ok.text
        names = zipfile.ZipFile(io.BytesIO(ok.content)).namelist()
        assert "extensions/octave-gate.ts" in names
        assert "skills/x/SKILL.md" in names

        # bad token rejected
        bad = await client.get(
            "/api/devices/bundle", headers={"Authorization": "Bearer nope"}
        )
        assert bad.status_code == 401

        # delete revokes
        dele = await client.delete(f"/api/devices/{views[0]['id']}")
        assert dele.status_code == 204
        gone = await client.get(
            "/api/devices/bundle",
            headers={"Authorization": f"Bearer {device['device_token']}"},
        )
        assert gone.status_code == 401


async def test_assign_unknown_user_404(app_and_factory) -> None:
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        minted = await client.post("/api/devices/pair-codes")
        paired = await client.post(
            "/api/devices/pair",
            json={"code": minted.json()["code"], "device_name": "PC"},
        )
        did = paired.json()["device_id"]
        r = await client.put(f"/api/devices/{did}/assign", json={"user_id": "ghost"})
    assert r.status_code == 404


# -- the dial-in WebSocket ------------------------------------------------------


def test_ws_handshake_and_registry(tmp_path: Path) -> None:
    """WS handshake + registry state machine, one event loop (TestClient).

    The device lifecycle needs a single loop for the TestClient portal and
    the SQLite engine, so this one builds its own app (same fixture shape)
    and drives pairing through portal-backed `client.request` calls.
    """
    import time

    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ws.db'}")
    import asyncio

    async def _setup() -> tuple:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        from sqlalchemy.ext.asyncio import async_sessionmaker

        return async_sessionmaker(engine, expire_on_commit=False)

    factory = asyncio.run(_setup())

    from octave.pi_bridge.device_registry import DeviceRegistry

    app = FastAPI()
    app.state.db_session_factory = factory
    app.state.auth_hasher = DummyHasher()
    app.state.auth_settings = AuthSettings(cookie_secure=False)
    app.state.pi_device_registry = DeviceRegistry()
    add_error_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(devices_router, prefix="/api")
    app.include_router(devices_ws_router)

    with TestClient(app) as client:
        # owner bootstrap through the same portal
        b = client.post(
            "/api/auth/bootstrap",
            json={
                "username": "owner",
                "password": "pw12345678",
                "display_name": "Owner",
            },
        )
        assert b.status_code == 201, b.text
        r = client.post("/api/devices/pair-codes")
        assert r.status_code == 201
        paired = client.post(
            "/api/devices/pair",
            json={"code": r.json()["code"], "device_name": "WS PC"},
        )
        assert paired.status_code == 201, paired.text
        token = paired.json()["device_token"]
        device_id = paired.json()["device_id"]

        try:
            with client.websocket_connect("/ws/pi-host?token=wrong") as bad:
                bad.receive()
                raise AssertionError("expected close")
        except WebSocketDisconnect as exc:
            # this starlette raises the 4401 close at handshake entry —
            # what matters is the code, not where the client notices
            assert exc.code == 4401

        with client.websocket_connect(f"/ws/pi-host?token={token}") as ws:
            registry = app.state.pi_device_registry
            conn = None
            for _ in range(100):
                if registry.is_online(device_id):
                    conn = registry.get(device_id)
                    break
                time.sleep(0.02)
            assert conn is not None, "device never registered"
            seen: list[str] = []
            conn.set_callbacks(on_line=seen.append, on_exit=lambda rc: None)
            ws.send_text('{"pre":true}')  # idle: dropped
            ws.send_json({"type": "_host_ready", "pid": 777})
            ws.send_text('{"post":true}')
            for _ in range(100):
                if conn.pid == 777 and seen:
                    break
                time.sleep(0.02)
            assert conn.pid == 777
            assert conn.state == "active"
            assert seen == ['{"post":true}']

        for _ in range(100):
            if not registry.is_online(device_id):
                break
            time.sleep(0.02)
        assert not registry.is_online(device_id)



async def test_pair_code_binaries_are_relative(
    app_and_factory, tmp_path, monkeypatch
) -> None:
    """Binary hrefs must be same-origin-relative: absolute URLs built from
    request.base_url resolve wrong behind a dev proxy (Host rewritten) and
    404 in the browser."""
    dist = tmp_path / "host-bin-dist"
    dist.mkdir()
    (dist / "octave-pi-host-linux-x64").write_bytes(b"#!/bin/sh\necho hi\n")
    monkeypatch.setenv("OCTAVE_PI_HOST_DIST", str(dist))
    app, factory = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        body = (await client.post("/api/devices/pair-codes")).json()
        assert [b["url"] for b in body["binaries"]] == [
            "/api/devices/host-bin/octave-pi-host-linux-x64",
        ]
        b = body["binaries"][0]
        assert b["size_label"].endswith("MB")
        # ...and the link works fetched relative to the app origin.
        fetched = await client.get(b["url"])
        assert fetched.status_code == 200
        assert b"echo hi" in fetched.content


async def test_paired_device_inherits_code_owner(app_and_factory) -> None:
    """A code minted by a logged-in owner claims the device for that user
    at redeem time — the chat "Runs on" picker must list it without a
    manual assign step (the bug that hid the picker on a paired+online
    device)."""
    app, factory = app_and_factory
    async with await _client(app) as client:
        owner_id = await _bootstrap_owner(client)
        minted = (await client.post("/api/devices/pair-codes")).json()
        paired = await client.post(
            "/api/devices/pair",
            json={"code": minted["code"], "device_name": "Claimed PC"},
        )
        assert paired.status_code == 201
        devices = (await client.get("/api/devices")).json()["devices"]
        assert [d["user_id"] for d in devices] == [owner_id]


async def test_device_multiplex_two_sessions() -> None:
    """One DeviceConnection carries two pi sessions (multi host); frames
    demux by sid and one session's exit does not disturb the other."""
    import asyncio

    from octave.pi_bridge.device_registry import DeviceBusy, DeviceConnection

    class FakeWS:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_text(self, s: str) -> None:
            self.sent.append(s)

    ws = FakeWS()
    conn = DeviceConnection("r1", "runner1", ws)
    got: dict[str, list[str]] = {"A": [], "B": []}
    exited: dict[str, int | None] = {}

    conn.dispatch('{"type":"_host_hello","multi":true}')
    assert conn.multi is True

    conn.set_session("A", on_line=got["A"].append, on_exit=lambda rc: exited.setdefault("A", rc))
    conn.set_session("B", on_line=got["B"].append, on_exit=lambda rc: exited.setdefault("B", rc))

    sa = asyncio.create_task(conn.spawn({"args": [], "home": "u"}, sid="A"))
    sb = asyncio.create_task(conn.spawn({"args": [], "home": "u"}, sid="B"))
    await asyncio.sleep(0)  # let both send their octave_spawn

    conn.dispatch('{"type":"_host_ready","sid":"A","pid":1}')
    conn.dispatch('{"type":"_host_ready","sid":"B","pid":2}')
    await asyncio.gather(sa, sb)

    assert conn.session_state("A") == "active"
    assert conn.session_state("B") == "active"
    assert conn.session_pid("A") == 1 and conn.session_pid("B") == 2

    conn.dispatch('{"type":"_host_data","sid":"A","line":"{\\"hi\\":\\"A\\"}"}')
    conn.dispatch('{"type":"_host_data","sid":"B","line":"{\\"hi\\":\\"B\\"}"}')
    assert got["A"] == ['{"hi":"A"}']
    assert got["B"] == ['{"hi":"B"}']

    # Re-spawn the SAME sid is refused while active.
    import pytest

    with pytest.raises(DeviceBusy):
        await conn.spawn({"args": [], "home": "u"}, sid="A")

    # Exiting A leaves B untouched.
    conn.dispatch('{"type":"_host_exit","sid":"A","code":0}')
    assert exited.get("A") == 0
    assert conn.session_state("B") == "active"
