"""Durable transcript writes from the live pi stream.

pi owns the live render; Octave owns the durable page. Without this, a
reload wiped every conversation: the UI assembled turns from deltas and
``settled``, and nothing ever reached the ``events`` table (which the
transcript API reads). Persistence mirrors what the user actually saw:

- ``user_message``      at send time (a mid-run steer is still a message)
- ``tool_call``         at ``tool_execution_start``
- ``tool_result``       at ``tool_execution_end`` (previewed output — same
                        bytes the UI got; the pi JSONL keeps the full one)
- ``assistant_message`` at ``agent_settled`` (accumulated text + thinking)

Per-session FIFO workers: seq order is preserved within a session, the
event pump never blocks on the DB, and a write failure logs and moves on
— a hiccup must never stall a chat.

Locked-DB discipline (2026-12-26): the settle flush lost rows to the
WAL read→write upgrade race (``octave.db.locking``) — ``append`` now
retries SQLITE_BUSY itself, and the worker re-queues a bounded number of
times on top so a transient lock delays a row instead of dropping it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..db.event_store import EventStore
from ..db.types import EventKind

log = logging.getLogger(__name__)

#: Full worker-level retries after ``EventStore.append``'s own attempts
#: have already failed. A persistently wedged DB must not loop forever.
_MAX_LOCK_RETRIES = 5


def _is_locked_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "database is locked" in msg or "sqlite_busy" in msg


class TranscriptWriter:
    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory
        self._queues: dict[str, asyncio.Queue] = {}
        self._workers: dict[str, asyncio.Task] = {}
        # (session_id, kind) -> consecutive locked-write retries.
        self._lock_retries: dict[tuple[str, str], int] = {}

    def enqueue(
        self,
        session_id: str,
        kind: EventKind,
        payload: dict[str, Any],
        *,
        author_participant_id: str | None = None,
    ) -> None:
        """Queue one row for durable write. Safe to call from the sync
        event pump; never raises, never blocks."""
        queue = self._queues.get(session_id)
        if queue is None:
            queue = self._queues[session_id] = asyncio.Queue()
        queue.put_nowait((kind, payload, author_participant_id))
        if session_id not in self._workers:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:  # no loop (sync test seam): stay queued
                return
            self._workers[session_id] = loop.create_task(self._worker(session_id))

    async def _write_once(
        self, session_id: str, kind: EventKind, payload: dict[str, Any], author: str | None
    ) -> None:
        async with self._factory() as db:
            await EventStore(db).append(
                session_id,
                kind,
                payload=payload,
                author_participant_id=author,
            )
            await db.commit()
        self._lock_retries.pop((session_id, str(kind)), None)

    async def _worker(self, session_id: str) -> None:
        queue = self._queues[session_id]
        while True:
            kind, payload, author = await queue.get()
            try:
                await self._write_once(session_id, kind, payload, author)
            except Exception as exc:  # noqa: BLE001 — a dead row beats a dead chat
                if _is_locked_error(exc):
                    key = (session_id, str(kind))
                    count = self._lock_retries.get(key, 0) + 1
                    if count <= _MAX_LOCK_RETRIES:
                        self._lock_retries[key] = count
                        log.warning(
                            "transcript write hit SQLITE_BUSY (%s/%s); "
                            "re-queuing (attempt %d/%d)",
                            session_id, kind, count, _MAX_LOCK_RETRIES,
                        )
                        # Put it back; the worker backs off before the next
                        # pass so the lock holder has time to commit.
                        queue.put_nowait((kind, payload, author))
                        await asyncio.sleep(0.2 * count)
                        continue
                log.exception("transcript write failed (%s/%s)", session_id, kind)
            finally:
                queue.task_done()

    async def flush(self, session_id: str | None = None) -> None:
        """Await queue drain (tests and graceful shutdown)."""
        targets = [session_id] if session_id is not None else list(self._queues)
        for sid in targets:
            if sid in self._queues:
                await self._queues[sid].join()

    async def close(self) -> None:
        for task in self._workers.values():
            task.cancel()
        self._workers.clear()
