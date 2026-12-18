"""Public API surface + quarantine of octave.mcp (post-swap, ADR 0004)."""

import ast
from pathlib import Path

import octave.mcp as mcp_pkg


def test_public_names_are_exported() -> None:
    """``__all__`` and the attributes stay in lockstep (drift guard)."""
    for name in mcp_pkg.__all__:
        assert hasattr(mcp_pkg, name), name


def test_client_runtime_stays_deleted() -> None:
    """The in-house MCP client/manager/registry is gone: a revert here
    means pi would have a rival client (ADR 0004)."""
    for name in (
        "McpClient",
        "McpServerManager",
        "ServerState",
        "ServerStatus",
        "ServerToolInventory",
        "ToolRegistry",
        "ToolTagStore",
        "ToolTagFilter",
        "get_mcp_manager",
        "get_tool_registry",
        "mcp_lifespan",
    ):
        assert not hasattr(mcp_pkg, name), name


def test_sdk_types_do_not_leak() -> None:
    # The quarantine rule, strengthened: the surviving config layer must
    # not touch the mcp SDK at all.
    for leaked in ("ClientSession", "StdioServerParameters", "Tool", "CallToolResult"):
        assert not hasattr(mcp_pkg, leaked), leaked
    sdk_imports: set[str] = set()
    for path in Path(mcp_pkg.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                sdk_imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                sdk_imports.add(node.module.split(".")[0])
    assert "mcp" not in sdk_imports
