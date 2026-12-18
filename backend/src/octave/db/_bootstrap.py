"""SQLite connection bootstrap — async_creator variant (Task 1 Spike A, Variant B).

The connect-event unwrap path (Variant A) failed the spike: under aiosqlite
the event fires on the wrong thread for ``enable_load_extension``. With an
``async_creator`` the extension is loaded inside the coroutine, on
aiosqlite's own thread, which is also the *correct* thread for
``load_extension`` — no cross-thread sqlite3 calls.

One of the two modules in this package allowed to touch ``sqlite_vec`` (the
other: ``sqlite_adapter``). Every new connection also gets FK enforcement on;
SQLite defaults leave it off per-connection.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import aiosqlite
import sqlite_vec
from sqlalchemy import event, make_url
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

__all__ = ["attach_transaction_control", "create_sqlite_engine", "make_async_creator"]

logger = logging.getLogger(__name__)


def make_async_creator(url: URL) -> Callable[[], Awaitable[Any]]:
    """Return an ``async_creator`` callable for ``create_async_engine``."""
    db_path = url.database or ":memory:"

    async def _connect() -> aiosqlite.Connection:
        conn = await aiosqlite.connect(db_path)
        await conn.enable_load_extension(True)
        await conn.load_extension(sqlite_vec.loadable_path())
        await conn.enable_load_extension(False)
        await conn.execute("PRAGMA foreign_keys=ON")
        await conn.execute("PRAGMA journal_mode=WAL")
        # Concurrent-writer collisions wait up to 5s for the write lock
        # instead of raising SQLITE_BUSY immediately (spec: Concurrency
        # posture). Policy beyond this (retry helpers) is deferred.
        await conn.execute("PRAGMA busy_timeout=5000")
        logger.debug("configured aiosqlite connection with vec0 and pragmas")
        return conn

    return _connect


def create_sqlite_engine(
    url: URL | str, *, begin_immediate: bool = False
) -> AsyncEngine:
    """The single choke point for SQLite engine creation (issue #27).

    Bundles the async creator (vec0 + PRAGMAs) with explicit transaction
    control. Engines built any other way silently reintroduce the
    RELEASE-SAVEPOINT-commits bug, so prefer this over calling
    ``create_async_engine`` directly. ``url`` is the logical SQLite URL
    (``sqlite:///path``); the driver scheme is always aiosqlite.
    """
    if isinstance(url, str):
        url = make_url(url)
    in_memory = url.database is None or url.database == ":memory:"
    # The engine URL is always the bare ``sqlite+aiosqlite://`` scheme (the
    # path lives in the async_creator), which SQLAlchemy's pool heuristic
    # reads as in-memory -> StaticPool: one DBAPI connection shared by every
    # session. For file-backed databases that is a bug, not a feature — two
    # concurrent requests collide in the explicit-BEGIN listener ("cannot
    # start a transaction within a transaction"). Give file DBs one
    # connection per checkout (NullPool; WAL + busy_timeout cover
    # contention) and keep StaticPool only for true in-memory URLs, where a
    # fresh connection would otherwise be a fresh, empty database.
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        async_creator=make_async_creator(url),
        poolclass=StaticPool if in_memory else NullPool,
    )
    attach_transaction_control(engine, immediate=begin_immediate)
    return engine


def attach_transaction_control(
    engine: AsyncEngine, *, immediate: bool = False
) -> None:
    """Give SQLite connections explicit transaction control (issue #27).

    Under pysqlite's default ``isolation_level=""``, ``SAVEPOINT`` opens an
    implicit transaction and ``RELEASE SAVEPOINT`` *commits it* — so
    ``session.begin_nested()`` (EventStore's seq-collision retry) silently
    commits the caller's whole pending transaction, breaking the
    "stores never commit; callers own the transaction boundary" convention.

    SQLAlchemy's documented remedy for pysqlite, verified to work through
    the ``async_creator`` path: disable the DBAPI's implicit-BEGIN behavior
    (``isolation_level = None``) and emit an explicit ``BEGIN`` whenever
    SQLAlchemy starts a root transaction. Savepoints then nest, roll back
    to their savepoint, and release without committing.

    Call exactly once per engine, immediately after ``create_async_engine``.

    ``immediate=True`` (BEGIN IMMEDIATE) is ONLY for single-flow writer
    processes (the recall MCP server): never upgrade-for-write, and never
    two concurrent sessions in one request. See the deadlocked-UI comment
    below before reaching for it anywhere else.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _disable_implicit_begin(dbapi_conn: Any, _conn_record: Any) -> None:
        dbapi_conn.isolation_level = None

    import os as _os

    if _os.environ.get("OCTAVE_DB_DEBUG_TXN") == "1":

        @event.listens_for(engine.sync_engine, "commit")
        def _dbg_commit(conn):  # noqa: ANN001
            logger.warning("TXN-END commit")

        @event.listens_for(engine.sync_engine, "rollback")
        def _dbg_rollback(conn):  # noqa: ANN001
            logger.warning("TXN-END rollback")

    @event.listens_for(engine.sync_engine, "begin")
    def _emit_explicit_begin(conn: Any) -> None:
        if _os.environ.get("OCTAVE_DB_DEBUG_TXN") == "1":
            import traceback

            frames = [
                f.strip().splitlines()[0]
                for f in traceback.format_stack()
                if "/octave/" in f or "\\octave\\" in f
            ]
            logger.warning("TXN-BEGIN :: %s", " <- ".join(frames[-4:]))
        # DEFERRED (sqlite default) — and it must stay that way: IMMEDIATE
        # turns every read connection into a writer, and any request that
        # overlaps two sessions (identity read + sliding-window touch)
        # self-deadlocks against itself: 5s busy_timeout per waiter,
        # chained = a frozen UI. The cross-process write contention that
        # motivated IMMEDIATE is solved where the writes actually happen
        # (recall server's own IMMEDIATE engine + locked-retry helper).
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")
