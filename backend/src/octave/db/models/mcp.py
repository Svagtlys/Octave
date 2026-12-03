"""MCP Connector configuration persistence.

Replaces the env-file config story. ``env`` may carry secrets — never log it;
redact ``***`` per the coding rules.
"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from octave.db.models.base import Base, UTCDateTime, utcnow

__all__ = ["McpGlobalConfig", "McpServer", "McpToolTagDef"]


class McpServer(Base):
    """One configured MCP server. Transport shape is enforced in the DB:
    stdio requires ``command``, http requires ``url``, and the two are
    mutually exclusive."""

    __tablename__ = "mcp_servers"
    __table_args__ = (
        UniqueConstraint("name", name="uq_mcp_servers_name"),
        CheckConstraint(
            "(transport = 'stdio' AND command IS NOT NULL AND url IS NULL) OR "
            "(transport = 'http' AND url IS NOT NULL AND command IS NULL)",
            name="ck_mcp_servers_transport_shape",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    transport: Mapped[str] = mapped_column(Text, nullable=False)
    """``stdio | http``."""

    command: Mapped[str | None] = mapped_column(Text)
    args: Mapped[list[str] | None] = mapped_column(JSON)
    url: Mapped[str | None] = mapped_column(Text)
    env: Mapped[dict[str, str] | None] = mapped_column(JSON)
    headers: Mapped[dict[str, str] | None] = mapped_column(JSON)
    """HTTP auth headers (secrets — never log). stdio rows leave NULL."""

    tool_tags: Mapped[dict[str, list[str]] | None] = mapped_column(JSON)
    """Internal Octave tags per discovered tool: ``{tool_name: [tag, ...]}``.
    NULL = nothing tagged. Keys are original (unprefixed) MCP tool names —
    the same addressing as ``ToolRegistry.call_tool``. Write-side validation
    lives in ``octave.mcp.tagging``; malformed shapes degrade to untagged."""

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class McpGlobalConfig(Base):
    """MCP plane-wide defaults (issue #58). Singleton row (id = "default"):
    existence means "saved via Settings"; absence means "fall back to
    ``McpSettings`` env". No secrets — every field is non-sensitive."""

    __tablename__ = "mcp_global_config"
    __table_args__ = (
        CheckConstraint(
            "transport IN ('stdio', 'http')",
            name="ck_mcp_global_config_transport",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    """Fixed singleton id ``"default"`` — the store never generates ids."""
    transport: Mapped[str] = mapped_column(Text, nullable=False)
    """``stdio | http`` — UI pre-selection for new servers."""
    request_timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    initialize_timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_base_delay_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_max_delay_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    restart_max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class McpToolTagDef(Base):
    """One user-defined tool tag (issue #22). The name **is** the identity —
    assignments reference it by value, so there is no surrogate id and no
    rename (delete + create is the supported path)."""

    __tablename__ = "mcp_tool_tag_defs"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
