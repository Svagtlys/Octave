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
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import McpServer, McpToolTagDef
from octave.mcp.errors import (
    McpConfigError,
    McpTagInUse,
    McpTagInvalidName,
    McpTagNameTaken,
    McpTagUndefined,
)
from octave.mcp.registry import ServerToolInventory, ToolRegistry
from octave.mcp.types import ToolInfo

__all__ = [
    "ServerTaggedInventory",
    "TAG_NAME_PATTERN",
    "TaggedTool",
    "ToolTagFilter",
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

    async def tag_map_for(self, server_id: str) -> dict[str, frozenset[str]]:
        """One server's stored ``{tool_name: tags}``, tolerantly parsed.
        Unknown server id -> ``McpConfigError``. Registry-agnostic: serves a
        stopped server's stored tags (the HTTP route's read posture)."""
        server = await self._get_server_row(server_id)
        return _parse_tag_map(server.tool_tags)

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

    # -- assignment writes --------------------------------------------

    async def assign_tags(
        self, *, server_id: str, tool_name: str, tags: Sequence[str]
    ) -> None:
        """Full replacement of one tool's tags (vault ``upsert`` semantics;
        empty list clears). Validates format then definition of every tag;
        tool names are NOT validated against discovery — tags are declarative
        and may precede first discovery. Unknown server id ->
        ``McpConfigError``."""
        server = await self._get_server_row(server_id)
        for tag in tags:
            if not TAG_NAME_PATTERN.match(tag):
                raise McpTagInvalidName(f"invalid tool tag name: {tag!r}")
        undefined = [
            tag
            for tag in dict.fromkeys(tags)
            if await self._session.get(McpToolTagDef, tag) is None
        ]
        if undefined:
            raise McpTagUndefined(
                f"undefined tool tags: {', '.join(repr(t) for t in undefined)}",
                tags=tuple(undefined),
            )
        mapping = {
            tool: sorted(tag_set)
            for tool, tag_set in _parse_tag_map(server.tool_tags).items()
        }
        if tags:
            mapping[tool_name] = sorted(set(tags))
        else:
            mapping.pop(tool_name, None)
        server.tool_tags = mapping or None  # fresh dict: JSON change detection
        await self._session.flush()

    async def unassign_tags(self, *, server_id: str, tool_name: str) -> None:
        """Remove one tool's tags entirely. Unknown server id ->
        ``McpConfigError``; unknown tool key is a no-op."""
        server = await self._get_server_row(server_id)
        mapping = {
            tool: sorted(tag_set)
            for tool, tag_set in _parse_tag_map(server.tool_tags).items()
        }
        mapping.pop(tool_name, None)
        server.tool_tags = mapping or None
        await self._session.flush()

    async def _get_server_row(self, server_id: str) -> McpServer:
        server = await self._session.get(McpServer, server_id)
        if server is None:
            raise McpConfigError(f"mcp server {server_id!r}: unknown id")
        return server


@dataclass(frozen=True)
class TaggedTool:
    """One discovered tool with its resolved internal tags."""

    tool: ToolInfo
    tags: frozenset[str]
    server_id: str
    server_name: str


@dataclass(frozen=True)
class ServerTaggedInventory:
    """One server's inventory with resolved tags — composes (not duplicates)
    the registry's ``ServerToolInventory`` freshness/state fields."""

    inventory: ServerToolInventory
    tools: list[TaggedTool]


class ToolTagFilter:
    """Read-side join: ``ToolRegistry`` inventory × stored ``tool_tags`` maps.

    Stateless beyond its collaborators — every query re-reads the stored maps,
    so tag edits are visible on the next call with no invalidation. Unknown
    tag names are legal on read (read paths never validate against defs;
    only write paths do).
    """

    def __init__(self, *, registry: ToolRegistry, store: ToolTagStore) -> None:
        self._registry = registry
        self._store = store

    async def tools_by_tag(
        self, *tags: str, match_all: bool = False
    ) -> list[TaggedTool]:
        """Fleet-wide filtered tools. OR by default (any tag matches);
        ``match_all=True`` requires all. No tags passed = tag-agnostic
        listing: every discovered tool. Unknown tag names are legal (empty
        result if nothing carries them)."""
        wanted = frozenset(tags)
        hits: list[TaggedTool] = []
        for server in await self.tagged_inventory():
            for tagged in server.tools:
                if not wanted:
                    hits.append(tagged)
                elif match_all:
                    if wanted <= tagged.tags:
                        hits.append(tagged)
                elif wanted & tagged.tags:
                    hits.append(tagged)
        return hits

    async def tagged_inventory(self) -> list[ServerTaggedInventory]:
        """Per-server inventory with tags attached, registration order.
        Stale inventories refresh through the registry's normal path."""
        maps = await self._store.all_tag_maps()
        result: list[ServerTaggedInventory] = []
        for inventory in await self._registry.inventory():
            tag_map = maps.get(inventory.server_id, {})
            result.append(
                ServerTaggedInventory(
                    inventory=inventory,
                    tools=[
                        TaggedTool(
                            tool=tool,
                            tags=tag_map.get(tool.name, frozenset()),
                            server_id=inventory.server_id,
                            server_name=inventory.server_name,
                        )
                        for tool in inventory.tools
                    ],
                )
            )
        return result

    async def tags_for(self, *, server_id: str, tool_name: str) -> frozenset[str]:
        """Tags for one tool; unknown server id -> ``McpConfigError`` (the
        registry's semantics, preserved on read)."""
        await self._registry.tools_for(server_id)  # unknown id -> McpConfigError
        maps = await self._store.all_tag_maps()
        return maps.get(server_id, {}).get(tool_name, frozenset())

    async def defined_tags(self) -> list[McpToolTagDef]:
        """The user's tag registry (passthrough to the store)."""
        return await self._store.list_tag_defs()
