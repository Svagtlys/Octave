"""WebSocket endpoint: authed hub routing chat to the pi runtime (ADR 0004).

Chat frames (user_message/pi_*) reach the supervised pi process behind
``app.state.pi_runtime``; the legacy in-house loop path was deleted with
the parity gate. Without a configured runtime the endpoint still serves
identity/join/pong but prompts answer with a config error.


Identity (issue #122): browsers attach same-origin cookies to the WS
upgrade, so the handshake resolves the ``octave_session`` cookie via the
same ``AuthService.resolve_session`` the HTTP deps use — no token in
query strings, nothing leaking into access logs (spec: WebSocket
identity). Failures close before ``accept()``: 4401 (no/invalid/expired
session), 4403 (join of a session the user neither owns nor
participates in).

**Known gap, recorded (spec):** identity is checked at handshake and per
``join``; an already-open socket survives account deactivation until it
reconnects. Accepted for 1.0 — periodic revalidation on heartbeat is a
noted follow-up, not an oversight.

The WS scope has no request-scoped dependency injection, so the handler
builds a transient ``AsyncSession`` from ``app.state.db_session_factory``
and owns its transaction (commit after the idle-expiry slide).
"""

import base64
import json
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, WebSocket
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.pi_bridge import doc_bridge
from octave.auth.config import AuthSettings
from octave.auth.deps import SESSION_COOKIE
from octave.auth.passwords import Argon2Hasher
from octave.auth.service import AuthService
from octave.auth.sliding import slide_session
from octave.auth.store import AuthStore
from octave.db.models import Participant, Session, SessionParticipant
from octave.db.models.base import utcnow
from octave.websocket.hub import get_hub

router = APIRouter()


def _service_factory(
    websocket: WebSocket,
) -> Callable[[AsyncSession], Awaitable[AuthService]]:
    """Transient-session AuthService factory; hasher/settings come from
    app.state exactly like octave.auth.deps (tests wire DummyHasher)."""

    async def _build(session: AsyncSession) -> AuthService:
        hasher = getattr(websocket.app.state, "auth_hasher", None) or Argon2Hasher()
        settings = getattr(websocket.app.state, "auth_settings", None) or AuthSettings()
        return AuthService(store=AuthStore(session), hasher=hasher, settings=settings)

    return _build


def _ws_settings(websocket: WebSocket) -> AuthSettings:
    return getattr(websocket.app.state, "auth_settings", None) or AuthSettings()


async def _resolve_identity(websocket: WebSocket) -> str | None:
    """Cookie -> user id (or None). Pure read (issue #161); the idle-expiry
    slide runs best-effort on its own transaction via ``slide_session``."""
    factory = getattr(websocket.app.state, "db_session_factory", None)
    if factory is None:
        return None
    token = websocket.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    async with factory() as session:
        service = await _service_factory(websocket)(session)
        resolved = await service.resolve_session(token)
    if resolved is None:
        return None
    await slide_session(factory, token, settings=_ws_settings(websocket), now=utcnow())
    return resolved[0].id


async def _may_join(user_id: str, session_id: str, websocket: WebSocket) -> bool:
    """Owner or current participant of the target session."""
    factory = websocket.app.state.db_session_factory
    async with factory() as db:
        owner = await db.scalar(
            select(Session.id).where(
                Session.id == session_id,
                Session.created_by_user_id == user_id,
                Session.deleted_at.is_(None),
            )
        )
        if owner is not None:
            return True
        # Non-owner: must hold a live participant row (left_at NULL).
        participant = await db.scalar(
            select(SessionParticipant.session_id)
            .join(Participant, Participant.id == SessionParticipant.participant_id)
            .join(Session, Session.id == SessionParticipant.session_id)
            .where(
                SessionParticipant.session_id == session_id,
                Participant.user_id == user_id,
                SessionParticipant.left_at.is_(None),
                Session.deleted_at.is_(None),
            )
        )
        return participant is not None


# pi runtime command frames -> PiRuntime method (P1-7). Membership is
# gated per frame exactly like user_message; response deltas/tools/status
# arrive via the hub broadcast sink, not the requesting socket.
_PI_COMMANDS = {
    "pi_steer": "steer",
    "pi_follow_up": "follow_up",
    "pi_abort": "abort",
}


async def _handle_pi_command(
    websocket: WebSocket, runtime: object, kind: str, session_id: str, message: dict
) -> None:
    method = _PI_COMMANDS[kind]
    try:
        if method == "abort":
            await runtime.abort(session_id)  # type: ignore[attr-defined]
        else:
            await getattr(runtime, method)(session_id, str(message.get("content", "")))
    except Exception as exc:  # noqa: BLE001 — frame failures never kill the socket
        await websocket.send_text(json.dumps({"type": "error", "error": str(exc)}))


# Accepted image MIME types forwarded to the pi harness. Mirrors what the
# vision models + pi ImageContent support (pi-ai reads these via sharp).
_IMAGE_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)
_MAX_IMAGES_PER_MESSAGE = 4
_MAX_IMAGE_B64 = 8 * 1024 * 1024  # base64 chars ≈ 6 MB binary


def _sanitize_images(raw: object) -> list[dict] | None:
    """Validate a ``user_message.images`` array into pi ImageContent
    objects. Returns None when absent/empty. Raises ValueError on the
    first offending entry — the caller turns that into an error frame,
    never a partial send."""
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw:
        raise ValueError("images must be a non-empty array")
    if len(raw) > _MAX_IMAGES_PER_MESSAGE:
        raise ValueError(f"at most {_MAX_IMAGES_PER_MESSAGE} images per message")
    out: list[dict] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"images[{i}] must be an object")
        mime = item.get("mimeType") or item.get("mime_type")
        data = item.get("data")
        if not isinstance(mime, str) or mime not in _IMAGE_MIMES:
            raise ValueError(
                f"images[{i}].mimeType must be one of "
                f"{', '.join(sorted(_IMAGE_MIMES))}"
            )
        if not isinstance(data, str) or not data:
            raise ValueError(f"images[{i}].data must be non-empty base64")
        if len(data) > _MAX_IMAGE_B64:
            raise ValueError(f"images[{i}] exceeds the {_MAX_IMAGE_B64} B base64 limit")
        out.append({"type": "image", "data": data, "mimeType": mime})
    return out or None


async def _mirror_chat_images(
    app_state: object, session_id: str, user_id: str, images: list[dict]
) -> None:
    """Copy inbound chat images into the page ledger (session_files).

    Best-effort by design: a ledger hiccup must never sink the user's
    prompt. Returns ledger metadata (id/filename/mime/kind) for the
    messages-row payload — empty list on any failure."""
    import base64
    import logging

    from octave.db.file_store import SessionFileStore, resolve_files_root
    from octave.db.models.files import VIEWABLE_MIMES

    log = logging.getLogger(__name__)
    factory = getattr(app_state, "db_session_factory", None)
    if factory is None:
        return
    try:
        root = getattr(app_state, "files_root", None)
        if root is None:
            async with factory() as probe:
                url = str(probe.get_bind().url)
            root = resolve_files_root(url)
            app_state.files_root = root  # cheap one-shot cache
        metas: list[dict] = []
        async with factory() as db:
            store = SessionFileStore(db)
            for i, img in enumerate(images):
                mime = str(img.get("mimeType", ""))
                if mime not in VIEWABLE_MIMES:
                    continue
                data = base64.b64decode(img.get("data", ""))
                if not data:
                    continue
                ext = {
                    "image/png": ".png",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                }.get(mime, ".jpg")
                row = await store.add(
                    session_id=session_id,
                    user_id=user_id,
                    data=data,
                    filename=f"image-{i + 1}{ext}",
                    mime=mime,
                    source="chat",
                    files_root=root,
                )
                metas.append(
                    {
                        "id": row.id,
                        "filename": row.filename,
                        "mime": mime,
                        "kind": "image",
                    }
                )
            await db.commit()
        return metas
    except Exception:  # noqa: BLE001 — ledger is never fatal
        log.warning("chat image ledger failed for %s", session_id, exc_info=True)
        return []


async def _mirror_chat_docs(
    app_state: object, session_id: str, user_id: str, docs: list[dict]
) -> None:
    """Copy inbound chat PDFs into the page ledger (bytes kept, viewer-
    downloadable). Best-effort; returns ledger metadata for the messages
    row, same posture as _mirror_chat_images."""
    import base64
    import logging

    from octave.db.file_store import SessionFileStore, resolve_files_root

    log = logging.getLogger(__name__)
    factory = getattr(app_state, "db_session_factory", None)
    if factory is None:
        return
    try:
        root = getattr(app_state, "files_root", None)
        if root is None:
            async with factory() as probe:
                root = resolve_files_root(str(probe.get_bind().url))
            app_state.files_root = root
        metas: list[dict] = []
        async with factory() as db:
            store = SessionFileStore(db)
            for i, doc in enumerate(docs):
                data = base64.b64decode(doc["data"])
                if not data:
                    continue
                row = await store.add(
                    session_id=session_id,
                    user_id=user_id,
                    data=data,
                    filename=doc["name"],
                    mime="application/pdf",
                    source="chat",
                    files_root=root,
                )
                metas.append(
                    {
                        "id": row.id,
                        "filename": row.filename,
                        "mime": "application/pdf",
                        "kind": "doc",
                    }
                )
            await db.commit()
        return metas
    except Exception:  # noqa: BLE001 — ledger is never fatal
        log.warning("chat doc ledger failed for %s", session_id, exc_info=True)
        return []


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    user_id = await _resolve_identity(websocket)
    if user_id is None:
        # Close BEFORE accept: anonymous sockets never open.
        await websocket.close(code=4401)
        return
    await websocket.accept()
    hub = get_hub(websocket.app)
    joined: set[str] = set()
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            if message.get("type") == "join":
                session_id = message.get("session_id", "")
                if not await _may_join(user_id, session_id, websocket):
                    await websocket.close(code=4403)
                    return
                hub.join(session_id, websocket)
                joined.add(session_id)
                # runtime declaration (P1-8): the client learns which
                # dialect its transcript arrives in, at join time.
                pi_mode = getattr(websocket.app.state, "pi_runtime", None) is not None
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "joined",
                            "session_id": session_id,
                            "runtime": "pi" if pi_mode else "none",
                        }
                    )
                )
                continue
            if message.get("type") == "user_message":
                session_id = message.get("session_id", "")
                content = message.get("content", "")
                if not await _may_join(user_id, session_id, websocket):
                    await websocket.close(code=4403)
                    return
                runtime = getattr(websocket.app.state, "pi_runtime", None)
                # Ledger mirroring precedes the runtime check: images
                # belong to the page even when no agent is configured.
                try:
                    images = _sanitize_images(message.get("images"))
                except ValueError as exc:
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": str(exc)})
                    )
                    continue
                attachment_metas: list[dict] = []
                if images:
                    attachment_metas += await _mirror_chat_images(
                        websocket.app.state, session_id, user_id, images
                    )
                try:
                    docs = doc_bridge.sanitize_docs(message.get("files"))
                except ValueError as exc:
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": str(exc)})
                    )
                    continue
                if docs:
                    attachment_metas += await _mirror_chat_docs(
                        websocket.app.state, session_id, user_id, docs
                    )
                if runtime is None:
                    await websocket.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "error": "agent runtime not configured "
                                "(set OCTAVE_PI_RUNTIME_ENABLED=1)",
                            }
                        )
                    )
                else:
                    # Fire-and-forget prompt; the answer streams back to
                    # every joined socket as pi_event frames (P1-6/7).
                    try:
                        wire_text = content
                        if docs:
                            blocks = [
                                doc_bridge.extract_pdf_text(
                                    base64.b64decode(d["data"]), d["name"]
                                )
                                for d in docs
                            ]
                            wire_text = doc_bridge.splice_docs(content, blocks)
                        if images:
                            disposition = await runtime.prompt(
                                session_id, wire_text, images=images
                            )
                        else:
                            disposition = await runtime.prompt(session_id, wire_text)
                    except Exception as exc:  # noqa: BLE001
                        await websocket.send_text(
                            json.dumps({"type": "error", "error": str(exc)})
                        )
                    else:
                        # Durable transcript row for what the user typed —
                        # accepted OR queued (a steer is still a message).
                        del disposition  # (record regardless of disposition)
                        await runtime.record_user_message(
                            session_id, user_id, content, attachments=attachment_metas or None
                        )
                continue
            if message.get("type") in _PI_COMMANDS or message.get("type") in (
                "pi_set_model",
                "pi_ui_response",
            ):
                session_id = message.get("session_id", "")
                if not await _may_join(user_id, session_id, websocket):
                    await websocket.close(code=4403)
                    return
                runtime = getattr(websocket.app.state, "pi_runtime", None)
                if runtime is None:
                    await websocket.send_text(
                        json.dumps(
                            {"type": "error", "error": "pi runtime not enabled"}
                        )
                    )
                    continue
                try:
                    if message["type"] == "pi_set_model":
                        await runtime.set_model(  # type: ignore[attr-defined]
                            session_id,
                            str(message.get("provider", "")),
                            str(message.get("model_id", "")),
                        )
                    elif message["type"] == "pi_ui_response":
                        await runtime.respond_ui(  # type: ignore[attr-defined]
                            session_id,
                            str(message.get("request_id", "")),
                            {
                                k: message[k]
                                for k in ("confirmed", "value", "cancelled")
                                if k in message
                            },
                        )
                    else:
                        await _handle_pi_command(
                            websocket, runtime, message["type"], session_id, message
                        )
                except Exception as exc:  # noqa: BLE001
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": str(exc)})
                    )
                continue
            response = {
                "type": "pong",
                "payload": message.get("payload", ""),
            }
            await websocket.send_text(json.dumps(response))
    except Exception:
        await websocket.close()
    finally:
        for session_id in joined:
            hub.leave(session_id, websocket)
