"""Automations: stored headless runs (TODO 2026-12-22 C2).

An Automation is a stored prompt an owner (or, later, a scheduler/webhook)
can fire without a browser open: the runner creates a real chat page, sends
the prompt to pi, and records an AutomationRun. Runs are normal sessions —
they surface in the notebook ToC like any other page, and their transcripts
live wherever transcripts live (pi JSONL), not in a parallel store.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, UTCDateTime, utcnow

#: Run lifecycle. ``running`` is guarded unique-per-automation by a partial
#: index (a scheduled loop can never stack two live runs of one automation).
RUN_STATUSES = ("running", "completed", "timeout", "failed")


class Automation(Base):
    """A named headless prompt owned by one user."""

    __tablename__ = "automations"
    __table_args__ = (
        UniqueConstraint(
            "created_by_user_id", "name", name="uq_automation_owner_name"
        ),
        Index("ix_automations_owner", "created_by_user_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    """Owner-as-single-responsible-human, same contract as sessions."""

    name: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    """What gets sent to pi verbatim, on every run."""

    notebook_id: Mapped[str | None] = mapped_column(
        ForeignKey("notebooks.id", ondelete="SET NULL", name="fk_automations_notebooks")
    )
    """Landing shelf for run pages. NULL = the owner's default shelf
    (``Loose pages``) resolved at run time, so renaming/deleting the
    notebook never strands the automation."""

    agent_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("agents.id", ondelete="SET NULL", name="fk_automations_agents"),
    )
    """Persona to run as (its Agents-UI prompt rides ``--system-prompt``
    at spawn). NULL = the home default — today's behavior."""

    runtime_host: Mapped[str] = mapped_column(
        Text, nullable=False, default="local", server_default="local"
    )
    """``local`` (the server) or a runner name — which machine's pi runs
    the job. Routing is _transport_for's (ADR 0005); the run inherits
    whatever that host implies."""

    target_session_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id", ondelete="SET NULL", name="fk_automations_target_sessions"
        ),
    )
    """Set = post each run into THIS conversation instead of creating a
    fresh page ("the news automation replies in our News chat"). Cleared
    to NULL when the page is deleted — the automation falls back to
    creating pages rather than dying on a dangling id."""

    enabled: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default="1"
    )
    max_wall_seconds: Mapped[int] = mapped_column(
        nullable=False, default=300, server_default="300"
    )
    """Per-run guardrail: past this the run is aborted and recorded
    ``timeout``. The budget-as-brake principle, smallest useful form."""

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class AutomationRun(Base):
    """One attempt. Kept even when the session never started (``error``
    says why) — silent automation failure is the worst outcome."""

    __tablename__ = "automation_runs"
    __table_args__ = (
        CheckConstraint(
            f"status IN {RUN_STATUSES!r}", name="ck_automation_runs_status"
        ),
        Index("ix_automation_runs_automation", "automation_id"),
        Index(
            "uq_automation_runs_one_running",
            "automation_id",
            unique=True,
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    automation_id: Mapped[str] = mapped_column(
        Text, ForeignKey("automations.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id", ondelete="SET NULL", name="fk_automation_runs_sessions"
        ),
    )
    """The page this run wrote. NULL when the run died before a session
    existed (spawn/config failure) — the error text is the only trace."""

    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    trigger: Mapped[str] = mapped_column(Text, nullable=False, default="manual")
    """``manual`` now (UI/curl); ``schedule``/``webhook`` land with the
    cron loop — recorded from day one so history answers 'what fired it'."""

    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
