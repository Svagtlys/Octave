"""octave-recall MCP server — object memory tools for pi sessions (P3-3).

Spawned by pi via the built-in ``octave-recall`` stdio entry in the
rendered mcp.json. State per process: one user (OCTAVE_RECALL_USER_ID),
lazy DB wiring from the standard Octave env. Every tool returns plain
text a model can read; errors are sentences, not exceptions.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy.ext.asyncio import AsyncEngine

from octave.db.config import DatabaseSettings
from octave.db.registry import default_registry
from octave.db.types import VaultKind
from octave.db.vault_store import VaultStore

from .lemonade import EmbeddingError, embed, embedding_model_name

mcp = FastMCP("octave-recall")

_KINDS = {str(k): k for k in VaultKind}

_CTX: dict[str, Any] = {}


def _fail(msg: str) -> str:
    return f"recall error: {msg}"


async def _ctx() -> dict[str, Any]:
    """Lazy one-shot wiring: settings -> adapter -> engine -> factory."""
    if not _CTX:
        owner = os.environ.get("OCTAVE_RECALL_USER_ID")
        if not owner:
            raise RuntimeError("OCTAVE_RECALL_USER_ID is not set")
        config = DatabaseSettings().to_db_config()
        from dataclasses import replace as _replace

        # Dedicated writer process: IMMEDIATE everywhere (single flow per
        # request, no self-deadlock possible; see DbConfig.write_immediate).
        config = _replace(config, write_immediate=True)
        adapter = default_registry.create(config)
        engine: AsyncEngine = adapter.make_engine()
        _CTX.update(
            factory=adapter.make_session_factory(engine),
            adapter=adapter,
            owner=owner,
            dim=config.embedding_dim,
        )
    return _CTX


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


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
