"""Notebook shelving: notebooks group pages (sessions); stickies are the Now pile.

Vocabulary per the Notebook UI plan (plans/2026-12-29-notebook-ui-swap.md):
a *notebook* is a project/life-area; a *page* IS a session (the transcript is
the page content — we deliberately do not fork a second conversation table);
*stickies* are the transient Now layer: quick captures and delivered
automation output, draggable (pos_x/pos_y) and dismissable (DELETE).
"""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["Notebook", "Sticky"]

DEFAULT_NOTEBOOK_NAME = "Loose pages"


class Notebook(Base):
    """A project shelf. Sessions name it via ``sessions.notebook_id``.

    ``created_by_user_id`` is the single owner (view-scoped, like sessions).
    Deleting a notebook is refused while it holds pages (route-level 409);
    the FK is SET NULL as the hard floor so a deletion can never eat pages.
    """

    __tablename__ = "notebooks"
    __table_args__ = (
        Index("ix_notebooks_created_by_user", "created_by_user_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class Sticky(Base):
    """One note in the Now pile. User-authored or delivered (``source``).

    Position is user-sorted (dragged); NULL = client-pick. Dismiss is a
    hard DELETE — the Now pile has no archive by design; anything worth
    keeping belongs on a page.
    """

    __tablename__ = "stickies"
    __table_args__ = (
        Index("ix_stickies_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    """Who/what delivered it ("You", an automation name, ...); NULL = user."""
    pos_x: Mapped[int | None] = mapped_column(Integer)
    pos_y: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
