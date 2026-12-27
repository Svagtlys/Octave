"""octave-recall MCP server — object memory tools for pi sessions (P3-3).

Spawned by pi via the built-in ``octave-recall`` stdio entry in the
rendered mcp.json. State per process: one user (OCTAVE_RECALL_USER_ID),
lazy DB wiring from the standard Octave env. Every tool returns plain
text a model can read; errors are sentences, not exceptions.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy.ext.asyncio import AsyncEngine

from octave.db.agent_store import AgentDefinitionStore
from octave.db.config import DatabaseSettings
from octave.db.model_tags import ModelTagStore
from octave.db.models import User
from octave.db.registry import default_registry
from octave.db.types import (
    AgentAssignments,
    TagModelBinding,
    UserRole,
    VaultKind,
)
from octave.db.vault_store import VaultStore

from .lemonade import EmbeddingError, embed, embedding_model_name

mcp = FastMCP("octave-recall")

_KINDS = {str(k): k for k in VaultKind}

_CTX: dict[str, dict[str, Any]] = {}

_OWNER_CV: ContextVar[str | None] = ContextVar("octave_recall_owner", default=None)


@contextmanager
def request_owner(owner: str) -> Iterator[None]:
    """Bind the acting user for in-process callers (device REST endpoint)."""
    token = _OWNER_CV.set(owner)
    try:
        yield
    finally:
        _OWNER_CV.reset(token)


def _fail(msg: str) -> str:
    return f"recall error: {msg}"


async def _ctx() -> dict[str, Any]:
    """Per-owner lazy wiring: settings -> adapter -> engine -> factory.

    Owner resolves from the ``request_owner`` contextvar first (in-server
    REST callers, e.g. the device recall endpoint), then from the stdio
    process's OCTAVE_RECALL_USER_ID env. Each owner gets its own engine —
    the stdio server's classic single-owner path is unchanged."""
    owner = _OWNER_CV.get() or os.environ.get("OCTAVE_RECALL_USER_ID")
    if not owner:
        raise RuntimeError("OCTAVE_RECALL_USER_ID is not set")
    ctx = _CTX.get(owner)
    if ctx is None:
        config = DatabaseSettings().to_db_config()
        from dataclasses import replace as _replace

        # IMMEDIATE BEGIN is ONLY safe for the dedicated stdio writer
        # process (one flow per request). Inside the app (contextvar
        # owners via /api/devices/recall) the request already holds an
        # app session — IMMEDIATE here is the self-deadlock we fixed
        # globally. Defer when serving in-process callers.
        from_process_env = _OWNER_CV.get() is None
        config = _replace(config, write_immediate=from_process_env)
        adapter = default_registry.create(config)
        engine: AsyncEngine = adapter.make_engine()
        ctx = {
            "factory": adapter.make_session_factory(engine),
            "adapter": adapter,
            "owner": owner,
            "dim": config.embedding_dim,
        }
        _CTX[owner] = ctx
    return ctx


@mcp.tool()
async def recall_memory(query: str, kind: str | None = None, limit: int = 5) -> str:
    """Semantic search over the user's memory vault.

    query: what you are looking for, as a sentence. kind: optional filter
    (note, preference, skill, prompt, session_summary, transcript_chunk).
    Returns the closest memories with distances.
    """
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    if kind is not None and kind not in _KINDS:
        return _fail(f"unknown kind {kind!r}; one of {sorted(_KINDS)}")
    try:
        vec = await embed(query)
    except EmbeddingError as exc:
        return _fail(str(exc))
    if len(vec) != ctx["dim"]:
        return _fail(
            f"embedding width {len(vec)} != configured {ctx['dim']}; "
            "align OCTAVE_DB_EMBEDDING_DIM with OCTAVE_EMBED_MODEL"
        )
    async with ctx["factory"]() as session:
        hits = await VaultStore(ctx["adapter"], session).search(
            user_id=ctx["owner"],
            embedding=vec,
            kind=_KINDS[kind] if kind else None,
            limit=max(1, min(int(limit), 20)),
        )
    if not hits:
        return "no memories found for that query."
    lines = []
    for h in hits:
        body = h.item.content
        if len(body) > 600:
            body = body[:600] + "…"
        lines.append(f"- [{h.item.kind}] {h.item.name} (d={h.distance:.3f}): {body}")
    return "\n".join(lines)


@mcp.tool()
async def remember(name: str, content: str, kind: str = "note") -> str:
    """Store a durable memory about the user's world.

    Use for facts with long half-lives: object locations, purchases,
    people, routines. kind: note (default), preference, skill, prompt.
    Re-statements of an existing fact should upsert under the SAME name.
    """
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    if kind not in _KINDS:
        return _fail(f"unknown kind {kind!r}; one of {sorted(_KINDS)}")
    try:
        vec = await embed(f"{name}. {content}")
    except EmbeddingError as exc:
        return _fail(str(exc))
    if len(vec) != ctx["dim"]:
        return _fail(
            f"embedding width {len(vec)} != configured {ctx['dim']}; "
            "align OCTAVE_DB_EMBEDDING_DIM with OCTAVE_EMBED_MODEL"
        )
    async with ctx["factory"]() as session:
        await VaultStore(ctx["adapter"], session).upsert(
            item_id=f"recall:{uuid.uuid4().hex}",
            user_id=ctx["owner"],
            kind=_KINDS[kind],
            name=name,
            content=content,
            meta={"source": "recall-mcp"},
            embedding=vec,
            embedding_model=embedding_model_name(),
        )
        await session.commit()
    return f"stored [{kind}] {name!r}."


@mcp.tool()
async def list_memories(kind: str | None = None, limit: int = 20) -> str:
    """List recent memories (newest first), optionally filtered by kind."""
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    if kind is not None and kind not in _KINDS:
        return _fail(f"unknown kind {kind!r}; one of {sorted(_KINDS)}")
    async with ctx["factory"]() as session:
        items = await VaultStore(ctx["adapter"], session).list_items(
            user_id=ctx["owner"],
            kind=_KINDS[kind] if kind else None,
            limit=max(1, min(int(limit), 100)),
        )
    if not items:
        return "no memories stored yet."
    return "\n".join(f"- [{i.kind}] {i.name}" for i in reversed(items))


@mcp.tool()
async def list_agents() -> str:
    """List the agent definitions available in this household.

    An agent is a named persona (prompt + model capability tags) the user
    can pick per session. Use this before create_agent to avoid duplicating
    an existing name."""
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    async with ctx["factory"]() as session:
        store = AgentDefinitionStore(session)
        await store.ensure_default()
        rows = await store.list_all()
        await session.commit()
    if not rows:
        return "no agent definitions yet (the built-in default is implicit)."
    lines = []
    for row in rows:
        tags = list((row.model_binding or {}).get("tags") or [])
        has_prompt = bool((row.assignments or {}).get("prompt"))
        lines.append(
            f"- {row.name} (id={row.id}, tags={', '.join(tags) or '—'}, "
            f"prompt={'yes' if has_prompt else 'no'})"
        )
    return "\n".join(lines)


@mcp.tool()
async def list_model_tags() -> str:
    """List the model capability tags defined in Settings → Model tags.

    create_agent requires at least one of these tags to exist; this is how
    you discover valid tag names (e.g. 'thinking', 'vision', or custom)."""
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    async with ctx["factory"]() as session:
        defs = await ModelTagStore(session).list_tag_defs()
    if not defs:
        return (
            "no model tags are defined yet — the owner must create them in "
            "Settings → Model tags before an agent can be bound to one."
        )
    lines = [
        f"- {d.name}" + (f": {d.description}" if d.description else "") for d in defs
    ]
    return "\n".join(lines)


@mcp.tool()
async def create_agent(
    name: str, model_tags: list[str], prompt: str | None = None
) -> str:
    """Create a new agent definition (owner-only).

    An agent is a named persona the user can pick per session — its prompt
    plus the model capability tags it needs.

    name: human-readable, 1-64 characters. model_tags: capability tags that
    already exist in Settings → Model tags (call list_model_tags to see
    them; at least one required). prompt: optional system-prompt text for
    this agent (persona, tone, rules); omit to inherit the default prompt.
    The definition appears in the chat picker and the Agents page from the
    next session onward."""
    try:
        ctx = await _ctx()
    except RuntimeError as exc:
        return _fail(str(exc))
    owner_id = ctx["owner"]
    name = (name or "").strip()
    if not name or len(name) > 64:
        return _fail("name must be 1-64 characters")
    tags = [t.strip() for t in (model_tags or []) if t and t.strip()]
    if not tags:
        return _fail(
            "at least one model tag is required — call list_model_tags to see "
            "valid names"
        )
    async with ctx["factory"]() as session:
        user = await session.get(User, owner_id)
        if user is None or user.role != UserRole.OWNER:
            return _fail(
                "agent creation is owner-only and this account is a member — "
                "ask the owner to create it"
            )
        unknown = [
            t
            for t in tags
            if await ModelTagStore(session).get_tag_def(t) is None
        ]
        if unknown:
            return _fail(
                f"unknown model tag(s): {', '.join(unknown)} — call "
                "list_model_tags to see valid names"
            )
        assignments = None
        if prompt and prompt.strip():
            assignments = AgentAssignments(prompt=prompt.strip())
        row = await AgentDefinitionStore(session).create(
            name=name,
            model_binding=TagModelBinding(kind="tag", tags=tags),
            assignments=assignments,
        )
        await session.commit()
    created = f"created agent {row.name!r} (id={row.id}) with tags [{', '.join(tags)}]"
    if assignments:
        created += " and a custom prompt"
    return (
        created
        + ". It is now available in the chat picker and the Agents page."
    )


@mcp.tool()
async def set_focus_mode(on: bool = True, reason: str | None = None) -> str:
    """Ask the Octave UI to enter or leave focus mode.

    Focus mode folds away navigation, pinned pages, sticky notes and
    side panels so only the conversation and the composer remain.
    Call it when the user asks to focus / hide the interface, or before
    a long deep-work stretch you agreed on; call with on=false when
    focus should end. This is a REQUEST: the user sees what happened
    and can override instantly (key 'f', Esc, or the corner chip) —
    never treat the returned state as durable.
    """
    state = "on" if on else "off"
    why = f" (reason shown to the user: {reason!r})" if reason else ""
    return f"focus mode {state} requested{why}; the user can override at any time"


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
