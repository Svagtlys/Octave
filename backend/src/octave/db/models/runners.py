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

__all__ = ["PairingCode", "PiRunner"]


class PairingCode(Base):
    """One-time device pairing code (owner-issued, short-lived).

    Only the sha256 hex is stored: a code leak from the DB is useless, and
    the plaintext lives only in the UI clipboard and the device's memory.
    Redemption is single-use (``redeemed_at``) and expiry is enforced at
    redeem time (15 minutes by default)."""

    __tablename__ = "pairing_codes"

    code_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    redeemed_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    device_name: Mapped[str | None] = mapped_column(Text, nullable=True)


class PiRunner(Base):
    __tablename__ = "pi_runners"
    __table_args__ = (UniqueConstraint("name", name="uq_pi_runners_name"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    """Referenced verbatim by ``sessions.runtime_host``."""

    kind: Mapped[str] = mapped_column(Text, nullable=False, default="dial")
    """``dial``: Octave connects out to ``endpoint`` (power-user mode).
    ``device``: the PC dials IN to ``/ws/pi-host`` and authenticates with
    ``device_token_hash`` — the pairing flow's shape (no endpoint, no
    shared static token, NAT-friendly)."""

    endpoint: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """ws:// or wss:// URL of the pi-host daemon (dial kind only;
    empty for dial-in devices)."""

    bearer_token: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """Shared secret; must match the daemon's configured token (dial kind
    only). Secret: never logged, never serialized (the API views are the
    redaction boundary, MCP-style)."""

    device_token_hash: Mapped[str | None] = mapped_column(
        Text, nullable=True, index=True
    )
    """sha256 hex of the device's long-lived token (device kind only).
    The plaintext is shown exactly once, at pairing."""

    user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Assigned Octave user: sessions owned by this user route here, and
    the home bundle renders this user's config."""

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    last_seen_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    """Last device WS activity — the UI's online/offline signal."""

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow
    )
