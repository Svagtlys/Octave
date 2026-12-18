"""Ingest worker: embed fresh transcript chunks into the vault (P3-4).

Runs synchronously inside the pi-spawn path (budgeted, so spawn delay
stays in the noise) — every new session therefore sweeps its user's
finished conversations into memory before answering. Files touched
seconds ago are skipped (active write in flight); a torn final line is
never consumed. All failures are logged, never fatal: chat spawn must
survive ingest being completely broken.

Chunk identity: sha1(file path) + per-file emit sequence -> idempotent
upserts. Restart-safe by byte-offset cursors: per file, vault chunks
and cursor advance in ONE transaction, so the cursor is never ahead of
the vault and a crash simply re-does the file (deduped by id).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select

from octave.db.models.ingest import IngestCursor
from octave.db.types import VaultKind
from octave.db.vault_store import VaultStore

from .transcripts import parse_transcript_lines

__all__ = ["IngestStats", "ingest_user_sessions"]

log = logging.getLogger(__name__)

_locks: dict[str, asyncio.Lock] = {}

#: Skip files modified within this many seconds (write in flight).
RECENT_SKIP_SECONDS = 5.0
#: Max bytes read from one file per run (a runaway transcript can't
#: stall a spawn; the cursor resumes next time).
MAX_BYTES_PER_FILE = 2_000_000


@dataclass
class IngestStats:
    files: int = 0
    chunks: int = 0
    skipped_recent: int = 0
    error: str | None = None


def _lock(user_id: str) -> asyncio.Lock:
    return _locks.setdefault(user_id, asyncio.Lock())


def _chunk_id(path: Path, seq: int) -> str:
    digest = hashlib.sha1(str(path).encode(), usedforsecurity=False).hexdigest()[:16]
    return f"ingest:{digest}:{seq}"


def _cursor_id(user_id: str, path: Path) -> str:
    digest = hashlib.sha1(
        f"{user_id}|{path}".encode(), usedforsecurity=False
    ).hexdigest()
    return f"cursor:{digest[:24]}"


def _pi_session_id(first_line: str) -> str | None:
    try:
        row = json.loads(first_line)
    except json.JSONDecodeError:
        return None
    if row.get("type") == "session":
        return str(row.get("id", "")) or None
    return None


async def ingest_user_sessions(
    *,
    session_factory: Any,
    adapter: Any,
    sessions_dir: Path,
    user_id: str,
    embed: Callable[[str], Awaitable[list[float]]],
    embedding_model: str,
    dim: int,
    max_chunks: int = 80,
) -> IngestStats:
    """Embed everything new under ``sessions_dir`` for one user.

    Returns stats; NEVER raises — spawn callers treat ingest as advisory.
    """
    stats = IngestStats()
    if not sessions_dir.is_dir():
        return stats
    try:
        async with _lock(user_id):
            files = sorted(sessions_dir.glob("*.jsonl"))
            budget = max_chunks
            for path in files:
                if budget <= 0:
                    break
                try:
                    budget -= await _ingest_file(
                        session_factory=session_factory,
                        adapter=adapter,
                        path=path,
                        user_id=user_id,
                        embed=embed,
                        embedding_model=embedding_model,
                        dim=dim,
                        budget=budget,
                        stats=stats,
                    )
                except Exception as exc:  # noqa: BLE001 — one bad file ≠ sweep
                    log.exception("ingest: %s failed; continuing sweep", path.name)
                    stats.error = f"{path.name}: {type(exc).__name__}: {exc}"
    except Exception as exc:  # pragma: no cover — defensive
        log.exception("ingest sweep crashed")
        stats.error = str(exc)
    return stats


async def _ingest_file(
    *,
    session_factory: Any,
    adapter: Any,
    path: Path,
    user_id: str,
    embed: Callable[[str], Awaitable[list[float]]],
    embedding_model: str,
    dim: int,
    budget: int,
    stats: IngestStats,
) -> int:
    """Ingest one transcript file; return chunks embedded."""
    if time.time() - path.stat().st_mtime < RECENT_SKIP_SECONDS:
        stats.skipped_recent += 1
        return 0

    async with session_factory() as db:
        cursor = (
            await db.execute(
                select(IngestCursor).where(
                    IngestCursor.user_id == user_id,
                    IngestCursor.session_path == str(path),
                )
            )
        ).scalar_one_or_none()
    offset = cursor.byte_offset if cursor else 0
    seq_start = cursor.lines_emitted if cursor else 0

    with path.open("rb") as fh:
        fh.seek(offset)
        data = fh.read(MAX_BYTES_PER_FILE + 1)
    if len(data) > MAX_BYTES_PER_FILE:
        cut = data.rfind(b"\n", 0, MAX_BYTES_PER_FILE)
        data = data[: cut + 1] if cut > 0 else b""
    if data and not data.endswith(b"\n"):  # never consume a torn line
        cut = data.rfind(b"\n")
        data = data[: cut + 1] if cut >= 0 else b""
    if not data:
        return 0

    lines = data.decode("utf-8", errors="replace").splitlines()
    chunks = parse_transcript_lines(lines, seq_start=seq_start)
    pi_session_id = _pi_session_id(lines[0]) if lines else None

    if not chunks:
        # Nothing emit-able, but the bytes are consumed — advance.
        async with session_factory() as db:
            await _save_cursor(
                db,
                user_id,
                path,
                byte_offset=offset + len(data),
                lines_emitted=seq_start,
            )
            await db.commit()
        return 0

    embedded = 0
    byte_end = offset
    emitted_through = seq_start

    async with session_factory() as db:
        vault = VaultStore(adapter, db)
        for chunk in chunks[:budget]:
            vec = await embed(chunk.text)
            if len(vec) != dim:
                raise RuntimeError(
                    f"embedding width {len(vec)} != configured {dim}; "
                    "align OCTAVE_DB_EMBEDDING_DIM with OCTAVE_EMBED_MODEL"
                )
            label = pi_session_id[:8] if pi_session_id else "session"
            await vault.upsert(
                item_id=_chunk_id(path, chunk.seq),
                user_id=user_id,
                kind=VaultKind.TRANSCRIPT_CHUNK,
                name=f"conversation {label} @ {chunk.ts[:16]}",
                content=f"{chunk.role}: {chunk.text}",
                meta={
                    "source": "ingest",
                    "pi_session_id": pi_session_id,
                    "file": path.name,
                    "chunk_seq": chunk.seq,
                    "ts": chunk.ts,
                    "role": chunk.role,
                },
                embedding=vec,
                embedding_model=embedding_model,
            )
            embedded += 1
            emitted_through = chunk.seq + 1
            byte_end = offset + _byte_len_through(lines, chunk.line)
        await _save_cursor(db, user_id, path, byte_end, emitted_through)
        await db.commit()

    stats.files += 1
    stats.chunks += embedded
    if embedded:
        log.info("ingest: %s -> %d chunks", path.name, embedded)
    return embedded


def _byte_len_through(lines: list[str], line_idx: int) -> int:
    return sum(
        len(line.encode("utf-8", errors="replace")) + 1
        for line in lines[: line_idx + 1]
    )


async def _save_cursor(
    db: Any,
    user_id: str,
    path: Path,
    byte_offset: int,
    lines_emitted: int,
) -> None:
    cid = _cursor_id(user_id, path)
    row = await db.get(IngestCursor, cid)
    if row is None:
        db.add(
            IngestCursor(
                id=cid,
                user_id=user_id,
                session_path=str(path),
                byte_offset=byte_offset,
                lines_emitted=lines_emitted,
            )
        )
    else:
        row.byte_offset = byte_offset
        row.lines_emitted = lines_emitted
    await db.flush()
