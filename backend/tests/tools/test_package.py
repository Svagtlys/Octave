"""octave.tools survivors (ADR 0004): shared tool errors only."""

import octave.tools as tools_pkg


def test_public_names_are_exported() -> None:
    for name in ("ToolError", "ToolNameCollisionError", "ToolTranslationError"):
        assert hasattr(tools_pkg, name), name


def test_translation_layer_stays_deleted() -> None:
    """MCP->provider translation belonged to the in-house loop."""
    for name in (
        "translate_tools",
        "exposed_tool_name",
        "ProviderToolset",
        "ToolRoute",
    ):
        assert not hasattr(tools_pkg, name), name
