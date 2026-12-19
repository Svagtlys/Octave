"""Render the durable MCP fleet config into a pi ``mcp.json`` (Phase 2, P2-1).

One projection, one direction: Octave DB rows are the source of truth;
pi reads ``<PI_CODING_AGENT_DIR>/mcp.json`` at spawn and owns the client.
The renderer is pure (rows in, JSON-ready dict out) — the runtime writes
it through ``PihomeRenderer.render_json`` right before every spawn, so an
edited row is live the moment a session's harness (re)starts.

Pi-side rules mirrored here (docs/mcp.md @ 1.10.0):
- server names: letters/digits/``_``/``-``; names differing only in
  ``-`` vs ``_`` are THE SAME server — we sanitize and de-dupe, first
  wins, the loser is skipped loudly (one bad row must not black out the
  whole fleet).
- disabled rows render as ``enabled: false`` (entry kept, not connected)
  so pi's ``/mcp`` list mirrors Octave's exactly.
"""

import logging
import re
from collections.abc import Sequence
from typing import Any

from octave.mcp.config import HttpConfig, StdioConfig
from octave.mcp.config_store import McpServerEntry

__all__ = ["MCP_JSON_NAME", "mcp_json_for", "safe_server_name"]

log = logging.getLogger(__name__)

MCP_JSON_NAME = "mcp.json"

_SCHEMA = "https://pi.dev/schemas/mcp.schema.json"
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")


def safe_server_name(name: str) -> str:
    """Pi-legal name: every unsafe character becomes ``_`` (mirrors pi's own
    tool-mapping rule). May end up empty — callers drop those."""
    return _UNSAFE.sub("_", name)


def _entry_payload(entry: McpServerEntry) -> dict[str, Any]:
    config = entry.config
    payload: dict[str, Any] = {"enabled": bool(entry.enabled)}
    if entry.exposure:
        payload["exposure"] = entry.exposure
    if isinstance(config, StdioConfig):
        payload["command"] = config.command
        payload["args"] = list(config.args)
        if config.env:
            payload["env"] = dict(config.env)
    elif isinstance(config, HttpConfig):
        payload["url"] = config.url
        if config.headers:
            payload["headers"] = dict(config.headers)
    else:  # pragma: no cover - config union is closed; loud if it grows
        raise TypeError(f"unhandled MCP config type {type(config).__name__}")
    return payload


def mcp_json_for(entries: Sequence[McpServerEntry]) -> dict[str, Any]:
    """Full ``mcp.json`` payload for one user's home. Deterministic
    (sorted by stored name). Unusable rows are skipped with a warning —
    a corrupt fleet must never block chat spawn."""
    servers: dict[str, Any] = {}
    taken: dict[str, str] = {}  # pi-identity (-/_-folded) -> chosen key
    for entry in sorted(entries, key=lambda e: (e.name, e.id)):
        key = safe_server_name(entry.name)
        if not key:
            log.warning(
                "mcp server %r (id=%s): name has no pi-legal characters; skipped",
                entry.name,
                entry.id,
            )
            continue
        identity = key.replace("-", "_")
        clash = taken.get(identity)
        if clash is not None:
            log.warning(
                "mcp server %r (id=%s): collides with %r under pi's -/_ "
                "identity rule; skipped",
                entry.name,
                entry.id,
                clash,
            )
            continue
        taken[identity] = key
        try:
            servers[key] = _entry_payload(entry)
        except (TypeError, AttributeError):
            log.exception(
                "mcp server %r (id=%s): unusable config shape; skipped",
                entry.name,
                entry.id,
            )
    return {"$schema": _SCHEMA, "mcpServers": servers}
