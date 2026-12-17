"""Spawn-plan builder: Octave session row -> pi launch spec (swap P1-5).

Pure function — no DB, no I/O. The composition layer (P1-7) reads the
session's ``get_pi_runtime`` tuple and the rendered ``PihomePaths``, calls
this, and hands the result to a transport.

pi flags used (docs/cli.md, pinned 1.10.0):

- ``--session-id <id>`` — opens the current-directory session with that id
  or creates it: first spawn creates, every respawn resumes, with no
  Octave-side lookup dance. Octave pre-nominates its own session id
  (hex — inside pi's allowed charset) unless the row says otherwise
  (post-fork re-IDs).
- ``--session-dir <dir>`` — per-user session JSONL store (the D1-b
  source of truth), highest precedence over env/settings.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .pihome import PihomePaths

#: pi cli.md: ids accept letters, digits, '.', '_', '-'.
_PI_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class SpawnPlanError(ValueError):
    pass


@dataclass(frozen=True)
class SpawnPlan:
    argv: tuple[str, ...]
    env: dict[str, str]
    cwd: Path

    @property
    def pi_session_id(self) -> str:
        """The id this plan pins (echoed back for set_pi_session on re-ID)."""
        idx = self.argv.index("--session-id")
        return self.argv[idx + 1]


def build_spawn_plan(
    *,
    pi_bin: str,
    pihome: PihomePaths,
    session_id: str,
    pi_session_id: str | None = None,
    base_env: Mapping[str, str] | None = None,
    extra_args: Sequence[str] = (),
) -> SpawnPlan:
    """Build the argv/env/cwd for one supervised pi session.

    ``pi_session_id`` NULL means "pre-nominate the Octave id" (P1-5).
    Fails loud on ids outside pi's charset — silently-mangled ids would
    fork history behind everyone's back.
    """
    if not pi_bin:
        raise SpawnPlanError("pi_bin must not be empty")
    pid = pi_session_id or session_id
    if not _PI_ID_RE.match(pid or ""):
        raise SpawnPlanError(
            f"session id {pid!r} outside pi's charset [A-Za-z0-9._-], "
            "leading alnum, max 64 chars"
        )
    argv = (
        pi_bin,
        "--mode",
        "rpc",
        "--session-id",
        pid,
        "--session-dir",
        str(pihome.sessions),
        *extra_args,
    )
    env = {**(base_env if base_env is not None else os.environ), **pihome.env()}
    return SpawnPlan(argv=argv, env=env, cwd=pihome.root)
