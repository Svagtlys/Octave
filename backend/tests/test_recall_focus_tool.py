"""The model-facing focus-mode tool (recall server) — registration + shape.

The actual UI reaction lives in the frontend (which watches the tool_call
transcript row); this pins the contract that watch relies on."""

import asyncio

from octave.recall import server


def test_set_focus_mode_registered() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    spec = next(t for t in tools if t.name == "set_focus_mode")
    props = spec.inputSchema["properties"]
    assert "on" in props and "reason" in props


def test_set_focus_mode_answers_are_honest_about_override() -> None:
    content, _structured = asyncio.run(
        server.mcp.call_tool("set_focus_mode", {"on": False, "reason": "wrapping up"})
    )
    text = content[0].text  # [TextContent]
    assert "off requested" in text
    assert "user can override" in text
