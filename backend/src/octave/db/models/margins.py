"""Margin notes: the D5 desktop margin column (docs/UI-ROADMAP.md).

A *margin note* is a session-scoped annotation with two sources and one
affordance:

- ``kind="pin"`` — a saved response the user pinned from the transcript
  (``source_seq`` = the transcript event ``seq`` it quotes).
- ``kind="note"`` — the user's own jotting.

Anything in the margin can be *cited*: the client attaches note ids to
an outgoing prompt so the quoted text rides into the message as context
(composition is client-side; the note is the durable handle).
"""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["MarginNote", "MARGIN_KINDS"]

MARGIN_KINDS = ("note", "pin")


class MarginNote(Base):
    """One margin entry on one page (session)."""

    __tablename__ = "margin_notes"
    __table_args__ = (
        Index("ix_margin_notes_session", "session_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    author_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="note")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    """The quote or the jotting. For pins the client fills this with the
    excerpted message text (denormalized: transcripts paginate, the
    margin must survive old pages unloading)."""
    source_seq: Mapped[int | None] = mapped_column(nullable=True)
    """Transcript seq the pin quotes (hover-highlight anchor); None for
    user jottings."""
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
