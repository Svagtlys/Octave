"""Model tagging (issue #14): user-defined tag registry + capability lookup.

``ModelTagStore`` — plane-owned store (the ``McpConfigStore`` pattern): one
``AsyncSession`` per instance, **never commits**. Owns the ``model_tag_defs``
registry and the ``inference_config.model_tags`` JSON map, validating every
assignment against the user's definitions.

``resolve_model`` matches the async ``tag_lookup`` seam
(``octave.db.binding``) — it is the production implementation the composition
builders default in.

Design posture (spec #14 D7): unlike MCP tool tagging there is no inventory
registry to join — the stored map **is** the lookup source, so read and write
surfaces share one class. ``InferenceConfigStore``, the adapters, and the
registry are untouched: a tag edit never looks like a config change.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import ModelTagDef
from octave.inference.errors import (
    ModelTagInvalidName,
    ModelTagNameTaken,
)

__all__ = ["MODEL_TAG_NAME_PATTERN", "ModelTagStore"]

logger = logging.getLogger(__name__)

MODEL_TAG_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
"""Valid tag name: lowercase snake_case, starts with a letter, max 64 chars.
The regex is the *definition* of a valid tag — enforced on def creation and
structurally on assignment."""


def _parse_tag_map(raw: Any) -> dict[str, frozenset[str]]:
    """Tolerant parse of a ``model_tags`` JSON column.

    Malformed shapes (non-dict column, non-list or non-string values) degrade
    to untagged with a logged warning — the established corrupt-JSON tolerance
    from ``mcp/tagging.py`` and ``context/injection.py``. Read paths never
    raise on config data.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "model_tags: malformed map (%s) — treated as untagged",
            type(raw).__name__,
        )
        return {}
    parsed: dict[str, frozenset[str]] = {}
    for key, value in raw.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, list)
            or not all(isinstance(tag, str) for tag in value)
        ):
            logger.warning(
                "model_tags: malformed entry %r — treated as untagged", key
            )
            continue
        parsed[key] = frozenset(value)
    return parsed


def _strip_tag(raw: Any, tag: str) -> dict[str, list[str]] | None:
    """Remove ``tag`` from every model entry; empty entries are dropped and an
    emptied map becomes NULL. Returns a fresh dict (JSON mutation detection
    needs reassignment, not in-place edits)."""
    stripped = {
        model: sorted(t for t in tags if t != tag)
        for model, tags in _parse_tag_map(raw).items()
    }
    stripped = {model: tags for model, tags in stripped.items() if tags}
    return stripped or None


class ModelTagStore:
    """Tag-def registry + per-model assignments. One session per instance;
    never commits — callers own transaction boundaries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- definitions ---------------------------------------------------

    async def create_tag_def(
        self, *, name: str, description: str | None = None
    ) -> ModelTagDef:
        """Register one tag. Raises ``ModelTagInvalidName`` /
        ``ModelTagNameTaken``."""
        if not MODEL_TAG_NAME_PATTERN.match(name):
            raise ModelTagInvalidName(f"invalid model tag name: {name!r}")
        row = ModelTagDef(name=name, description=description)
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as exc:  # race between check and insert
            raise ModelTagNameTaken(name) from exc
        return row

    async def get_tag_def(self, name: str) -> ModelTagDef | None:
        return await self._session.get(ModelTagDef, name)

    async def list_tag_defs(self) -> list[ModelTagDef]:
        stmt = select(ModelTagDef).order_by(ModelTagDef.name)
        return list((await self._session.execute(stmt)).scalars().all())

    async def update_tag_def(
        self, name: str, *, description: str | None
    ) -> ModelTagDef | None:
        """Description-only — no rename in v1 (rename would rewrite every
        assignment map; delete + create is the supported path). Returns
        ``None`` if the name is absent."""
        row = await self._session.get(ModelTagDef, name)
        if row is None:
            return None
        row.description = description
        await self._session.flush()
        return row
