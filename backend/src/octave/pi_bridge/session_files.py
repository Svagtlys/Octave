"""Session-file portability primitives (ADR 0006, M0).

A pi session is one append-only JSONL file in the runner's sessions
dir, named ``<timestamp>_<pi_session_id>.jsonl``: line 0 is a
``{"type":"session","id":<uuid>}`` header, later entries chain via
``id``/``parentId``. "Copy A is behind copy B" therefore *is* "A's
complete lines are a prefix of B's" — that prefix relation is the
whole safety story for handoff/import; merge is never attempted.

Everything here is pure over ``bytes``/``Path`` so the descendant
semantics are unit-testable without pi, devices, or a network.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Literal

__all__ = [
    "SessionCopyRelation",
    "atomic_write",
    "classify_copy",
    "find_session_file",
    "head_sha256",
    "rewrite_session_id",
    "validate_session_bytes",
]

SessionCopyRelation = Literal["identical", "incoming_newer", "local_newer", "diverged"]
"""Relation of a *local* copy to an *incoming* copy. Only
``incoming_newer`` (and ``identical``) may be applied by an import."""

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
"""Same charset pi accepts for session ids; also the path-traversal
guard for anything we derive a filename from."""


def find_session_file(sessions_dir: Path, pi_session_id: str) -> Path | None:
    """The session file for ``pi_session_id``, newest-timestamp wins.

    A malformed id (anything outside ``[A-Za-z0-9._-]``) resolves to
    None — callers must not be able to glob or path-escape with it.
    """
    if not _SAFE_ID.fullmatch(pi_session_id or ""):
        return None
    if not sessions_dir.is_dir():
        return None
    matches = sorted(sessions_dir.glob(f"*_{pi_session_id}.jsonl"))
    return matches[-1] if matches else None


def _complete_lines(data: bytes) -> list[bytes]:
    """Whole lines only. A trailing partial line (data not ending in
    ``\n`` — crash mid-append) is dropped: a torn tail can neither
    prove divergence nor claim to be an extension. Blank lines are
    noise in JSONL and never participate. pi itself tolerates such
    tails."""
    if not data:
        return []
    parts = data.split(b"\n")
    if not data.endswith(b"\n"):
        parts.pop()  # final segment is incomplete
    return [p for p in parts if p]


def classify_copy(local: bytes, incoming: bytes) -> SessionCopyRelation:
    """Line-prefix relation of local vs incoming (see
    :data:`SessionCopyRelation`). Byte-equality and complete-line
    equality both count as ``identical`` (tolerates one trailing
    newline)."""
    if local == incoming:
        return "identical"
    ll, il = _complete_lines(local), _complete_lines(incoming)
    if ll == il:
        return "identical"
    n = min(len(ll), len(il))
    if ll[:n] == il[:n]:
        return "incoming_newer" if len(il) > len(ll) else "local_newer"
    return "diverged"


def validate_session_bytes(data: bytes, pi_session_id: str) -> bool:
    """True iff the bytes start with a session header whose ``id`` is
    ``pi_session_id``. Imports must never write an unvalidated file —
    a mis-routed bundle would clobber the wrong conversation."""
    lines = _complete_lines(data)
    if not lines:
        return False
    try:
        head = json.loads(lines[0])
    except json.JSONDecodeError:
        return False
    return (
        isinstance(head, dict)
        and head.get("type") == "session"
        and head.get("id") == pi_session_id
    )


def head_sha256(data: bytes) -> str:
    """sha256 hex of the last complete line (the manifest 'head').
    ``""`` for empty input."""
    lines = _complete_lines(data)
    return hashlib.sha256(lines[-1]).hexdigest() if lines else ""


def atomic_write(path: Path, data: bytes) -> None:
    """Write via temp+rename in the same dir: a crash mid-import can
    only leave the old file or the new one, never a torn one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp-{secrets.token_hex(4)}"
    tmp.write_bytes(data)
    tmp.replace(path)


def rewrite_session_id(data: bytes, new_id: str) -> bytes:
    """Swap the ``id`` in the session header line (fork: the continued
    copy gets a fresh uuid so it can live beside its parent). Entry
    ids/parentIds inside the file are file-local and stay untouched.
    Raises ValueError on unvalidatable input."""
    if not _SAFE_ID.fullmatch(new_id):
        raise ValueError(f"invalid session id: {new_id!r}")
    lines = _complete_lines(data)
    if not lines:
        raise ValueError("empty session data")
    head = json.loads(lines[0])
    if not isinstance(head, dict) or head.get("type") != "session":
        raise ValueError("not a session header")
    head["id"] = new_id
    lines[0] = json.dumps(head, separators=(",", ":")).encode()
    return b"\n".join(lines) + b"\n"
