"""Meta-tool definitions + SearchableToolIndex (issue #182)."""

import json

from octave.agent.meta_tools import (
    SEARCH_TOOLS_NAME,
    SearchableToolIndex,
    append_native_toolset,
    native_tool_definitions,
)
from octave.mcp import (
    ServerTaggedInventory,
    ServerToolInventory,
    TaggedTool,
    ToolInfo,
)
from octave.inference.types import ToolDefinition
from octave.tools.types import ProviderToolset, ToolRoute


def _tagged(
    server_id: str, server_name: str, tool_name: str,
    description: str | None = None, tags: tuple[str, ...] = (),
) -> TaggedTool:
    return TaggedTool(
        tool=ToolInfo(
            name=tool_name, description=description,
            input_schema={"type": "object"},
        ),
        tags=frozenset(tags),
        server_id=server_id,
        server_name=server_name,
    )


def test_native_definitions_present_with_plain_names() -> None:
    names = [d.name for d in native_tool_definitions()]
    assert names == ["search_tools", "call_tool"]


def test_append_native_toolset_preserves_mcp_tools_and_adds_routes() -> None:
    toolset = ProviderToolset(
        tools=[ToolDefinition(name="mcp__fs__write")],
        routes={"mcp__fs__write": ToolRoute(
            server_id="fs", tool_name="write")}
    )
    out = append_native_toolset(toolset)
    assert [t.name for t in out.tools] == ["mcp__fs__write", "search_tools",
                                           "call_tool"]
    assert out.routes["search_tools"].server_id == "octave"
    assert out.routes["call_tool"].tool_name == "call_tool"


def _index() -> SearchableToolIndex:
    return SearchableToolIndex([
        _tagged("fs", "fs", "file_read", "Read a file from disk", ("files",)),
        _tagged("fs", "fs", "file_write", "Write a file to disk", ("files",)),
        _tagged("pg", "pg", "query", "Run SQL against the database", ("db",)),
    ])


def test_search_and_over_tokens_case_insensitive() -> None:
    hits = json.loads(_index().search("FILE READ"))["tools"]
    assert [h["tool"] for h in hits] == ["file_read"]


def test_search_tag_intersection_or() -> None:
    hits = json.loads(_index().search("", tags=["db", "files"]))["tools"]
    # Index order is (server_name, tool_name): fs/file_read, fs/file_write, pg/query
    assert [h["tool"] for h in hits] == ["file_read", "file_write", "query"]


def test_search_deterministic_order_server_then_tool() -> None:
    index = SearchableToolIndex([
        _tagged("b", "beta", "a_tool"),
        _tagged("a", "alpha", "z_tool"),
        _tagged("a", "alpha", "a_tool"),
    ])
    hits = json.loads(index.search("tool"))["tools"]
    assert [(h["server_name"], h["tool"]) for h in hits] == [
        ("alpha", "a_tool"), ("alpha", "z_tool"), ("beta", "a_tool"),
    ]


def test_search_caps_results_reports_total() -> None:
    index = SearchableToolIndex(
        [_tagged("fs", "fs", f"tool_{i}", "thing") for i in range(12)]
    )
    payload = json.loads(index.search("thing"))
    assert payload["count"] == 10
    assert payload["total_matches"] == 12
    assert len(payload["tools"]) == 10


def test_search_empty_result_hints_at_injected_tools() -> None:
    payload = json.loads(_index().search("zzz-nothing"))
    assert payload["count"] == 0
    assert payload["tools"] == []
    assert "already visible" in payload["message"]


def test_search_result_carries_schema_and_tags() -> None:
    hit = json.loads(_index().search("file_read"))["tools"][0]
    assert hit["server_id"] == "fs"
    assert hit["input_schema"] == {"type": "object"}
    assert hit["tags"] == ["files"]


def test_search_none_description_does_not_crash() -> None:
    index = SearchableToolIndex([_tagged("fs", "fs", "mystery")])
    assert json.loads(index.search("mystery"))["count"] == 1
