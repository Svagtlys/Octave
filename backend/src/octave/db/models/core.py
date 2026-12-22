"""Identity tables: users, agents, and the participants supertype.

``participants`` is class-table inheritance over ``users`` and ``agents``:
exactly one of the two FKs is non-null, giving ``events.author_participant_id``
a single FK target. A2A is then just an event authored by one participant and
addressed to another — no special machinery.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["Agent", "Participant", "User"]


class User(Base):
    """A human account: ownership anchor plus login credentials (issue #122).

    Deliberately minimal — preferences are ``vault_items(kind=preference)``
    per the vault-separation ADR. ``username`` is immutable in 1.0 and is NOT
    the OIDC identity (see auth design spec). ``password_hash`` NULL means
    "no password credential" (the OIDC-provisioned shape); login on a
    NULL-hash account fails closed. ``role``/``status`` are TEXT +
    app-validated enums (``octave.db.types.UserRole``/``UserStatus``).
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    """Lowercased ``[a-z0-9._-]{2,32}``; app-validated, immutable in 1.0."""
    password_hash: Mapped[str | None] = mapped_column(Text)
    """argon2id encoded hash; NULL = no password credential (OIDC shape)."""
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, default="member")
    """``UserRole`` (app-validated): ``owner | member``."""
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    """``UserStatus`` (app-validated): ``active | deactivated``."""
    timezone: Mapped[str | None] = mapped_column(Text)
    """IANA zone name (``America/Los_Angeles``) for the F date/time
    injection; NULL = server-local (labeled explicitly — an unmarked
    local time is a fresh ambiguity, not an answer). App-validated on
    write (ZoneInfo round-trip)."""

    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )


class UserIdentity(Base):
    """External SSO identity bound to a local user (OIDC subject ↔ user).

    ``password_hash`` NULL on the user + one row here is the SSO-only
    shape the auth schema anticipated. ``provider`` is a stable slug
    (``authentik`` today; keyed so a second IdP never collides on the
    same ``subject``). Email is denormalized for audit display only —
    never used for linking."""

    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint(
            "provider", "subject", name="uq_user_identities_provider_subject"
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False, default="authentik")
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Agent(Base):
    """The Agent Registry. An agent is NOT a subtype of user: it has a model
    binding, a lifecycle, and it never owns data (``sessions``/``vault_items``
    point at ``users``)."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    model_binding: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """``octave.db.types.ModelBinding`` JSON: tag or explicit provider-model
    pair. App-validated at write time; NULL means "unusable" — spawn fails
    loud on it."""

    assignments: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    """``octave.db.types.AgentAssignments`` JSON: named vault-item references
    (prompt / skills / preference_names) and capability tags (tags, plus the
    deprecated preference_tags alias)."""

    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    """``active | paused`` (AgentStatus, app-validated) — definition-level
    gate; instance lifecycle lives in ``agent_instances``."""

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )


class Participant(Base):
    """A speaking entity: exactly one of ``user_id`` / ``agent_id`` is set.

    The ``user`` / ``agent`` relationships exist so the ORM unit-of-work
    orders INSERTs correctly: flush sorting follows the relationship graph,
    NOT ``ForeignKey`` declarations, so without these edges participants
    could be inserted before the users/agents they reference (loud
    ``IntegrityError`` under ``PRAGMA foreign_keys=ON``). They declare no
    schema — column definitions remain the single source of DDL.
    """

    __tablename__ = "participants"
    __table_args__ = (
        CheckConstraint(
            "(user_id IS NULL) != (agent_id IS NULL)",
            name="ck_participants_exactly_one_identity",
        ),
        UniqueConstraint("user_id", name="uq_participants_user"),
        UniqueConstraint("agent_id", name="uq_participants_agent"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE")
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    """Display name within sessions; denormalised for transcript rendering."""

    # Flush sorting follows the relationship graph, not ForeignKey
    # declarations; without these edges the unit-of-work can emit the
    # participants INSERT before the users/agents INSERTs it references.
    user: Mapped[User | None] = relationship("User", foreign_keys=[user_id])
    agent: Mapped[Agent | None] = relationship("Agent", foreign_keys=[agent_id])
