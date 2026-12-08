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
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import InferenceConfig, ModelTagDef
from octave.inference.config_store import SINGLETON_ID
from octave.inference.errors import (
    ModelTagConfigMissing,
    ModelTagInUse,
    ModelTagInvalidName,
    ModelTagNameTaken,
    ModelTagUndefined,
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

    # -- owner row -------------------------------------------------------

    async def _get_config_row(self) -> InferenceConfig:
        """The singleton is the assignment owner: tags annotate the models of
        the configured engine, so assignment requires a saved config.
        Auto-creating the row would flip the config source from ``"env"`` to
        ``"db"`` — never (spec #14 §2, plan deviation note)."""
        row = await self._session.get(InferenceConfig, SINGLETON_ID)
        if row is None:
            raise ModelTagConfigMissing(
                "model tag assignment requires a saved inference config"
            )
        return row

    # -- assignment writes -------------------------------------------------

    async def assign_tags(self, *, model_id: str, tags: Sequence[str]) -> None:
        """Full replacement of one model's tags (vault ``upsert`` semantics;
        empty list clears). Validates format then definition of every tag;
        model ids are NOT validated against live ``list_models()`` discovery —
        tags are declarative and may precede first discovery or survive model
        churn (the #22 posture for tool names)."""
        config = await self._get_config_row()
        for tag in tags:
            if not MODEL_TAG_NAME_PATTERN.match(tag):
                raise ModelTagInvalidName(f"invalid model tag name: {tag!r}")
        undefined = [
            tag
            for tag in dict.fromkeys(tags)
            if await self._session.get(ModelTagDef, tag) is None
        ]
        if undefined:
            raise ModelTagUndefined(
                f"undefined model tags: {', '.join(repr(t) for t in undefined)}",
                tags=tuple(undefined),
            )
        mapping = {
            model: sorted(tag_set)
            for model, tag_set in _parse_tag_map(config.model_tags).items()
        }
        if tags:
            mapping[model_id] = sorted(set(tags))
        else:
            mapping.pop(model_id, None)
        config.model_tags = mapping or None  # fresh dict: JSON change detection
        await self._session.flush()

    async def unassign_tags(self, *, model_id: str) -> None:
        """Remove one model's tags entirely. Unknown model key is a no-op."""
        config = await self._get_config_row()
        mapping = {
            model: sorted(tag_set)
            for model, tag_set in _parse_tag_map(config.model_tags).items()
        }
        mapping.pop(model_id, None)
        config.model_tags = mapping or None
        await self._session.flush()

    # -- definition delete ---------------------------------------------------

    async def delete_tag_def(self, name: str, *, force: bool = False) -> bool:
        """Delete one definition. Referenced + ``force=False`` raises
        ``ModelTagInUse`` (message lists offending model ids); ``force=True``
        strips the tag from the assignment map in the same transaction, then
        deletes the def. Returns existence (idempotent for absent names)."""
        row = await self._session.get(ModelTagDef, name)
        if row is None:
            return False
        config = await self._session.get(InferenceConfig, SINGLETON_ID)
        referencing = (
            sorted(
                model
                for model, tags in _parse_tag_map(config.model_tags).items()
                if name in tags
            )
            if config is not None
            else []
        )
        if referencing and not force:
            offenders = ", ".join(referencing)
            raise ModelTagInUse(
                f"model tag {name!r} is assigned on models: {offenders}",
                model_ids=tuple(referencing),
            )
        if referencing and config is not None:
            config.model_tags = _strip_tag(config.model_tags, name)
        await self._session.delete(row)
        await self._session.flush()
        return True

    # -- read surface (the tag_lookup seam implementation) --------------------

    async def _tag_map(self) -> dict[str, frozenset[str]]:
        config = await self._session.get(InferenceConfig, SINGLETON_ID)
        return _parse_tag_map(config.model_tags) if config is not None else {}

    async def resolve_model(self, tag: str) -> str | None:
        """Single-tag convenience over :meth:`resolve_models` (legacy seam).
        Reads stored truth only: a model removed from the engine surfaces
        later as ``ModelNotFoundError`` at call time — the declarative
        posture preserved."""
        return await self.resolve_models([tag])

    async def resolve_models(self, tags: Sequence[str]) -> str | None:
        """The production ``tag_lookup`` (``octave.db.binding``): the
        lexicographically-first model id carrying *every* tag (AND-matched),
        ``None`` on miss (spec #14 D4 — deterministic pick, no hidden state;
        the decision-model successor replaces exactly this body)."""
        wanted = frozenset(tags)
        if not wanted:
            return None
        candidates = [
            model for model, model_tags in (await self._tag_map()).items()
            if wanted <= model_tags
        ]
        return min(candidates) if candidates else None

    async def models_by_tag(
        self, *tags: str, match_all: bool = False
    ) -> list[str]:
        """Sorted model ids carrying the tags: OR by default, AND with
        ``match_all=True``. No tags passed = every tagged model (this is the
        surface #42 consumes). Unknown tag names are legal on read — empty
        result if nothing carries them."""
        wanted = frozenset(tags)
        hits: list[str] = []
        for model, model_tags in (await self._tag_map()).items():
            if not wanted:
                hits.append(model)
            elif match_all:
                if wanted <= model_tags:
                    hits.append(model)
            elif wanted & model_tags:
                hits.append(model)
        return sorted(hits)

    async def tags_for(self, *, model_id: str) -> frozenset[str]:
        """Tags for one model; unknown key = empty."""
        return (await self._tag_map()).get(model_id, frozenset())

    async def defined_tags(self) -> list[ModelTagDef]:
        """The user's tag registry (passthrough)."""
        return await self.list_tag_defs()
