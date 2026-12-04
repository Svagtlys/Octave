"""Octave-native meta-tools over the MCP fleet (issue #182, ADR 0003).

``search_tools`` + ``call_tool`` make the searchable tier reachable. They
ride the same route mechanism as MCP tools: ``ToolRoute`` with sentinel
``server_id == OCTAVE_NATIVE_SERVER_ID``, dispatched by
``NativeToolExecutor``. The availability policy governs the MCP fleet only —
these two are always injected (ADR 0003 native-tool exemption).
"""

import json
from collections.abc import Sequence
from typing import Any

from octave.agent.executor import ToolExecutor
from octave.agent.types import ToolOutcome
from octave.inference.types import ToolDefinition
from octave.mcp import TaggedTool
from octave.tools.types import ProviderToolset, ToolRoute

__all__ = [
    "CALL_TOOL_NAME",
    "OCTAVE_NATIVE_SERVER_ID",
    "SEARCH_TOOLS_NAME",
    "NativeToolExecutor",
    "SearchableToolIndex",
    "append_native_toolset",
    "native_tool_definitions",
]

OCTAVE_NATIVE_SERVER_ID = "octave"
"""Sentinel route server_id for native tools. Real server ids are UUID
strings (McpConfigStore) — this can never collide."""

SEARCH_TOOLS_NAME = "search_tools"
CALL_TOOL_NAME = "call_tool"

SEARCH_RESULT_CAP = 10
"""Design D8: capped results with schemas inline; total_matches still
reported so the model can narrow the query."""

_EMPTY_MESSAGE = (
    "no matches — tools already visible in your toolset are not listed here"
)


def native_tool_definitions() -> list[ToolDefinition]:
    """The always-injected pair. Names are plain: translated MCP names always
    start ``mcp__`` (octave.tools.translate), so collision is impossible."""
    return [
        ToolDefinition(
            name=SEARCH_TOOLS_NAME,
            description=(
                "Search tools that are NOT in your current toolset: "
                "case-insensitive substring match over tool names and "
                "descriptions, optionally narrowed by tags. Returns matching "
                "tools with their full schemas — invoke them via call_tool. "
                "Tools already visible in your toolset are not listed here; "
                "call those directly by name."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Keywords; every word must match (AND), "
                            "case-insensitive substrings."
                        ),
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional tag filter; a tool matches if it "
                            "carries any of these tags."
                        ),
                    },
                },
                "required": ["query"],
            },
        ),
        ToolDefinition(
            name=CALL_TOOL_NAME,
            description=(
                "Execute a tool discovered via search_tools but not present "
                "in your toolset. Tools already visible in your toolset must "
                "be called directly by their own names, not through "
                "call_tool."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "server_id": {
                        "type": "string",
                        "description": "The server_id from search results.",
                    },
                    "tool": {
                        "type": "string",
                        "description": "The tool name from search results.",
                    },
                    "arguments": {
                        "type": "object",
                        "description": (
                            "Tool arguments object, per the tool's input "
                            "schema."
                        ),
                    },
                },
                "required": ["server_id", "tool"],
            },
        ),
    ]


def append_native_toolset(toolset: ProviderToolset) -> ProviderToolset:
    """Append native defs + sentinel routes after translate_tools() —
    octave.tools stays pure (translation never sees these)."""
    defs = native_tool_definitions()
    routes = {
        d.name: ToolRoute(
            server_id=OCTAVE_NATIVE_SERVER_ID, tool_name=d.name
        )
        for d in defs
    }
    return ProviderToolset(
        tools=[*toolset.tools, *defs], routes={**toolset.routes, **routes}
    )


class SearchableToolIndex:
    """One agent-turn's view of the searchable tier (design D8/D9).

    v1 deterministic matching; semantic vector search is the named successor
    at this seam (#13 + #41) — same surface, replaced body.
    """

    def __init__(self, tools: Sequence[TaggedTool]) -> None:
        self._tools = sorted(tools, key=lambda t: (t.server_name, t.tool.name))

    def search(
        self, query: str, tags: Sequence[str] | None = None
    ) -> str:
        """JSON payload: count / total_matches / tools[{server_id, tool,
        description, input_schema, tags}]. Empty result carries the hint
        that injected tools may already be visible."""
        tokens = query.casefold().split()
        wanted = frozenset(tags) if tags else None
        hits: list[TaggedTool] = []
        for tool in self._tools:
            haystack = (
                f"{tool.tool.name} {tool.tool.description or ''}"
            ).casefold()
            if tokens and not all(t in haystack for t in tokens):
                continue
            if wanted is not None and not wanted & tool.tags:
                continue
            hits.append(tool)
        payload: dict[str, Any] = {
            "count": min(len(hits), SEARCH_RESULT_CAP),
            "total_matches": len(hits),
            "tools": [
                {
                    "server_id": h.server_id,
                    "server_name": h.server_name,
                    "tool": h.tool.name,
                    "description": h.tool.description,
                    "input_schema": h.tool.input_schema,
                    "tags": sorted(h.tags),
                }
                for h in hits[:SEARCH_RESULT_CAP]
            ],
        }
        if not hits:
            payload["message"] = _EMPTY_MESSAGE
        return json.dumps(payload)


class NativeToolExecutor:
    """Composite ToolExecutor dispatch: sentinel server_id → native handlers,
    everything else → the wrapped MCP executor (Tier-1 error translation and
    #113 route addressing reused unchanged).

    Structural implementation of ``octave.agent.executor.ToolExecutor``:
    tool-level failures return ``ToolOutcome(is_error=True)``, never raise.
    """

    def __init__(self, delegate: ToolExecutor, index: SearchableToolIndex) -> None:
        self._delegate = delegate
        self._index = index

    async def call(
        self, server_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> ToolOutcome:
        if server_id != OCTAVE_NATIVE_SERVER_ID:
            return await self._delegate.call(server_id, tool_name, arguments)
        if tool_name == SEARCH_TOOLS_NAME:
            return self._search(arguments)
        if tool_name == CALL_TOOL_NAME:
            return await self._call_tool(arguments)
        return ToolOutcome(
            content=f"Unknown native tool: {tool_name}", is_error=True
        )

    def _search(self, arguments: dict[str, Any]) -> ToolOutcome:
        query = arguments.get("query")
        if not isinstance(query, str):
            return ToolOutcome(
                content="search_tools: 'query' must be a string",
                is_error=True,
            )
        tags = arguments.get("tags")
        if tags is not None and (
            not isinstance(tags, list)
            or not all(isinstance(t, str) for t in tags)
        ):
            return ToolOutcome(
                content="search_tools: 'tags' must be an array of strings",
                is_error=True,
            )
        return ToolOutcome(content=self._index.search(query, tags))

    async def _call_tool(
        self, arguments: dict[str, Any]
    ) -> ToolOutcome:
        server_id = arguments.get("server_id")
        tool = arguments.get("tool")
        inner = arguments.get("arguments", {})
        if not isinstance(server_id, str) or not isinstance(tool, str):
            return ToolOutcome(
                content="call_tool: 'server_id' and 'tool' must be strings",
                is_error=True,
            )
        if not isinstance(inner, dict):
            return ToolOutcome(
                content="call_tool: 'arguments' must be an object",
                is_error=True,
            )
        if server_id == OCTAVE_NATIVE_SERVER_ID:
            return ToolOutcome(
                content=(
                    "call_tool: Octave native tools are called directly, "
                    "not via call_tool"
                ),
                is_error=True,
            )
        return await self._delegate.call(server_id, tool, inner)
