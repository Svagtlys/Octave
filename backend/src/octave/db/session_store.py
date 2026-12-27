"""Session lifecycle queries: create + membership-scoped activity listing.

Plane-owned store over one caller-supplied ``AsyncSession`` — same contract as
``EventStore``/``VaultStore``/``McpConfigStore``: **never commits**; routes own
transaction boundaries (``octave.db.deps.get_db_session``).

Activity and preview are transcript-derived (2026-11-20 design spec):
``last_activity`` is ``COALESCE(MAX(events.created_at), sessions.created_at)``
and ``last_message`` the content of the latest ``user_message`` /
``assistant_message`` event (other kinds never produce a preview). Correlated
scalar subqueries keep ``ORDER BY``/``LIMIT``/``OFFSET`` a single statement
without ``GROUP BY``; the preview subquery rides the unique index
``(session_id, seq)``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.agent_store import DEFAULT_AGENT_ID
from octave.db.models import (
    Agent,
    Event,
    Participant,
    Session,
    SessionParticipant,
)
from octave.db.models.base import utcnow
from octave.db.types import EventKind

__all__ = [
    "AccessVerdict",
    "SessionActivityRow",
    "SessionStore",
    "TranscriptMessageRow",
]

_MESSAGE_KINDS = (str(EventKind.USER_MESSAGE), str(EventKind.ASSISTANT_MESSAGE))
_TOOL_KINDS = (str(EventKind.TOOL_CALL), str(EventKind.TOOL_RESULT))
_TRANSCRIPT_PAGE_KINDS = _MESSAGE_KINDS + _TOOL_KINDS
"""Transcript-page filter (issue #113): chat rows plus tool cards. Session
preview subqueries keep _MESSAGE_KINDS — tool events never produce a preview."""

AccessVerdict = Literal["missing", "denied", "granted"]
"""Session-read access outcome (issue #151). `granted` = owner or current
participant (mirrors the WS join guard); `denied` = session exists but the
caller holds neither; `missing` = no such session. The route maps verdicts
to HTTP (404/403); the store stays HTTP-agnostic."""


@dataclass(frozen=True)
class SessionActivityRow:
    """One listed session with transcript-derived activity (raw, untruncated)."""

    id: str
    title: str | None
    created_at: datetime
    last_activity: datetime
    last_message: str | None
    agent_id: str | None = None
    """The chat's chosen agent (issue #187); None = unset (default fallback)."""
    runtime_host: str | None = None
    """Named pi runner this session runs on (ADR 0005 / pairing); None =
    this server. Surfaced so the chat UI can show and (while unused)
    choose where the session runs."""
    notebook_id: str | None = None
    """Notebook UI shelf (plan 2026-12-29); None = unshelved (should not
    occur post-backfill; rendered under “Loose pages” if it does)."""
    pinned: bool = False
    """Ribbon tab flag (Notebook UI)."""


@dataclass(frozen=True)
class TranscriptMessageRow:
    """One transcript message, raw (store-level): label and content
    unprocessed. ``author_label`` is NULL when the author row is absent
    (schema-nullable FK); ``content`` is NULL on a corrupt payload (the
    preview-subquery tolerance)."""

    seq: int
    kind: str
    author_label: str | None
    content: str | None
    created_at: datetime
    thinking: str | None = None
    """Dialect reasoning content on assistant rows (issue #45); None elsewhere."""
    thinking_secs: int | None = None
    """Wall-clock thinking duration in whole seconds, when measured at settle."""
    call_id: str | None = None
    """Tool event pairing key (issue #113); None on non-tool rows."""
    server_id: str | None = None
    tool: str | None = None
    """Original (unprefixed) MCP tool name on tool rows."""
    exposed_tool: str | None = None
    """Provider-exposed name (mcp__server__tool) on tool rows."""
    arguments: str | None = None
    """Raw JSON arguments string on tool_call rows."""
    is_error: bool | None = None
    """MCP-level failure flag on tool_result rows."""
    attachments: list[dict] | None = None
    """Ledger-backed attachments (id/filename/mime/kind) on user_message
    rows whose send mirrored images or PDFs; None elsewhere."""


def _to_transcript_row(row: Any) -> TranscriptMessageRow:
    """Map a joined ``(seq, kind, label, payload, created_at)`` row; corrupt
    payloads degrade to ``content=None`` (preview-subquery tolerance). Tool
    kinds extract their canonical payload fields (issue #113)."""
    raw: Any = row.payload
    payload = raw if isinstance(raw, dict) else {}
    if row.kind in _TOOL_KINDS:
        return TranscriptMessageRow(
            seq=row.seq,
            kind=row.kind,
            author_label=row.label,
            content=payload.get("content"),
            created_at=row.created_at,
            call_id=payload.get("call_id"),
            server_id=payload.get("server_id"),
            tool=payload.get("tool"),
            exposed_tool=payload.get("exposed_tool"),
            arguments=payload.get("arguments"),
            is_error=payload.get("is_error"),
        )
    return TranscriptMessageRow(
        seq=row.seq,
        kind=row.kind,
        author_label=row.label,
        content=payload.get("content") if isinstance(raw, dict) else None,
        created_at=row.created_at,
        thinking=payload.get("thinking"),
        thinking_secs=(
            int(payload["thinking_secs"])
            if isinstance(raw, dict) and isinstance(payload.get("thinking_secs"), int)
            else None
        ),
        attachments=(
            payload["attachments"]
            if isinstance(raw, dict) and isinstance(payload.get("attachments"), list)
            else None
        ),
    )


class SessionStore:
    """Session create/list queries. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_participant_for_user(self, user_id: str) -> Participant | None:
        """The user's speaker identity. ``None`` means the create_user
        invariant is broken — callers fail loud, never self-heal."""
        result = await self._session.execute(
            select(Participant).where(Participant.user_id == user_id)
        )
        return result.scalars().first()

    async def create_session(
        self,
        *,
        owner_user_id: str,
        owner_participant_id: str,
        title: str | None,
        title_source: str | None = None,
        runtime_host: str | None = None,
        notebook_id: str | None = None,
    ) -> Session:
        """Insert the Session (status ``active``, uuid4-hex id) and the owner's
        membership row (role ``speaker``) in one flush. Never commits.
        ``runtime_host`` names a pi runner (ADR 0005); None = local.
        ``notebook_id`` shelves the page; the route resolves the default."""
        row = Session(
            id=uuid.uuid4().hex,
            created_by_user_id=owner_user_id,
            status="active",
            title=title,
            title_source=title_source,
            runtime_host=runtime_host or "local",
            notebook_id=notebook_id,
        )
        self._session.add(row)
        self._session.add(
            SessionParticipant(
                session_id=row.id,
                participant_id=owner_participant_id,
                role="speaker",
            )
        )
        await self._session.flush()
        return row

    async def list_sessions(
        self, *, participant_id: str, limit: int, offset: int
    ) -> tuple[list[SessionActivityRow], int]:
        """Current memberships for ``participant_id``, most-recently-active
        first (``COALESCE(MAX(events.created_at), created_at)``, tie-break id
        DESC), plus the caller's total membership count. Never commits."""
        last_activity = func.coalesce(
            select(func.max(Event.created_at))
            .where(Event.session_id == Session.id)
            .correlate(Session)
            .scalar_subquery(),
            Session.created_at,
        ).label("last_activity")
        last_message_payload = (
            select(Event.payload)
            .where(
                Event.session_id == Session.id,
                Event.kind.in_(_MESSAGE_KINDS),
            )
            .order_by(Event.seq.desc())
            .limit(1)
            .correlate(Session)
            .scalar_subquery()
            .label("last_message_payload")
        )
        membership = select(SessionParticipant.session_id).where(
            SessionParticipant.participant_id == participant_id,
            SessionParticipant.left_at.is_(None),
        )
        rows = await self._session.execute(
            select(
                Session.id,
                Session.title,
                Session.created_at,
                last_activity,
                last_message_payload,
                Session.agent_id,
                Session.runtime_host,
                Session.notebook_id,
                Session.pinned,
            )
            .where(
                Session.id.in_(membership),
                Session.deleted_at.is_(None),
            )
            .order_by(last_activity.desc(), Session.id.desc())
            .limit(limit)
            .offset(offset)
        )
        total = await self._session.scalar(
            select(func.count())
            .select_from(SessionParticipant)
            .join(Session, Session.id == SessionParticipant.session_id)
            .where(
                SessionParticipant.participant_id == participant_id,
                SessionParticipant.left_at.is_(None),
                Session.deleted_at.is_(None),
            )
        )
        items: list[SessionActivityRow] = []
        for row in rows:
            raw: Any = row.last_message_payload
            content = raw.get("content") if isinstance(raw, dict) else None
            items.append(
                SessionActivityRow(
                    id=row.id,
                    title=row.title,
                    created_at=row.created_at,
                    last_activity=row.last_activity,
                    last_message=content,
                    agent_id=row.agent_id,
                    runtime_host=row.runtime_host,
                    notebook_id=row.notebook_id,
                    pinned=bool(row.pinned),
                )
            )
        return items, int(total or 0)

    async def resolve_access(self, session_id: str, user_id: str) -> AccessVerdict:
        """Owner (``created_by_user_id``) or live participant (``left_at IS
        NULL``) -> ``granted``; session row absent -> ``missing``; else
        ``denied``. Mirrors the WS join guard (``_may_join``)."""
        owner = await self._session.scalar(
            select(Session.id).where(
                Session.id == session_id,
                Session.created_by_user_id == user_id,
                Session.deleted_at.is_(None),
            )
        )
        if owner is not None:
            return "granted"
        participant = await self._session.scalar(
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
        if participant is not None:
            return "granted"
        exists = await self._session.scalar(
            select(Session.id).where(
                Session.id == session_id, Session.deleted_at.is_(None)
            )
        )
        return "missing" if exists is None else "denied"

    async def set_agent(self, session_id: str, agent_id: str | None) -> None:
        """Set (or clear) the session's chosen agent (issue #187). Bulk
        UPDATE — no ORM load; the route owns the commit and every gate
        (existence, ownership, roster lock)."""
        await self._session.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(agent_id=agent_id, updated_at=utcnow())
        )

    async def get_pi_runtime(self, session_id: str) -> tuple[str, str | None]:
        """``(runtime_host, pi_session_id)`` for the spawn plan (P1-5).
        ``pi_session_id`` NULL means "default to the Octave id" — resolved
        by :func:`octave.pi_bridge.spawn_plan.build_spawn_plan`, not here.
        Raises ``LookupError`` on an absent row (existence gating is the
        caller's; this never papers over a missing session). Never commits."""
        row = (
            await self._session.execute(
                select(Session.runtime_host, Session.pi_session_id).where(
                    Session.id == session_id
                )
            )
        ).first()
        if row is None:
            raise LookupError(f"session {session_id!r} not found")
        return str(row[0]), row[1]

    async def get_collab_profile(self, session_id: str) -> dict | None:
        """Collaboration profile for spawn injection (pi_bridge.collab).
        NULL/unset -> None. Never raises on absence — a profile lookup
        must never block a spawn; get_pi_runtime owns existence."""
        row = (
            await self._session.execute(
                select(Session.collab_profile).where(Session.id == session_id)
            )
        ).first()
        value = row[0] if row is not None else None
        return value if isinstance(value, dict) else None

    async def get_spawn_agent_prompt(self, session_id: str) -> str | None:
        """The per-chat agent's system prompt, for ``--system-prompt``
        injection at spawn (issue #187 made ``agent_id`` real at launch
        time). None = no agent set / empty prompt -> the home's
        SYSTEM.md stands (default persona)."""
        agent_fk = (
            await self._session.execute(
                select(Session.agent_id).where(Session.id == session_id)
            )
        ).scalar_one_or_none()
        if agent_fk is None:
            return None
        from octave.db.agent_store import AgentDefinitionStore

        row = await AgentDefinitionStore(self._session).get(agent_fk)
        raw = (row.assignments or {}).get("prompt") if row else None
        return raw.strip() if isinstance(raw, str) and raw.strip() else None

    async def set_pi_session(self, session_id: str, pi_session_id: str) -> None:
        """Record pi's session id after a re-ID (fork/new_session, P1-5).
        Bulk UPDATE; the caller owns the commit. Overwrites are allowed by
        design: pi's current id for the thread is the truth to persist."""
        await self._session.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(pi_session_id=pi_session_id, updated_at=utcnow())
        )

    async def get_session_agent_id(self, session_id: str) -> str | None:
        """The stored ``agent_id`` for the row (None when absent or unset)."""
        return await self._session.scalar(
            select(Session.agent_id).where(Session.id == session_id)
        )

    async def get_session_owner(self, session_id: str) -> str | None:
        """``created_by_user_id`` for the row, or ``None`` when absent (issue
        #160). The DELETE guard's read half: the route compares the owner to
        the caller (owner-only delete; participant reads stay resolve_access).
        Never commits."""
        owner: str | None = await self._session.scalar(
            select(Session.created_by_user_id).where(
                Session.id == session_id, Session.deleted_at.is_(None)
            )
        )
        return owner

    async def soft_delete_session(self, session_id: str) -> int:
        """G: tombstone an owned, not-yet-deleted session (rowcount 0 =
        unknown id or already deleted -> caller 404s). Children stay —
        every user-facing read filters ``deleted_at``, so the page vanishes
        from lists/ToC/transcripts/pins while the undo window is open, and
        ``restore_session`` brings it back whole (pins included). Hard
        CASCADE happens only at purge. Never commits."""
        result = await self._session.execute(
            update(Session)
            .where(Session.id == session_id, Session.deleted_at.is_(None))
            .values(deleted_at=utcnow(), updated_at=utcnow())
        )
        return int(cast(CursorResult[Any], result).rowcount)

    async def restore_session(self, session_id: str, owner_user_id: str) -> int:
        """Undo within any window the sweep hasn't purged: clears the
        tombstone for one's OWN deleted page (rowcount 0 = not yours /
        not deleted / gone). Never commits."""
        result = await self._session.execute(
            update(Session)
            .where(
                Session.id == session_id,
                Session.created_by_user_id == owner_user_id,
                Session.deleted_at.is_not(None),
            )
            .values(deleted_at=None, updated_at=utcnow())
        )
        return int(cast(CursorResult[Any], result).rowcount)

    async def purge_deleted(self, *, before) -> int:
        """Hard CASCADE for tombstones older than ``before`` (the sweep's
        DB half; a cron/lifespan scheduler is the follow-up). Existing
        tests' hard-delete path uses this. Never commits."""
        result = await self._session.execute(
            delete(Session).where(
                Session.deleted_at.is_not(None), Session.deleted_at < before
            )
        )
        return int(cast(CursorResult[Any], result).rowcount)

    async def delete_session(self, session_id: str) -> int:
        """Hard delete (bypasses the tombstone — sweep/tests/admin only;
        the HTTP route soft-deletes). Returns rowcount (issue #160).
        DB-level FK CASCADE (PRAGMA foreign_keys=ON) removes
        session_participants, events, agent_instances and child sessions —
        no app-side child deletes. Bulk statement: no ORM object load.
        Never commits."""
        result = await self._session.execute(
            delete(Session).where(Session.id == session_id)
        )
        return int(cast(CursorResult[Any], result).rowcount)

    async def list_message_page(
        self, session_id: str, *, after_seq: int, limit: int
    ) -> list[TranscriptMessageRow]:
        """Transcript window ``seq > after_seq`` (message kinds only), seq
        ASC, ``LIMIT limit`` — the caller over-fetches by one for a has-more
        probe. LEFT JOIN participants for the author label. Never commits."""
        rows = await self._session.execute(
            select(
                Event.seq,
                Event.kind,
                # Author label with a floor: participant label when the
                # row carries one, else the session's agent name — an
                # assistant row written without an author participant
                # rendered as "Unknown" (and NULL-agent sessions ARE
                # the default Octave persona, not "nobody").
                func.coalesce(
                    Participant.label,
                    Agent.name,
                    # no default-agent ROW on a fresh DB yet (ensure_default
                    # is lazy) — the NULL-agent persona is still Octave
                    "Octave",
                ).label("label"),
                Event.payload,
                Event.created_at,
            )
            .outerjoin(Participant, Participant.id == Event.author_participant_id)
            .join(Session, Session.id == Event.session_id)
            .outerjoin(
                Agent,
                Agent.id == func.coalesce(Session.agent_id, DEFAULT_AGENT_ID),
            )
            .where(
                Event.session_id == session_id,
                Event.kind.in_(_TRANSCRIPT_PAGE_KINDS),
                Event.seq > after_seq,
            )
            .order_by(Event.seq)
            .limit(limit)
        )
        return [_to_transcript_row(row) for row in rows]

    async def tool_results_by_call(
        self, session_id: str
    ) -> dict[str, dict[str, Any]]:
        """Latest ``tool_result`` per ``call_id`` for a page (seq ASC, so a
        retry/cancel chain keeps the LAST result). Feeds the ledger's
        expandable tool rows (input + output). Call ids are only present in
        pi-mode rows; legacy rows simply don't match."""
        rows = await self._session.execute(
            select(Event.seq, Event.payload)
            .where(
                Event.session_id == session_id,
                Event.kind == str(EventKind.TOOL_RESULT),
            )
            .order_by(Event.seq)
        )
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            payload = row.payload if isinstance(row.payload, dict) else {}
            key = str(payload.get("call_id") or "")
            if not key:
                continue
            out[key] = {
                "content": payload.get("content"),
                "is_error": bool(payload.get("is_error")),
            }
        return out

    async def list_ledger_events(self, session_id: str) -> list[TranscriptMessageRow]:
        """All ``tool_call`` + ``user_message`` events for a page, seq ASC.
        Powers the page ledger: ``tool_call`` rows become Activity entries,
        and ``user_message`` attachment refs give each mirrored file a
        provenance ``seq`` (the message that introduced it). Reuses the
        transcript row mapping so tool fields + attachments extract the
        canonical way (issue #113). Never commits."""
        rows = await self._session.execute(
            select(
                Event.seq,
                Event.kind,
                func.coalesce(Participant.label, Agent.name, "Octave").label("label"),
                Event.payload,
                Event.created_at,
            )
            .outerjoin(Participant, Participant.id == Event.author_participant_id)
            .join(Session, Session.id == Event.session_id)
            .outerjoin(
                Agent,
                Agent.id == func.coalesce(Session.agent_id, DEFAULT_AGENT_ID),
            )
            .where(
                Event.session_id == session_id,
                Event.kind.in_(
                    [str(EventKind.TOOL_CALL), str(EventKind.USER_MESSAGE)]
                ),
            )
            .order_by(Event.seq)
        )
        return [_to_transcript_row(row) for row in rows]

    async def list_message_page_before(
        self, session_id: str, *, before_seq: int | None, limit: int
    ) -> list[TranscriptMessageRow]:
        """Transcript window ``seq < before_seq`` (message kinds only;
        ``None`` = unbounded), seq DESC, ``LIMIT limit`` — the newest-side
        page for chat-open UX (issue #43). Rows come back DESC (newest
        first); the route sorts for display. Over-fetch by one for a
        has-more-older probe. LEFT JOIN participants for the label.
        Never commits."""
        query = (
            select(
                Event.seq,
                Event.kind,
                func.coalesce(
                    Participant.label,
                    Agent.name,
                    # no default-agent ROW on a fresh DB yet (ensure_default
                    # is lazy) — the NULL-agent persona is still Octave
                    "Octave",
                ).label("label"),
                Event.payload,
                Event.created_at,
            )
            .outerjoin(Participant, Participant.id == Event.author_participant_id)
            .join(Session, Session.id == Event.session_id)
            .outerjoin(
                Agent,
                Agent.id == func.coalesce(Session.agent_id, DEFAULT_AGENT_ID),
            )
            .where(
                Event.session_id == session_id,
                Event.kind.in_(_TRANSCRIPT_PAGE_KINDS),
            )
            .order_by(Event.seq.desc())
            .limit(limit)
        )
        if before_seq is not None:
            query = query.where(Event.seq < before_seq)
        rows = await self._session.execute(query)
        return [_to_transcript_row(row) for row in rows]
