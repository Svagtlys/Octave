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
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..db.event_store import EventStore
from ..db.types import EventKind

log = logging.getLogger(__name__)


class TranscriptWriter:
    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory
        self._queues: dict[str, asyncio.Queue] = {}
        self._workers: dict[str, asyncio.Task] = {}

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

    async def _worker(self, session_id: str) -> None:
        queue = self._queues[session_id]
        while True:
            kind, payload, author = await queue.get()
            try:
                async with self._factory() as db:
                    await EventStore(db).append(
                        session_id,
                        kind,
                        payload=payload,
                        author_participant_id=author,
                    )
                    await db.commit()
            except Exception:  # noqa: BLE001 — a dead row beats a dead chat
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
