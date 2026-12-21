"""Session files: the durable "context ledger" behind a page.

Whatever rides into a page — chat image attachments, explicit uploads
(later: paperless pulls, screenshots) — is mirrored here as metadata +
a blob on disk, so the page can *show* what it is built from instead of
only naming it in text. Transcript rows stay the conversation's own
record; this is the furniture around it.

Blob layout under the files root: ``<user_id>/<file_id><ext>`` — ids
are random, the tree is flat per user, and nothing trusts the client's
filename beyond display.
"""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["SessionFile", "FILE_SOURCES"]

FILE_SOURCES = ("chat", "upload")

MAX_FILE_BYTES = 12 * 1024 * 1024
"""Same cap the speech route uses; a page ledger is not a
hard drive."""

VIEWABLE_MIMES = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "application/pdf",
)
"""What the viewer will inline. Uploads outside this set are rejected
(we are not a general drive)."""


class SessionFile(Base):
    """One ledger item on one page (session)."""

    __tablename__ = "session_files"
    __table_args__ = (
        Index("ix_session_files_session", "session_id"),
        Index("ix_session_files_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    """Display name only — sanitized at write, never used for storage."""
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    """Path relative to the files root (``<user_id>/<id><ext>``)."""
    source: Mapped[str] = mapped_column(Text, nullable=False, default="upload")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
