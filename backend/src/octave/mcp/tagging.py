"""MCP tool tagging (issue #22): user-defined tag registry + filtering.

Two services, one module, one seam:

``ToolTagStore`` — plane-owned store (the ``McpConfigStore`` pattern): one
``AsyncSession`` per instance, **never commits**. Owns the
``mcp_tool_tag_defs`` registry and the ``mcp_servers.tool_tags`` JSON map,
validating every assignment against the user's definitions.

``ToolTagFilter`` — read-side join over ``ToolRegistry`` inventory (which
already self-heals staleness) and the stored tag maps. No cache of its own:
tag edits are visible on the next query, zero coherence machinery.

Design posture (spec #22 Decision D6): ``ToolRegistry``, ``ToolInfo``,
``McpConfigStore`` and ``FleetSynchronizer`` are untouched — tag edits never
look like config changes to sync diffing, so they never restart a server.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import McpServer, McpToolTagDef
from octave.mcp.errors import McpTagInUse, McpTagInvalidName, McpTagNameTaken

__all__ = [
    "TAG_NAME_PATTERN",
    "ToolTagStore",
]

logger = logging.getLogger(__name__)

TAG_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
"""Valid tag name: lowercase snake_case, starts with a letter, max 64 chars.
The regex is the *definition* of a valid tag — enforced on def creation and
structurally on assignment."""


def _parse_tag_map(raw: Any) -> dict[str, frozenset[str]]:
    """Tolerant parse of a ``tool_tags`` JSON column.

    Malformed shapes (non-dict column, non-list or non-string values) degrade
    to untagged with a logged warning — the established corrupt-JSON tolerance
    from ``context/injection.py`` and the sync boot posture. Read paths never
    raise on config data.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "MCP tool_tags: malformed map (%s) — treated as untagged",
            type(raw).__name__,
        )
        return {}
    parsed: dict[str, frozenset[str]] = {}
    for key, value in raw.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, list)
            or not all(isinstance(tag, str) for tag in value)
        ):
            logger.warning(
                "MCP tool_tags: malformed entry %r — treated as untagged", key
            )
            continue
        parsed[key] = frozenset(value)
    return parsed


def _strip_tag(raw: Any, tag: str) -> dict[str, list[str]] | None:
    """Remove ``tag`` from every tool entry; empty entries are dropped and an
    emptied map becomes NULL. Returns a fresh dict (JSON mutation detection
    needs reassignment, not in-place edits)."""
    stripped = {
        tool: sorted(t for t in tags if t != tag)
        for tool, tags in _parse_tag_map(raw).items()
    }
    stripped = {tool: tags for tool, tags in stripped.items() if tags}
    return stripped or None


class ToolTagStore:
    """Tag-def registry + per-tool assignments. One session per instance;
    never commits — callers own transaction boundaries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- definitions -------------------------------------------------

    async def create_tag_def(
        self, *, name: str, description: str | None = None
    ) -> McpToolTagDef:
        """Register one tag. Raises ``McpTagInvalidName`` / ``McpTagNameTaken``."""
        if not TAG_NAME_PATTERN.match(name):
            raise McpTagInvalidName(f"invalid tool tag name: {name!r}")
        row = McpToolTagDef(name=name, description=description)
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as exc:  # race between check and insert
            raise McpTagNameTaken(name) from exc
        return row

    async def get_tag_def(self, name: str) -> McpToolTagDef | None:
        return await self._session.get(McpToolTagDef, name)

    async def list_tag_defs(self) -> list[McpToolTagDef]:
        stmt = select(McpToolTagDef).order_by(McpToolTagDef.name)
        return list((await self._session.execute(stmt)).scalars().all())

    async def update_tag_def(
        self, name: str, *, description: str | None
    ) -> McpToolTagDef | None:
        """Description-only — no rename in v1 (rename would rewrite every
        assignment map; delete + create is the supported path). Returns
        ``None`` if the name is absent."""
        row = await self._session.get(McpToolTagDef, name)
        if row is None:
            return None
        row.description = description
        await self._session.flush()
        return row

    # -- assignment reads (shared by the filter) ---------------------

    async def all_tag_maps(self) -> dict[str, dict[str, frozenset[str]]]:
        """server_id → {tool_name: tags} for every server, tolerantly parsed.

        Registry-agnostic: rows exist independently of live fleet membership
        (a stopped server's tags survive and resolve on next connect).
        """
        rows = (await self._session.execute(select(McpServer))).scalars().all()
        return {row.id: _parse_tag_map(row.tool_tags) for row in rows}

    async def delete_tag_def(self, name: str, *, force: bool = False) -> bool:
        """Delete one definition. Referenced + ``force=False`` raises
        ``McpTagInUse``; ``force=True`` strips the tag from every assignment
        map in the same transaction. Returns existence (idempotent for
        absent names)."""
        row = await self._session.get(McpToolTagDef, name)
        if row is None:
            return False
        server_rows = (await self._session.execute(select(McpServer))).scalars().all()
        referencing = [
            s
            for s in server_rows
            if any(name in tags for tags in _parse_tag_map(s.tool_tags).values())
        ]
        if referencing and not force:
            offenders = ", ".join(sorted(s.id for s in referencing))
            raise McpTagInUse(
                f"tool tag {name!r} is assigned on servers: {offenders}",
                server_ids=tuple(sorted(s.id for s in referencing)),
            )
        for s in referencing:
            s.tool_tags = _strip_tag(s.tool_tags, name)
        await self._session.delete(row)
        await self._session.flush()
        return True
