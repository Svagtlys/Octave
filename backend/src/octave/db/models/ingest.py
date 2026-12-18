"""Transcript-ingest cursors — "how far have we embedded this file?"

One row per (user, session JSONL path). Byte-offset into the append-only
pi transcript + the number of emit-able lines already chunked (so chunk
ids stay stable). Deleting/re-ingesting a file is done by hand: delete
the row (and the vault chunks, if you're thorough).
"""

from datetime import datetime

from sqlalchemy import Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["IngestCursor"]


class IngestCursor(Base):
    __tablename__ = "ingest_cursors"
    __table_args__ = (
        UniqueConstraint("user_id", "session_path", name="uq_ingest_cursor"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    """No FK: pi homes can outlive DB rows by design, and the ingest
    worker must never fail on bookkeeping joins. Owner-scoping is the
    caller's job (one worker per user)."""

    session_path: Mapped[str] = mapped_column(Text, nullable=False)
    """Absolute path as seen by the ingest host."""

    byte_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Bytes consumed; the next read starts here."""

    lines_emitted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Persisted seq_start for stable chunk ids."""

    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
