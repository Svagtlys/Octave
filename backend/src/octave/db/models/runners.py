"""pi runner registry — PCs that host pi processes (Phase 2, ADR 0005).

A *runner* is one machine running the ``octave.pi_bridge.host`` daemon:
sessions whose ``sessions.runtime_host`` names a runner spawn their pi
there (WsTransport → daemon) instead of locally. The daemon owns that
PC's pi config; Octave only needs the endpoint + shared bearer token.

``bearer_token`` is a secret: never log it, never serialize it in an API
view (the response models are the redaction boundary, MCP-style). v1
semantics: one daemon serves ONE pi process — a second session on a busy
runner fails loud at spawn.
"""

from datetime import datetime

from sqlalchemy import Boolean, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["PiRunner"]


class PiRunner(Base):
    __tablename__ = "pi_runners"
    __table_args__ = (UniqueConstraint("name", name="uq_pi_runners_name"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    """Referenced verbatim by ``sessions.runtime_host``."""

    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    """ws:// or wss:// URL of the pi-host daemon."""

    bearer_token: Mapped[str] = mapped_column(Text, nullable=False)
    """Shared secret; must match the daemon's configured token."""

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow
    )
