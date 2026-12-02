"""Tool plane: MCP -> provider schema translation (issue #78).

Pure functions over the Octave vocabularies of octave.mcp and
octave.inference. Neither subsystem imports the other; no SDK crosses
this boundary (guarded by tests/tools/test_package.py).
"""

from octave.tools.errors import ToolError, ToolNameCollisionError, ToolTranslationError
from octave.tools.translate import exposed_tool_name, translate_tools
from octave.tools.types import ProviderToolset, ToolRoute

__all__ = [
    "ProviderToolset",
    "ToolError",
    "ToolNameCollisionError",
    "ToolRoute",
    "ToolTranslationError",
    "exposed_tool_name",
    "translate_tools",
]
