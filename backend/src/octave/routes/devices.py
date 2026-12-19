"""Devices: pairing, dial-in WebSocket, and the pi-home bundle.

The pairing flow (one-time code → device token → dial-in):

1. Owner mints a code: ``POST /api/devices/pair-codes`` (UI shows it with
   the one-command install + a link to the latest pi release).
2. The device redeems it: ``POST /api/devices/pair`` (public — the code
   IS the auth; 15-minute expiry, single use) → long-lived device token,
   shown once.
3. The device connects: ``WS /ws/pi-host?token=<device token>`` and stays
   connected; spawns arrive as ``octave_spawn`` frames (protocol in
   ``pi_bridge.device_registry``).
4. Before (re)spawning, the device pulls its config with
   ``GET /api/devices/bundle`` — the byte-identical pi home the server
   would render locally, minus transcripts.

Trust posture unchanged (ADR 0004): the token is reach-protection within
a single trust domain, not isolation. Tokens/codes are stored hashed.
"""

from __future__ import annotations

import io
import logging
import zipfile
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user, require_owner
from octave.auth.store import AuthStore
from octave.db.deps import get_db_session
from octave.db.device_store import DeviceStore
from octave.db.models import User
from octave.pi_bridge.device_registry import DeviceConnection, DeviceRegistry

__all__ = ["router"]

router = APIRouter(tags=["devices"])

log = logging.getLogger(__name__)


# -- views ---------------------------------------------------------------------


class DeviceView(BaseModel):
    id: str
    name: str
    enabled: bool
    user_id: str | None
    last_seen_at: str | None
    online: bool


def _to_view(row: Any, registry: DeviceRegistry | None) -> DeviceView:
    seen = getattr(row, "last_seen_at", None)
    return DeviceView(
        id=row.id,
        name=row.name,
        enabled=row.enabled,
        user_id=row.user_id,
        last_seen_at=seen.isoformat() if seen else None,
        online=bool(registry and registry.is_online(row.id)),
    )


def _registry(request: Request) -> DeviceRegistry | None:
    return getattr(request.app.state, "pi_device_registry", None)


# -- owner: pair codes + device list -------------------------------------------


class PairCodeResponse(BaseModel):
    code: str
    expires_at: str
    pair_command: str
    pi_download_url: str


@router.post("/devices/pair-codes", status_code=201)
async def create_pair_code(
    request: Request,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> PairCodeResponse:
    """Mint a one-time pairing code (owner-only). The response carries the
    copy-paste helpers the pairing page shows: the device one-liner and
    the pi download link (the host app needs Node, nothing else)."""
    pair = await DeviceStore(session).create_pair_code(created_by=user.id)
    await session.commit()
    base = str(request.base_url).rstrip("/")
    origin = base.rsplit("/api", 1)[0]
    return PairCodeResponse(
        code=pair.code,
        expires_at=pair.expires_at.isoformat(),  # type: ignore[attr-defined]
        pair_command=(
            f"npx --yes {PI_HOST_PACKAGE} pair {origin} --code {pair.code}"
        ),
        pi_download_url=PI_RELEASE_URL,
    )


class DeviceListResponse(BaseModel):
    devices: list[DeviceView]


@router.get("/devices")
async def list_devices(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> DeviceListResponse:
    devices = await DeviceStore(session).list_devices()
    return DeviceListResponse(
        devices=[_to_view(d, _registry(request)) for d in devices]
    )


class DeviceAssignBody(BaseModel):
    user_id: str | None = None


@router.put("/devices/{device_id}/assign")
async def assign_device(
    request: Request,
    device_id: str,
    body: DeviceAssignBody,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> DeviceView:
    """Assign the device to an Octave user (whose config the bundle
    renders, whose sessions route here). ``null`` unassigns."""
    if body.user_id is not None:
        target = await AuthStore(session).get_user_by_id(body.user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="unknown user")
    ok = await DeviceStore(session).assign_user(device_id, body.user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="device not found")
    await session.commit()
    row = await DeviceStore(session).get_device(device_id)
    return _to_view(row, _registry(request))  # type: ignore[arg-type]


@router.delete("/devices/{device_id}", status_code=204)
async def delete_device(
    device_id: str,
    user: Annotated[User, Depends(require_owner)],
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Remove a device (its token dies with it; a live connection is
    dropped on its next frame)."""
    ok = await DeviceStore(session).delete_device(device_id)
    if not ok:
        raise HTTPException(status_code=404, detail="device not found")
    await session.commit()


# -- device-facing endpoints (token auth, not user session) --------------------


class PairBody(BaseModel):
    code: str = Field(min_length=4, max_length=64)
    device_name: str = Field(min_length=1, max_length=120)


class PairResponse(BaseModel):
    device_token: str
    device_id: str
    ws_path: str
    bundle_path: str


@router.post("/devices/pair", status_code=201)
async def pair_device(
    body: PairBody,
    session: AsyncSession = Depends(get_db_session),
) -> PairResponse:
    """Redeem a pairing code (public endpoint: the one-time code IS the
    credential). The plaintext device token is returned exactly once."""
    result = await DeviceStore(session).redeem_pair_code(
        body.code, device_name=body.device_name
    )
    if result is None:
        raise HTTPException(
            status_code=400,
            detail="invalid, expired, or already-used pairing code",
        )
    runner, device_token = result
    await session.commit()
    return PairResponse(
        device_token=device_token,
        device_id=runner.id,
        ws_path="/ws/pi-host",
        bundle_path="/api/devices/bundle",
    )


async def _authenticate_device(
    request: Request, session: AsyncSession
) -> tuple[Any, str]:
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ").strip() or request.query_params.get(
        "token", ""
    )
    row = await DeviceStore(session).verify_device_token(token)
    if row is None:
        raise HTTPException(status_code=401, detail="unknown device token")
    return row, token


@router.get("/devices/bundle")
async def device_bundle(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    """The caller device's pi-home bundle as a zip (stored entries, no
    compression — text files, and it keeps the response streamable).

    Rendered for the device's ASSIGNED user; unassigned devices get 409
    (owner must pick whose config this PC runs)."""
    row, plaintext = await _authenticate_device(request, session)
    if not row.user_id:
        raise HTTPException(
            status_code=409, detail="device not assigned to a user yet"
        )
    runtime = getattr(request.app.state, "pi_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    server_origin = str(request.base_url).rstrip("/").removesuffix("/api")
    files: dict[str, bytes] = await runtime.device_bundle(
        row.user_id, server_url=server_origin, device_token=plaintext
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for rel, data in sorted(files.items()):
            zf.writestr(rel, data)
    buf.seek(0)
    await DeviceStore(session).touch_last_seen(row.id)
    await session.commit()
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="pi-home.zip"'},
    )


class RecallCallBody(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


@router.post("/devices/recall")
async def device_recall(
    request: Request,
    body: RecallCallBody,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    """The recall MCP tools, REST-shaped, for the device bridge.

    The stdio MCP entry in a device's mcp.json runs the bundled
    ``octave-recall-bridge.js``, which forwards here with the device
    token. Memory (and the embedding call to Lemonade) stays
    server-side; the laptop only moves text. Owner is inferred from the
    device's assignment — a device can only touch ITS user's memory."""
    row, _token = await _authenticate_device(request, session)
    if not row.user_id:
        raise HTTPException(
            status_code=409, detail="device not assigned to a user yet"
        )
    # End the request's read transaction BEFORE the recall tools open
    # their own engine: SHARED (auth SELECT) + recall's write commit
    # (EXCLUSIVE) is a self-deadlock while this request keeps its txn
    # open. Release first, touch after — one SQLite flow at a time.
    await session.commit()
    from octave.recall import server as recall

    fn = {
        "recall_memory": recall.recall_memory,
        "remember": recall.remember,
        "list_memories": recall.list_memories,
    }.get(body.tool)
    if fn is None:
        raise HTTPException(
            status_code=404, detail=f"unknown recall tool: {body.tool!r}"
        )
    try:
        with recall.request_owner(row.user_id):
            result = await fn(**body.args)
    except TypeError as exc:
        raise HTTPException(status_code=400, detail=f"bad arguments: {exc}") from exc
    await DeviceStore(session).touch_last_seen(row.id)
    await session.commit()
    return {"result": str(result)}


# -- the dial-in WebSocket ------------------------------------------------------


PI_HOST_PACKAGE = "@octave/pi-host"
PI_RELEASE_URL = "https://github.com/badlogic/pi-mono/releases/latest"


def _ws_token(websocket: WebSocket) -> str:
    header = websocket.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return websocket.query_params.get("token", "")


async def ws_pi_host(websocket: WebSocket) -> None:
    """Dial-in control channel (mounted at /ws/pi-host, no /api prefix).

    Read-loop discipline: exactly one reader per socket (this task);
    transports only write. Every inbound frame goes to the
    DeviceConnection state machine, which routes pi lines to the active
    transport and manages the spawn handshake."""
    factory = getattr(websocket.app.state, "db_session_factory", None)
    registry: DeviceRegistry | None = getattr(
        websocket.app.state, "pi_device_registry", None
    )
    if factory is None or registry is None:  # runtime off / no db
        await websocket.close(code=4401, reason="pi runtime not enabled")
        return

    token = _ws_token(websocket)
    async with factory() as session:
        row = await DeviceStore(session).verify_device_token(token)
        if row is None:
            await websocket.close(code=4401, reason="unknown device token")
            return
        runner_id, runner_name = row.id, row.name

    await websocket.accept()
    conn: DeviceConnection = registry.attach(runner_id, runner_name, websocket)
    async with factory() as session:
        await DeviceStore(session).touch_last_seen(runner_id)
        await session.commit()
    log.info("device connected: %s (%s)", runner_name, runner_id)
    try:
        while True:
            text = await websocket.receive_text()
            if text:
                conn.dispatch(text)
    except Exception:  # WebSocketDisconnect and any socket failure
        pass
    finally:
        registry.detach(conn)
        log.info("device disconnected: %s (%s)", runner_name, runner_id)


ws_router = APIRouter()
ws_router.add_api_websocket_route("/ws/pi-host", ws_pi_host)
