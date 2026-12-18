"""Transcript ingest: parser, cursors, idempotency (P3-4)."""

import hashlib
import json
import time
from pathlib import Path

import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from octave.db._bootstrap import create_sqlite_engine
from octave.db.config import DbConfig
from octave.db.models import Base, User
from octave.db.models.ingest import IngestCursor
from octave.db.models.vault import VaultItem
from octave.db.sqlite_adapter import SqliteVecAdapter
from octave.db.types import VaultKind
from octave.ingest.transcripts import parse_transcript_lines
from octave.ingest.worker import ingest_user_sessions

DIM = 64


def _jsonl(tmp_path: Path, name: str, rows: list[dict], *, age: float = 100) -> Path:
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    old = time.time() - age
    import os

    os.utime(p, (old, old))
    return p


def _user_msg(text: str, ts: str = "2026-12-01T10:00:00.000Z") -> dict:
    return {
        "type": "message",
        "id": "m1",
        "timestamp": ts,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _assistant_msg(text: str) -> dict:
    return {
        "type": "message",
        "id": "m2",
        "timestamp": "2026-12-01T10:00:05.000Z",
        "message": {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "hmm"},
                {"type": "text", "text": text},
            ],
        },
    }


class TestParser:
    def test_extracts_user_and_assistant_text_only(self):
        header = {"type": "session", "id": "abc", "version": 3}
        lines = [
            json.dumps(header),
            json.dumps(_user_msg("We should repaint the hallway next spring")),
            json.dumps(
                {
                    "type": "message",
                    "message": {"role": "toolResult", "content": "huge tool output"},
                }
            ),
            json.dumps(_assistant_msg("Good plan — hallway repaint in spring.")),
        ]
        chunks = parse_transcript_lines(lines)
        assert [c.role for c in chunks] == ["user", "assistant"]
        assert chunks[1].line == 3

    def test_skips_tiny_and_malformed(self):
        long_q = (
            "A sufficiently long question about the garage door actuator "
            "that someone asked me to remember for later."
        )
        lines = [
            "{broken",
            json.dumps(_user_msg("ok")),
            json.dumps(_user_msg(long_q)),
        ]
        chunks = parse_transcript_lines(lines)
        assert len(chunks) == 1

    def test_seq_start_continues(self):
        chunks = parse_transcript_lines(
            [
                json.dumps(
                    _user_msg(
                        "Second run content that is definitely long enough "
                        "to be emitted."
                    )
                )
            ],
            seq_start=7,
        )
        assert chunks[0].seq == 7


@pytest_asyncio.fixture
async def env(tmp_path: Path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'ing.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    config = DbConfig(
        adapter="sqlite-vec",
        url=f"sqlite+aiosqlite:///{tmp_path / 'ing.db'}",
        embedding_dim=DIM,
    )
    adapter = SqliteVecAdapter(config)
    async with engine.begin() as conn:
        await adapter.ensure_vector_store(conn)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(
            User(
                id="u1",
                username="u1",
                display_name="U",
                role="owner",
                password_hash="x",
            )
        )
        await db.commit()

    calls: list[str] = []

    async def fake_embed(text: str) -> list[float]:
        calls.append(text)
        h = (hashlib.sha256(text.encode()).digest() * 4)[:DIM]
        return [(b % 97) / 97.0 for b in h]

    yield factory, adapter, fake_embed, tmp_path, calls
    await engine.dispose()


async def _vault_count(factory, user_id: str) -> int:
    async with factory() as db:
        stmt = (
            select(func.count())
            .select_from(VaultItem)
            .where(
                VaultItem.user_id == user_id,
                VaultItem.kind == str(VaultKind.TRANSCRIPT_CHUNK),
            )
        )
        return int((await db.execute(stmt)).scalar())


class TestWorker:
    async def test_ingests_and_idempotent_rerun(self, env) -> None:
        factory, adapter, embed, tmp, calls = env
        sessions = tmp / "sessions"
        sessions.mkdir()
        _jsonl(
            sessions,
            "a.jsonl",
            [
                {"type": "session", "id": "ses1", "version": 3},
                _user_msg("What is the plan for the hallway repaint budget this year?"),
                _assistant_msg("We budgeted six hundred dollars and spring timing."),
            ],
        )
        stats = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats.chunks == 2 and stats.error is None
        assert await _vault_count(factory, "u1") == 2

        before = len(calls)
        stats2 = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats2.chunks == 0  # cursor caught up; no re-embedding
        assert len(calls) == before

    async def test_appends_resume_from_cursor(self, env) -> None:
        factory, adapter, embed, tmp, _ = env
        sessions = tmp / "sessions"
        sessions.mkdir()
        path = _jsonl(
            sessions,
            "a.jsonl",
            [
                {"type": "session", "id": "ses1", "version": 3},
                _user_msg("First question that is comfortably long enough to chunk."),
            ],
        )
        await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        # simulate pi appending + re-ageing the file
        with path.open("a") as fh:
            fh.write(
                json.dumps(
                    _assistant_msg(
                        "And the answer continues on with plenty of words "
                        "to be a chunk."
                    )
                )
                + "\n"
            )
        old = time.time() - 100
        import os

        os.utime(path, (old, old))
        stats = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats.chunks == 1
        async with factory() as db:
            cursor = (await db.execute(select(IngestCursor))).scalars().one()
            assert cursor.byte_offset == path.stat().st_size

    async def test_recent_file_skipped(self, env) -> None:
        factory, adapter, embed, tmp, _ = env
        sessions = tmp / "sessions"
        sessions.mkdir()
        _jsonl(
            sessions,
            "live.jsonl",
            [
                {"type": "session", "id": "s", "version": 3},
                _user_msg(
                    "This file is being written right now and must be skipped entirely."
                ),
            ],
            age=1,
        )
        stats = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats.chunks == 0 and stats.skipped_recent == 1

    async def test_budget_bounds_work_per_run(self, env) -> None:
        factory, adapter, embed, tmp, _ = env
        sessions = tmp / "sessions"
        sessions.mkdir()
        rows = [{"type": "session", "id": "s", "version": 3}] + [
            _user_msg(
                f"Question number {i} about topic {i} with enough length "
                "to be chunked individually."
            )
            for i in range(10)
        ]
        _jsonl(sessions, "big.jsonl", rows)
        stats = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
            max_chunks=4,
        )
        assert stats.chunks == 4
        stats2 = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=embed,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats2.chunks == 6  # remainder swept next time, no dupes
        assert await _vault_count(factory, "u1") == 10

    async def test_embed_failure_does_not_advance_cursor(self, env) -> None:
        factory, adapter, _embed, tmp, _ = env
        sessions = tmp / "sessions"
        sessions.mkdir()
        _jsonl(
            sessions,
            "a.jsonl",
            [
                {"type": "session", "id": "s", "version": 3},
                _user_msg(
                    "First long question that will fail at embedding time completely."
                ),
            ],
        )

        async def boom(text: str) -> list[float]:
            raise RuntimeError("lemonade on fire")

        stats = await ingest_user_sessions(
            session_factory=factory,
            adapter=adapter,
            sessions_dir=sessions,
            user_id="u1",
            embed=boom,
            embedding_model="fake",
            dim=DIM,
        )
        assert stats.error is not None and stats.chunks == 0
        assert await _vault_count(factory, "u1") == 0
        async with factory() as db:
            n = (
                await db.execute(select(func.count()).select_from(IngestCursor))
            ).scalar()
        assert n == 0  # rolled back together
