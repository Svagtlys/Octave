"""Locked-write retry: survive the deferred-transaction upgrade race.

WAL + deferred BEGIN means a transaction that READs first and WRITES
later dies with an *instant* ``SQLITE_BUSY`` (busy_timeout does not
cover write upgrades) if another process commits in between — the
recall MCP server makes that second process real. The window is
milliseconds; three patient attempts close it.

Scope discipline: apply at endpoints proven to race (session create)
or that read-then-write on every call. Do NOT wrap handler bodies with
side effects outside the transaction.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.exc import OperationalError

__all__ = ["commit_writes"]

log = logging.getLogger(__name__)


def _is_locked(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "database is locked" in msg or "sqlite_busy" in msg


async def commit_writes[
    T,
](
    session: Any,  # AsyncSession
    do_writes: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    delay: float = 0.05,
) -> T:
    """Run ``do_writes`` + commit, retrying on SQLITE_BUSY.

    ``do_writes`` must be re-runnable: every retry starts after a full
    rollback of the failed attempt.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            result = await do_writes()
            await session.commit()
            return result
        except OperationalError as exc:
            if not _is_locked(exc):
                raise
            last = exc
            await session.rollback()
            log.warning(
                "write hit SQLITE_BUSY (attempt %d/%d); retrying",
                attempt + 1,
                attempts,
            )
            await asyncio.sleep(delay * (attempt + 1))
    assert last is not None
    raise last
