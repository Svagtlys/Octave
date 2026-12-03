"""Inference engine configuration persistence (issue #57).

Singleton row (id = "default"): its existence means "saved via Settings";
absence means "fall back to env". ``api_key`` is a secret — never log it;
redact ``***`` per the coding rules.
"""

from datetime import datetime

from sqlalchemy import JSON, Text
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["InferenceConfig", "ModelTagDef"]


class InferenceConfig(Base):
    """The one configured inference engine. Fields mirror
    ``octave.inference.config.AdapterConfig`` minus the env-only tuning
    knobs (``timeout_seconds``/``max_retries``)."""

    __tablename__ = "inference_config"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    """Fixed singleton id ``"default"`` — the store never generates ids."""
    adapter: Mapped[str] = mapped_column(Text, nullable=False)
    """Registry name or ``module.path:ClassName`` import string."""
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """Secret; empty string = unset. Never returned by any route."""
    default_model: Mapped[str | None] = mapped_column(Text)
    model_tags: Mapped[dict[str, list[str]] | None] = mapped_column(JSON)
    """Internal Octave capability tags per model id: ``{model_id: [tag, ...]}``.
    NULL = nothing tagged. Keys are provider model ids. Write-side validation
    lives in ``octave.inference.tagging``; malformed shapes degrade to
    untagged. Never touched by ``InferenceConfigStore.upsert`` — config saves
    and tag edits are independent writers of disjoint columns."""
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class ModelTagDef(Base):
    """One user-defined model tag (issue #14). The name **is** the identity —
    assignments reference it by value, so there is no surrogate id and no
    rename (delete + create is the supported path)."""

    __tablename__ = "model_tag_defs"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
