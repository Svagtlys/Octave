"""Session handoff orchestration (ADR 0006 M1).

Move a session's pi transcript from its home to another runner's and
rebind ``runtime_host``. One file, three rules from the ADR:

- **Newer always wins, merge never happens.** The copy relation
  (``session_files.classify_copy``) decides: behind → overwrite the
  target; ahead or identical → rebind without writing; both appended
  → **fork** a fresh "(continued)" page on the target.
- **Laptop in a bag:** if the old home is offline, the rolling mirror
  (``MirrorStore``, pushed by the runtime after each settled turn)
  carries the bytes; the fork/replace logic is identical.
- **Lazy respawn:** we only stop the old pi and move the file; the
  next prompt spawns on the new home through the normal path.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from octave.db.models.sessions import Session
from octave.db.runner_store import RunnerStore
from octave.db.session_store import SessionStore

from . import session_files as sf
from .runner_files import RunnerFileError, RunnerFiles

log = logging.getLogger(__name__)

LOCAL = "local"


class HandoffError(RuntimeError):
    """``status`` maps to the HTTP status the route should raise."""

    def __init__(self, reason: str, message: str, status: int = 409) -> None:
        self.reason = reason
        self.status = status
        super().__init__(message)


@dataclass
class HandoffResult:
    session_id: str
    moved_to: str
    forked_session_id: str | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "moved_to": self.moved_to,
            "forked_session_id": self.forked_session_id,
            "note": self.note,
        }


class MirrorStore:
    """Rolling server-side copies: ``<root>/<octave_session_id>.jsonl``.
    The insurance behind "keep chatting when the laptop sleeps"."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, session_id: str) -> Path:
        if not sf._SAFE_ID.fullmatch(session_id or ""):
            raise ValueError(f"invalid session id: {session_id!r}")
        return self.root / f"{session_id}.jsonl"

    def save(self, session_id: str, data: bytes) -> None:
        sf.atomic_write(self._path(session_id), data)

    def load(self, session_id: str) -> bytes | None:
        path = self._path(session_id)
        return path.read_bytes() if path.is_file() else None


class HandoffService:
    """Constructed once by PiRuntime. ``local_sessions_dir(owner)``
    resolves the server-side sessions dir for local hosts."""

    def __init__(
        self,
        *,
        session_factory: Any,  # async_sessionmaker[AsyncSession]
        files: RunnerFiles,
        local_sessions_dir: Callable[[str], Path],
        mirror: MirrorStore | None = None,
    ) -> None:
        self._sf = session_factory
        self._files = files
        self._local_dir = local_sessions_dir
        self.mirror = mirror

    async def run(self, session_id: str, *, to_host: str) -> HandoffResult:
        to_host = to_host or LOCAL
        async with self._sf() as db:
            row = await db.get(Session, session_id)
            if row is None:
                raise HandoffError("not_found", "session not found", 404)
            from_host = row.runtime_host or LOCAL
            pid = row.pi_session_id or session_id
            owner = row.created_by_user_id
            title, notebook_id = row.title, row.notebook_id
            from_runner = None
            target_runner = None
            runner_store = RunnerStore(db)
            if from_host != LOCAL:
                from_runner = await runner_store.get_by_name(from_host)
            if to_host != LOCAL:
                target_runner = await runner_store.get_by_name(to_host)
                if target_runner is None or not target_runner.enabled:
                    raise HandoffError(
                        "unknown_runner",
                        f"no enabled runner named {to_host!r}",
                        400,
                    )
        if to_host == from_host:
            return HandoffResult(session_id, to_host, note="already there")

        data = await self._acquire_bytes(from_host, from_runner, pid, owner, session_id)
        if data is None:
            raise HandoffError(
                "no_source",
                "no transcript on the old home and no mirror copy — "
                "nothing to move; the chat history stays where it is",
            )

        forked = await self._apply_on_target(
            target_runner, to_host, pid, data, owner
        )
        if forked is not None:
            child_id = await self._create_fork_row(
                owner, session_id, title, notebook_id, to_host, forked
            )
            log.info(
                "handoff %s diverged: forked %s onto %s",
                session_id[:8],
                child_id[:8],
                to_host,
            )
            return HandoffResult(
                session_id,
                to_host,
                forked_session_id=child_id,
                note=(
                    "both sides had new messages — continued as a new "
                    "page; the original stays untouched"
                ),
            )

        async with self._sf() as db:
            row = await db.get(Session, session_id)
            if row is None:
                raise HandoffError("not_found", "session deleted mid-handoff", 404)
            row.runtime_host = to_host
            await db.commit()
        log.info("handoff %s: %s -> %s", session_id[:8], from_host, to_host)
        return HandoffResult(session_id, to_host, note="moved")

    # -- steps -----------------------------------------------------------------

    async def _acquire_bytes(
        self,
        from_host: str,
        from_runner: Any,
        pid: str,
        owner: str,
        session_id: str,
    ) -> bytes | None:
        """Live export first; a dead/absent old home falls back to the
        mirror, then to the server-local file."""
        if from_runner is not None:
            try:
                data = await self._files.export(
                    from_runner, pid, home=owner if from_runner.kind == "device" else ""
                )
                if data:
                    return data
            except RunnerFileError as exc:
                log.warning(
                    "handoff: live export from %s failed (%s); trying mirror",
                    from_host,
                    exc.reason,
                )
        if self.mirror is not None:
            data = self.mirror.load(session_id)
            if data:
                return data
        if from_host == LOCAL:
            path = sf.find_session_file(self._local_dir(owner), pid)
            if path is not None:
                return path.read_bytes()
        return None

    async def _apply_on_target(
        self, target_runner: Any, to_host: str, pid: str, data: bytes, owner: str
    ) -> bytes | None:
        """Write the transcript onto the target. Returns rewritten fork
        bytes when the target diverged (and the caller must create the
        child row), else ``None`` for a clean move."""
        if target_runner is None:  # local target
            path = sf.find_session_file(self._local_dir(owner), pid)
            relation = (
                "absent" if path is None else sf.classify_copy(path.read_bytes(), data)
            )
            if relation in ("absent", "incoming_newer"):
                if path is not None:
                    target = path
                else:
                    from octave.db.models.base import utcnow

                    stamp = utcnow().strftime("%Y-%m-%dT%H-%M-%S-%f")[:-3]
                    target = self._local_dir(owner) / f"{stamp}Z_{pid}.jsonl"
                sf.atomic_write(target, data)
            elif relation == "diverged":
                return sf.rewrite_session_id(data, uuid.uuid4().hex)
            # identical / local_newer: target already holds everything
            return None
        home = owner if target_runner.kind == "device" else ""
        resp = await self._files.import_(target_runner, pid, data, home=home)
        if resp.get("ok"):
            return None
        reason = str(resp.get("reason", ""))
        if reason == "local_newer":
            return None  # target ahead — rebinding IS the handoff
        if reason == "diverged":
            new_id = uuid.uuid4().hex
            fork_bytes = sf.rewrite_session_id(data, new_id)
            resp2 = await self._files.import_(
                target_runner, new_id, fork_bytes,
                home=owner if target_runner.kind == "device" else "",
            )
            if not resp2.get("ok"):
                raise HandoffError(
                    "fork_import_failed",
                    f"could not import the continued copy: {resp2.get('reason')}",
                    502,
                )
            return fork_bytes
        raise HandoffError(
            "import_failed", f"target refused the transcript: {reason or '?'}", 502
        )

    async def _create_fork_row(
        self,
        owner: str,
        parent_id: str,
        title: str | None,
        notebook_id: str | None,
        to_host: str,
        fork_bytes: bytes,
    ) -> str:
        # The fork's pi id is whatever header rewrite stamped into bytes.
        import json

        head = json.loads(sf._complete_lines(fork_bytes)[0])
        new_id = str(head.get("id"))
        async with self._sf() as db:
            store = SessionStore(db)
            participant = await store.get_participant_for_user(owner)
            if participant is None:
                raise HandoffError("owner_gone", "owner participant row missing", 500)
            child = await store.create_session(
                owner_user_id=owner,
                owner_participant_id=participant.id,
                title=f"{title or 'Untitled'} (continued)",
                runtime_host=None if to_host == LOCAL else to_host,
                notebook_id=notebook_id,
            )
            child.parent_session_id = parent_id
            child.pi_session_id = new_id
            await db.commit()
            return child.id
