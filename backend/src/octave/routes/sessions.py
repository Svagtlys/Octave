"""Session lifecycle HTTP surface (issue #121).

POST creates a Session plus the owner's membership row in one transaction;
GET lists the caller's sessions, most-recently-active first, with a
last-message preview. Routes own commits (deps compose ``get_db_session``);
db-plane errors map to JSON once via ``octave.middleware`` (DbError -> 500).
The caller's missing Participant row fails loud — never self-healed.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from octave.agent.registry import AgentRegistry
from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.errors import OwnerParticipantMissingError
from octave.db.event_store import EventStore
from octave.db.models import Session as SessionModel
from octave.db.models import User
from octave.db.session_store import (
    SessionActivityRow,
    SessionStore,
    TranscriptMessageRow,
)
from octave.db.types import AgentAssignments, EventKind
from octave.mcp.deps import get_tool_registry
from octave.mcp.errors import McpConfigError, McpError, McpNotConnectedError
from octave.mcp.registry import ToolRegistry
from octave.tools import exposed_tool_name
from octave.websocket.hub import get_hub

__all__ = ["router"]

router = APIRouter(prefix="/sessions", tags=["sessions"])

PREVIEW_MAX_CHARS = 140


class CreateSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class SessionResponse(BaseModel):
    id: str
    title: str | None
    created_at: datetime
    last_activity: datetime
    last_message: str | None
    agent_id: str | None = None
    """The chat's chosen agent (issue #187); None = default fallback."""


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
    call_id: str | None = None
    server_id: str | None = None
    tool: str | None = None
    exposed_tool: str | None = None
    arguments: str | None = None
    is_error: bool | None = None
    """Tool card fields (issue #113); set on tool_call/tool_result rows only."""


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


async def _require_participant_id(
    store: SessionStore, user: User
) -> str:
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
    row = await store.create_session(
        owner_user_id=user.id,
        owner_participant_id=participant_id,
        title=body.title,
    )
    await session.commit()
    return SessionResponse(
        id=row.id,
        title=row.title,
        created_at=row.created_at,
        last_activity=row.created_at,
        last_message=None,
        agent_id=None,
    )


def _to_response(row: SessionActivityRow) -> SessionResponse:
    return SessionResponse(
        id=row.id,
        title=row.title,
        created_at=row.created_at,
        last_activity=row.last_activity,
        last_message=_preview(row.last_message),
        agent_id=row.agent_id,
    )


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


class SessionAgentResponse(BaseModel):
    instance_id: str
    agent_id: str
    agent_name: str
    definition_status: str
    instance_status: str
    assignments: AgentAssignments


class SessionAgentListResponse(BaseModel):
    items: list[SessionAgentResponse]


@router.get("/{session_id}/agents")
async def list_session_agents(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> SessionAgentListResponse:
    """The session's running-agent roster (#184): instance fields +
    definition assignments. Membership gate mirrors
    list_session_messages (404 unknown, 403 non-member)."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict == "denied":
        raise HTTPException(status_code=403, detail="Not a member of this session")
    running = await AgentRegistry(session).list_instances(session_id=session_id)
    return SessionAgentListResponse(
        items=[
            SessionAgentResponse(
                instance_id=r.instance_id,
                agent_id=r.agent_id,
                agent_name=r.agent_name,
                definition_status=str(r.definition_status),
                instance_status=str(r.instance_status),
                assignments=r.assignments,
            )
            for r in running
        ]
    )


class SetSessionAgentRequest(BaseModel):
    agent_id: str | None


@router.patch("/{session_id}/agent")
async def set_session_agent(
    session_id: str,
    body: SetSessionAgentRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> SessionResponse:
    """Choose the chat's agent before its first message (issue #187).
    Owner-only (session-level structural decision, same gate as DELETE).
    404 unknown session; 403 non-owner; 422 unknown agent id; **409 once
    any instance exists** — the roster lock (D2). ``null`` clears the
    choice (back to default fallback) while still unlocked."""
    store = SessionStore(session)
    owner = await store.get_session_owner(session_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if owner != user.id:
        raise HTTPException(
            status_code=403, detail="Only the owner can change this session's agent"
        )
    if await store.has_any_instance(session_id):
        raise HTTPException(
            status_code=409, detail="session roster is locked (agents already spawned)"
        )
    if body.agent_id is not None:
        from octave.db.agent_store import AgentDefinitionStore

        if await AgentDefinitionStore(session).get(body.agent_id) is None:
            raise HTTPException(status_code=422, detail="Unknown agent")
    await store.set_agent(session_id, body.agent_id)
    await session.commit()
    row = await session.get(SessionModel, session_id)
    assert row is not None  # gate above proved existence; commit can't remove it
    return SessionResponse(
        id=row.id,
        title=row.title,
        created_at=row.created_at,
        last_activity=row.updated_at,
        last_message=None,
        agent_id=row.agent_id,
    )


def _to_message_response(row: TranscriptMessageRow) -> TranscriptMessageResponse:
    return TranscriptMessageResponse(
        seq=row.seq,
        kind=row.kind,
        author=row.author_label,
        content=row.content,
        timestamp=row.created_at,
        thinking=row.thinking,
        call_id=row.call_id,
        server_id=row.server_id,
        tool=row.tool,
        exposed_tool=row.exposed_tool,
        arguments=row.arguments,
        is_error=row.is_error,
    )


@router.post("/{session_id}/tool-calls", status_code=201)
async def call_session_tool(
    session_id: str,
    body: ToolCallRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> ToolCallResponse:
    """User-initiated tool call (issue #113): execute one tool, persist the
    tool_call/tool_result event pair, broadcast the merged card to joined
    sockets. Access mirrors the transcript gate (owner or live participant).
    MCP-level tool failure is transcript content (201 + is_error), never an
    HTTP error; connectivity/config failures are 409, transport 502."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict == "denied":
        raise HTTPException(status_code=403, detail="Not a member of this session")
    participant_id = await _require_participant_id(store, user)

    inventories = await registry.inventory()
    server_name = next(
        (inv.server_name for inv in inventories if inv.server_id == body.server_id),
        body.server_id,
    )
    try:
        result = await registry.call_tool(
            body.server_id, body.tool_name, body.arguments
        )
    except (McpConfigError, McpNotConnectedError) as exc:
        raise HTTPException(
            status_code=409, detail="server is not connected"
        ) from exc
    except McpError as exc:
        raise HTTPException(
            status_code=502, detail=f"tool execution failed: {exc}"
        ) from exc

    content = "\n".join(block.text for block in result.content)
    call_id = f"call_{uuid.uuid4().hex}"
    exposed = exposed_tool_name(server_name, body.tool_name)
    events = EventStore(session)
    call_event = await events.append(
        session_id,
        EventKind.TOOL_CALL,
        author_participant_id=participant_id,
        payload={
            "call_id": call_id,
            "server_id": body.server_id,
            "tool": body.tool_name,
            "exposed_tool": exposed,
            "arguments": json.dumps(body.arguments),
        },
    )
    result_event = await events.append(
        session_id,
        EventKind.TOOL_RESULT,
        author_participant_id=participant_id,
        payload={
            "call_id": call_id,
            "server_id": body.server_id,
            "tool": body.tool_name,
            "exposed_tool": exposed,
            "content": content,
            "is_error": result.is_error,
        },
    )
    await session.commit()
    await get_hub(request.app).broadcast(
        session_id,
        {
            "type": "event",
            "session_id": session_id,
            "seq": result_event.seq,
            "kind": str(EventKind.TOOL_RESULT),
            "author": user.display_name,
            "tool": body.tool_name,
            "server_id": body.server_id,
            "call_id": call_id,
            "arguments": call_event.payload["arguments"],
            "content": content,
            "is_error": result.is_error,
        },
    )
    return ToolCallResponse(
        call_id=call_id,
        seq=result_event.seq,
        tool_call_seq=call_event.seq,
        tool=body.tool_name,
        server_id=body.server_id,
        arguments=call_event.payload["arguments"],
        content=content,
        is_error=result.is_error,
    )


@router.delete("/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Hard delete an owned session (issue #160). Owner-only: a live
    participant may read but never destroy the transcript. 404 unknown id
    (repeat delete included), 403 exists-but-not-owner, 204 on success with
    an empty body. Children (participants/events/agent_instances/child
    sessions) go via schema-level FK CASCADE; the route owns the commit."""
    store = SessionStore(session)
    owner = await store.get_session_owner(session_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if owner != user.id:
        raise HTTPException(
            status_code=403, detail="Only the owner can delete this session"
        )
    await store.delete_session(session_id)
    await session.commit()
    return Response(status_code=204)
