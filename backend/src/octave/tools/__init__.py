"""Tool vocabulary survivors (ADR 0004): the shared error types only.

The MCP->provider translation layer is deleted; pi translates its own
tool schemas. See octave.mcp for the durable fleet configuration.
"""

from octave.tools.errors import ToolError, ToolNameCollisionError, ToolTranslationError

__all__ = ["ToolError", "ToolNameCollisionError", "ToolTranslationError"]
