"""Session lifecycle HTTP surface (issue #121).

POST creates a Session plus the owner's membership row in one transaction;
GET lists the caller's sessions, most-recently-active first, with a
last-message preview. Routes own commits (deps compose ``get_db_session``);
db-plane errors map to JSON once via ``octave.middleware`` (DbError -> 500).
The caller's missing Participant row fails loud — never self-healed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.errors import OwnerParticipantMissingError
from octave.db.locking import commit_writes
from octave.db.models import Event, Session, User
from octave.db.models.base import utcnow
from octave.db.session_store import (
    SessionActivityRow,
    SessionStore,
    TranscriptMessageRow,
)

__all__ = ["router"]

router = APIRouter(prefix="/sessions", tags=["sessions"])

PREVIEW_MAX_CHARS = 140


class CreateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    runtime_host: str | None = None
    """Where to run: omitted = auto (the owner's paired device if one is
    online-assigned, else this server); null or "server" = force this
    server; otherwise the named paired device. Unknown names fail loud
    at spawn (runtime contract), not here."""
    notebook_id: str | None = None
    """Shelf the page opens on (Notebook UI). Omitted = the owner's
    default "Loose pages" shelf (created on demand); an id the caller
    doesn't own is a 404."""


class SessionResponse(BaseModel):
    id: str
    title: str | None
    created_at: datetime
    last_activity: datetime
    last_message: str | None
    agent_id: str | None = None
    """The chat's chosen agent (issue #187); None = default fallback."""
    runtime_host: str | None = None
    """Runner name this session runs on; None = this server."""
    notebook_id: str | None = None
    """Notebook UI shelf; None = unshelved."""
    pinned: bool = False
    """Ribbon-tab flag (Notebook UI)."""


class SessionListResponse(BaseModel):
    items: list[SessionResponse]
    total: int
    limit: int
    offset: int


class TranscriptMessageResponse(BaseModel):
    seq: int
    kind: str
    author: str | None
    content: str | None
    timestamp: datetime
    thinking: str | None = None
    """Dialect reasoning content on assistant rows (issue #45)."""
    thinking_secs: int | None = None
    """Thinking duration in whole seconds (measured at settle), when known."""
    call_id: str | None = None
    server_id: str | None = None
    tool: str | None = None
    exposed_tool: str | None = None
    arguments: str | None = None
    is_error: bool | None = None
    """Tool card fields (issue #113); set on tool_call/tool_result rows only."""
    attachments: list[dict] | None = None
    """Ledger attachments mirrored at send (image/PDF history inline in
    the transcript); None when the message had none."""


class TranscriptListResponse(BaseModel):
    items: list[TranscriptMessageResponse]
    next_cursor: int | None
    prev_cursor: int | None = None
    """Backward-paging cursor (issue #43): echo the oldest ``seq`` returned
    to fetch the page before it; ``null`` when no older messages exist.
    Only set in ``before_seq``/``end`` mode."""


class ToolCallRequest(BaseModel):
    server_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallResponse(BaseModel):
    call_id: str
    seq: int
    """The tool_result event's seq — the frontend's dedupe key."""
    tool_call_seq: int
    tool: str
    server_id: str
    arguments: str
    content: str
    is_error: bool


def _preview(content: str | None) -> str | None:
    """Truncate the preview at the route boundary (presentation concern; the
    store returns raw content). Total length stays <= PREVIEW_MAX_CHARS."""
    if content is None or len(content) <= PREVIEW_MAX_CHARS:
        return content
    return content[: PREVIEW_MAX_CHARS - 1] + "…"


async def _require_participant_id(store: SessionStore, user: User) -> str:
    participant = await store.get_participant_for_user(user.id)
    if participant is None:
        raise OwnerParticipantMissingError(user.id)
    return participant.id


@router.post("", status_code=201)
async def create_session(
    body: CreateSessionRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> SessionResponse:
    """Create a session owned by the caller, with the caller's Participant
    as a speaker member. 201; fresh session: last_activity = created_at."""
    store = SessionStore(session)
    participant_id = await _require_participant_id(store, user)
    # Pairing-flow routing: if the owner has a dial-in device, their
    # sessions run on THEIR machine automatically (no clicks).
    # plain values only: rollback inside commit_writes expires ORM state,
    # and a lazy attribute load would detonate in the retry's greenlet.
    owner_id, part_id, title = user.id, participant_id, body.title
    # Shelf resolution: explicit id (must be the caller's) else the default
    # "Loose pages" notebook, created on demand. Plain values out of the
    # transaction so the response never touches expired ORM state.
    notebook_id = body.notebook_id
    if notebook_id is not None:
        from octave.db.notebook_store import NotebookStore

        if await NotebookStore(session).get_for_user(notebook_id, user.id) is None:
            raise HTTPException(status_code=404, detail="notebook not found")
    if "runtime_host" in body.model_fields_set:
        # Explicit choice: null/"server" = this box, else pin the device.
        chosen = body.runtime_host
        host = None if chosen in (None, "", "server") else chosen
    else:
        # Auto (pairing-flow default): owner's dial-in device if any.
        from octave.db.device_store import DeviceStore

        device = await DeviceStore(session).device_for_user(user.id)
        host = device.name if device else None
    row = await commit_writes(
        session,
        lambda: _create_page(
            session, store, owner_id, part_id, title, host, notebook_id
        ),
    )
    return SessionResponse(
        id=row.id,
        title=row.title,
        created_at=row.created_at,
        last_activity=row.created_at,
        last_message=None,
        agent_id=None,
        runtime_host=_external_host(row.runtime_host),
        notebook_id=row.notebook_id,
        pinned=bool(row.pinned),
    )


async def _create_page(
    session: AsyncSession,
    store: SessionStore,
    owner_id: str,
    part_id: str,
    title: str | None,
    host: str | None,
    notebook_id: str | None,
) -> Session:
    """create_session + default-shelf ensure, in one re-runnable unit for
    commit_writes (the shelf insert rolls back with the page on BUSY)."""
    if notebook_id is None:
        from octave.db.models.notebooks import DEFAULT_NOTEBOOK_NAME
        from octave.db.notebook_store import NotebookStore

        shelf = await NotebookStore(session).default_for_user(
            owner_id, name=DEFAULT_NOTEBOOK_NAME
        )
        notebook_id = shelf.id
    return await store.create_session(
        owner_user_id=owner_id,
        owner_participant_id=part_id,
        title=title,
        title_source=("user" if title else None),
        runtime_host=host,
        notebook_id=notebook_id,
    )


def _to_response(row: SessionActivityRow) -> SessionResponse:
    return SessionResponse(
        id=row.id,
        title=row.title,
        created_at=row.created_at,
        last_activity=row.last_activity,
        last_message=_preview(row.last_message),
        agent_id=row.agent_id,
        runtime_host=_external_host(row.runtime_host),
        notebook_id=row.notebook_id,
        pinned=row.pinned,
    )


def _external_host(value: str | None) -> str | None:
    """The schema sentinel ``"local"`` (NOT NULL column) never crosses the
    wire: the API contract is ``None`` = this server, a name = device."""
    return None if value in (None, "local") else value


class RuntimeHostBody(BaseModel):
    runtime_host: str | None = None


class PinBody(BaseModel):
    pinned: bool


class CollabProfileBody(BaseModel):
    """"Ask me like I'm…' calibration. areas maps area-id -> level-id
    (see pi_bridge.collab); unknown keys/levels are dropped, never stored —
    a typo must not silently disable the whole profile's rendering."""

    areas: dict[str, str] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=2000)


class HandoffBody(BaseModel):
    to_runtime_host: str
    """'local' or a runner name. Empty/'server' → local."""


class UpdateSessionBody(BaseModel):
    """Page housekeeping (Notebook UI): rename and/or re-shelve.

    ``model_fields_set`` distinguishes 'absent' (no change) from explicit
    null (clear): title:null clears the manual title; notebook_id:null
    unshelves. The UI only ever sends concrete values."""

    title: str | None = Field(default=None, max_length=200)
    notebook_id: str | None = None


@router.patch("/{session_id}")
async def update_session(
    session_id: str,
    body: UpdateSessionBody,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, object]:
    """Rename a page and/or move it between notebooks (Notebook UI).

    Owner or participant (resolve_access, same gate as pin). A foreign
    target notebook 404s — no existence leak. When pi is live for the
    page, the new title is also pushed as ``set_session_name`` so pi's
    own listings agree; that push is best-effort, never failed here."""
    fields = body.model_fields_set
    if not fields & {"title", "notebook_id"}:
        raise HTTPException(status_code=422, detail="nothing to update")
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    if "notebook_id" in fields and body.notebook_id is not None:
        from octave.db.models import Notebook

        nb = await session.get(Notebook, body.notebook_id)
        if nb is None or nb.created_by_user_id != user.id:
            raise HTTPException(status_code=404, detail="notebook not found")

    values: dict[str, object] = {"updated_at": utcnow()}
    if "title" in fields:
        values["title"] = body.title
        # A manual rename locks the title (the auto-namer never touches
        # 'user'); clearing via title:null resets to None so auto resumes.
        values["title_source"] = "user" if body.title else None
    if "notebook_id" in fields:
        values["notebook_id"] = body.notebook_id
    await commit_writes(
        session,
        lambda: session.execute(
            Session.__table__.update()
            .where(Session.id == session_id)
            .values(**values)
        ),
    )

    if "title" in fields and body.title:
        runtime = getattr(request.app.state, "pi_runtime", None)
        client = runtime.supervisor.client(session_id) if runtime else None
        if client is not None:
            import asyncio

            async def _tell_pi() -> None:
                try:
                    await client.request("set_session_name", name=body.title)
                except Exception:  # noqa: BLE001 - pi naming is cosmetic here
                    pass

            asyncio.get_running_loop().create_task(_tell_pi())

    row = await session.get(Session, session_id)
    return {
        "id": session_id,
        "title": row.title if row else None,
        "notebook_id": row.notebook_id if row else None,
    }


class AgentBody(BaseModel):
    agent_id: str | None = None


@router.put("/{session_id}/agent")
async def set_chat_agent(
    request: Request,
    session_id: str,
    body: AgentBody,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str | None]:
    """Choose the page's agent (issue #187). null = the home default
    persona. Takes effect at the next spawn — a running pi baked its
    prompt at launch (same contract as the collab profile)."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    if body.agent_id is not None:
        from octave.db.agent_store import AgentDefinitionStore

        if await AgentDefinitionStore(session).get(body.agent_id) is None:
            raise HTTPException(status_code=400, detail="unknown agent_id")
    await commit_writes(
        session,
        lambda: session.execute(
            Session.__table__.update()
            .where(Session.id == session_id)
            .values(agent_id=body.agent_id)
        ),
    )
    # Model follows the agent. A live pi switches now (set_model); the
    # prompt/persona still applies at next spawn (documented contract).
    # Best-effort: a switch hiccup must not fail the picker write.
    pi = getattr(request.app.state, "pi_runtime", None)
    if pi is not None:
        try:
            await pi.apply_agent_model(session_id)
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning(
                "agent-change model switch failed for %s", session_id, exc_info=True
            )
    return {"agent_id": body.agent_id}


@router.patch("/{session_id}/pin")
async def set_pin(
    session_id: str,
    body: PinBody,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, bool]:
    """Ribbon-tab toggle (Notebook UI). Owner/participant; 404 mirrors the
    resolve_access verdicts (no existence leak)."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    await commit_writes(
        session,
        lambda: session.execute(
            Session.__table__.update()
            .where(Session.id == session_id)
            .values(pinned=body.pinned)
        ),
    )
    return {"pinned": body.pinned}


@router.get("/{session_id}/profile")
async def get_collab_profile(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Collaboration profile (null when unset). Owner/participant."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    profile = await store.get_collab_profile(session_id)
    return {"profile": profile}


@router.put("/{session_id}/profile")
async def set_collab_profile(
    session_id: str,
    body: CollabProfileBody,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Set the calibration. Takes effect from the next spawn: the profile
    rides the launch args, and an already-running session's baked prompt
    is unchanged mid-flight (same contract as agent-prompt edits)."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    from octave.pi_bridge.collab import AREAS, LEVELS

    areas = {
        k: v
        for k, v in body.areas.items()
        if k in AREAS and v in LEVELS
    }
    notes = body.notes.strip() if body.notes and body.notes.strip() else None
    profile = {"areas": areas, "notes": notes}
    await commit_writes(
        session,
        lambda: session.execute(
            Session.__table__.update()
            .where(Session.id == session_id)
            .values(collab_profile=profile)
        ),
    )
    # Cheap honesty check: the stored profile must render (or be None).
    from octave.pi_bridge.collab import build_collab_prompt

    build_collab_prompt(profile)
    return {"profile": profile}


@router.patch("/{session_id}/runtime-host")
async def set_runtime_host(
    session_id: str,
    body: RuntimeHostBody,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> SessionResponse:
    """Pin an UNUSED session to a runner (or back to the server).

    The chat's machine picker. Deliberately narrow: only a session with
    no transcript events and no supervised process may move — a session
    that has already spoken has its pi transcript on that machine, and
    switching hosts there would silently orphan its context. Once the
    first message lands the runner is fixed for the session's life."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict != "granted":
        raise HTTPException(status_code=403, detail="Not your session")
    from octave.pi_bridge.supervisor import SessionLiveness

    runtime = getattr(request.app.state, "pi_runtime", None)
    if runtime is not None:
        status = runtime.supervisor.status(session_id)
        if status is not None and status.liveness in (
            SessionLiveness.SPAWNING,
            SessionLiveness.LIVE,
        ):
            raise HTTPException(
                status_code=409,
                detail="session is already running — start a new chat to move it",
            )
    events = await session.scalar(
        select(func.count()).select_from(Event).where(Event.session_id == session_id)
    )
    if events:
        raise HTTPException(
            status_code=409,
            detail="session already has messages — start a new chat to move it",
        )
    chosen = body.runtime_host
    host = None if chosen in (None, "", "server") else chosen

    async def _mutate() -> None:
        row = await session.get(Session, session_id)
        if row is None:  # raced with delete
            raise HTTPException(status_code=404, detail="Session not found")
        row.runtime_host = host or "local"

    await commit_writes(session, _mutate)
    await session.commit()
    row = await session.get(Session, session_id)
    return SessionResponse(
        id=session_id,
        title=row.title if row else None,
        created_at=row.created_at if row else None,
        last_activity=row.created_at if row else None,
        last_message=None,
        agent_id=None,
        runtime_host=_external_host(row.runtime_host) if row else None,
    )


@router.post("/{session_id}/handoff")
async def handoff_session(
    session_id: str,
    body: HandoffBody,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Move the session's pi home to another machine (ADR 0006).

    Owner-only: handoff rewrites where the transcript lives, which is
    an account-level action, not a collaborator's. The live pi (if
    any) is stopped, the transcript is exported from the old home (or
    the rolling mirror when it is offline) and imported on the target;
    both-sides-appended forks a "(continued)" page instead of merging.
    The next prompt spawns lazily on the new home."""
    from octave.pi_bridge.handoff import HandoffError

    verdict = await SessionStore(session).resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict != "granted":
        raise HTTPException(status_code=403, detail="Not your session")
    owner = await SessionStore(session).get_session_owner(session_id)
    if owner != user.id:
        raise HTTPException(
            status_code=403, detail="only the session owner can move it"
        )
    runtime = getattr(request.app.state, "pi_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="pi runtime not enabled")
    try:
        return await runtime.handoff(session_id, body.to_runtime_host)
    except HandoffError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("")
async def list_sessions(
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> SessionListResponse:
    """The caller's current memberships, most-recently-active first
    (transcript activity, fallback created_at), paginated."""
    store = SessionStore(session)
    participant_id = await _require_participant_id(store, user)
    rows, total = await store.list_sessions(
        participant_id=participant_id, limit=limit, offset=offset
    )
    return SessionListResponse(
        items=[_to_response(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{session_id}/messages")
async def list_session_messages(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
    cursor: int | None = Query(None, ge=0),
    before_seq: int | None = Query(None, ge=1),
    end: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
) -> TranscriptListResponse:
    """Session transcript page: ``user_message``/``assistant_message``
    events, cursor-paginated by ``seq`` (#99 convention). Default and
    ``cursor`` mode: forward, oldest-first, ``next_cursor`` terminates.
    ``end=true``: the newest page (chat-open, issue #43); ``before_seq=N``:
    the page just below ``seq`` N — both render oldest-first within the
    page and carry ``prev_cursor`` (null when no older messages remain).
    Combining modes → 422. Access: owner or current participant —
    404 unknown session, 403 forbidden (mirrors the WS join guard)."""
    modes = [x is not None for x in (cursor, before_seq)] + [end]
    if sum(modes) > 1:
        raise HTTPException(
            status_code=422, detail="cursor, before_seq and end are mutually exclusive"
        )
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict == "denied":
        raise HTTPException(status_code=403, detail="Not a member of this session")

    if end or before_seq is not None:
        rows = await store.list_message_page_before(
            session_id, before_seq=before_seq, limit=limit + 1
        )
        has_older = len(rows) > limit
        page = sorted(rows[:limit], key=lambda row: row.seq)
        items = [_to_message_response(row) for row in page]
        prev_cursor = page[0].seq if has_older and page else None
        return TranscriptListResponse(
            items=items, next_cursor=None, prev_cursor=prev_cursor
        )

    rows = await store.list_message_page(
        session_id, after_seq=cursor or 0, limit=limit + 1
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    items = [_to_message_response(row) for row in page]
    next_cursor = page[-1].seq if has_more else None
    return TranscriptListResponse(items=items, next_cursor=next_cursor)


def _to_message_response(row: TranscriptMessageRow) -> TranscriptMessageResponse:
    return TranscriptMessageResponse(
        seq=row.seq,
        kind=row.kind,
        author=row.author_label,
        content=row.content,
        timestamp=row.created_at,
        thinking=row.thinking,
        thinking_secs=row.thinking_secs,
        call_id=row.call_id,
        server_id=row.server_id,
        tool=row.tool,
        exposed_tool=row.exposed_tool,
        arguments=row.arguments,
        is_error=row.is_error,
        attachments=row.attachments,
    )


@router.delete("/{session_id}", status_code=204)
async def delete_session(
    request: Request,
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Soft delete (G): tombstone an owned page — undoable from the
    snackbar until the purge sweep hard-CASCADEs it. Owner-only: a live
    participant may read but never destroy. 404 unknown/already-deleted,
    403 exists-but-not-owner, 409 while a pi process is live ("stop it
    first" — the UI offers stop-then-delete), 204 on success. Children
    stay until purge; every read path filters the tombstone."""
    store = SessionStore(session)
    owner = await store.get_session_owner(session_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if owner != user.id:
        raise HTTPException(
            status_code=403, detail="Only the owner can delete this session"
        )
    runtime = getattr(request.app.state, "pi_runtime", None)
    supervisor = getattr(runtime, "supervisor", None)
    status_fn = getattr(supervisor, "status", None)
    if status_fn is not None:
        from octave.pi_bridge.supervisor import SessionLiveness

        status = status_fn(session_id)
        if status is not None and status.liveness in (
            SessionLiveness.SPAWNING,
            SessionLiveness.LIVE,
        ):
            raise HTTPException(
                status_code=409,
                detail="session is running — stop it before deleting",
            )
    await store.soft_delete_session(session_id)
    await session.commit()
    return Response(status_code=204)


@router.post("/{session_id}/restore")
async def restore_session(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    """G undo: revive one's own tombstoned page (pins, margin notes and
    transcript all come back whole — children were never touched). 404
    unknown/not-deleted, 403 not-owner. The caller refetches lists."""
    rowcount = await SessionStore(session).restore_session(session_id, user.id)
    if rowcount == 0:
        raise HTTPException(
            status_code=404, detail="No deleted session to restore"
        )
    await session.commit()
    return {"id": session_id, "restored": "true"}


# -- margin notes (D5 desktop margin column) ----------------------------------


class MarginCreateBody(BaseModel):
    kind: Literal["note", "pin"] = "note"
    body: str = Field(min_length=1, max_length=4000)
    source_seq: int | None = None
    """For pins: the transcript seq being quoted (hover-highlight anchor)."""


def _margin_dto(row) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "body": row.body,
        "source_seq": row.source_seq,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("/{session_id}/margins")
async def list_margins(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    """The page's margin column (participants, like pin). Oldest first."""
    from octave.db.margin_store import MarginStore

    verdict = await SessionStore(session).resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    rows = await MarginStore(session).list_for_session(session_id)
    return [_margin_dto(r) for r in rows]


@router.post("/{session_id}/margins", status_code=201)
async def create_margin(
    session_id: str,
    body: MarginCreateBody,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Pin a response or jot a note into the page margin."""
    from octave.db.margin_store import MarginStore

    verdict = await SessionStore(session).resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=422, detail="body must not be blank")
    row = await commit_writes(
        session,
        lambda: MarginStore(session).create(
            session_id=session_id,
            author_user_id=user.id,
            body=text,
            kind=body.kind,
            source_seq=body.source_seq,
        ),
    )
    return _margin_dto(row)


@router.delete("/{session_id}/margins/{note_id}", status_code=204)
async def delete_margin(
    session_id: str,
    note_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> None:
    from octave.db.margin_store import MarginStore

    verdict = await SessionStore(session).resolve_access(session_id, user.id)
    if verdict != "granted":
        raise HTTPException(
            status_code=404 if verdict == "missing" else 403,
            detail="session not found" if verdict == "missing" else "not your session",
        )
    removed = await commit_writes(
        session, lambda: MarginStore(session).delete(note_id, session_id)
    )
    if not removed:
        raise HTTPException(status_code=404, detail="margin note not found")
