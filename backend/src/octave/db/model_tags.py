"""Model tags: registry, assignments, capability derivation + probe.

Phase 5 relocation out of the deleted ``octave/inference/`` adapter stack.
Kept because model tagging is a Settings feature with no dependency on how
models are *called* — the store is plane-owned DB code (``McpConfigStore``
pattern: one ``AsyncSession`` per instance, **never commits**), and the
derivation/probe are pure functions over the catalog the pi runtime
reports (see ``octave.pi_bridge.model_catalog``).

Design posture (spec #14, unchanged):
- There is no inventory registry to join — the stored
  ``inference_config.model_tags`` map **is** the lookup source, so read
  and write surfaces share one class.
- Assignment requires a saved config row (tags annotate the configured
  engine's models); auto-creating the singleton would masquerade a tag
  write as a config save (spec #14 §2).
- Tags are declarative: model ids are not validated against live
  discovery, and undefined tag NAMES are validated against the user's
  registry (and the pattern) on write, legal-but-empty on read.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.inference_store import SINGLETON_ID
from octave.db.models import InferenceConfig, ModelTagDef

__all__ = [
    "DETECTED_DEF_DESCRIPTION",
    "DERIVED_TAG_NAMES",
    "MODEL_TAG_NAME_PATTERN",
    "ModelTagConfigMissing",
    "ModelTagError",
    "ModelTagInUse",
    "ModelTagInvalidName",
    "ModelTagNameTaken",
    "ModelTagStore",
    "ModelTagUndefined",
    "ProbeReport",
    "derive_model_tags",
    "probe_model_tags",
]

logger = logging.getLogger(__name__)

MODEL_TAG_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
"""Valid tag name: lowercase snake_case, starts with a letter, max 64 chars.
The regex is the *definition* of a valid tag — enforced on def creation and
structurally on assignment."""


class ModelTagError(Exception):
    """Base for model-tag errors."""


class ModelTagInvalidName(ModelTagError):
    """A model tag name fails the ``^[a-z][a-z0-9_]{0,63}$`` pattern."""


class ModelTagNameTaken(ModelTagError):
    """A model tag definition with this name already exists."""

    def __init__(self, name: str) -> None:
        super().__init__(f"model tag {name!r} is already defined")


class ModelTagUndefined(ModelTagError):
    """Assignment references a tag that is not defined."""

    def __init__(self, message: str, *, tags: tuple[str, ...]) -> None:
        super().__init__(message)
        self.tags = tags


class ModelTagInUse(ModelTagError):
    """Delete blocked: the tag is assigned on models."""

    def __init__(self, message: str, *, model_ids: tuple[str, ...]) -> None:
        super().__init__(message)
        self.model_ids = model_ids


class ModelTagConfigMissing(ModelTagError):
    """Assignment requires a saved inference config (the owner row).

    Auto-creating the singleton would flip ``GET /settings/inference``'s
    source from ``"env"`` to ``"db"`` — a tag write must never masquerade
    as a config save (spec #14 §2)."""


def _parse_tag_map(raw: Any) -> dict[str, frozenset[str]]:
    """Tolerant parse of a ``model_tags`` JSON column.

    Malformed shapes (non-dict column, non-list or non-string values) degrade
    to untagged with a logged warning — the established corrupt-JSON tolerance
    from ``context/injection.py``. Read paths never raise on config data.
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
        model ids are NOT validated against live discovery — tags are
        declarative and may precede first discovery or survive model churn."""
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

    # -- read surface --------------------------------------------------------

    async def _tag_map(self) -> dict[str, frozenset[str]]:
        config = await self._session.get(InferenceConfig, SINGLETON_ID)
        return _parse_tag_map(config.model_tags) if config is not None else {}

    async def resolve_model(self, tag: str) -> str | None:
        """Single-tag convenience over :meth:`resolve_models` (legacy seam).
        Reads stored truth only."""
        return await self.resolve_models([tag])

    async def resolve_models(self, tags: Sequence[str]) -> str | None:
        """The lexicographically-first model id carrying *every* tag
        (AND-matched), ``None`` on miss (spec #14 D4 — deterministic pick,
        no hidden state)."""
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
        ``match_all=True``. No tags passed = every tagged model. Unknown
        tag names are legal on read — empty result if nothing carries them."""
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


# -- capability derivation ------------------------------------------------------

DERIVED_TAG_NAMES = frozenset(
    {"vision", "tools", "thinking", "embedding", "image_gen", "audio"}
)

_CAPABILITY_KEYS = ("capabilities", "capability", "supports")
_VISION_VALUES = frozenset({"image", "vision"})
_AUDIO_VALUES = frozenset({"audio"})
_IMAGE_GEN_VALUES = frozenset({"image", "image_gen", "image_generation"})
_TOOLS_VALUES = frozenset({"tools", "tool_calling", "function_calling"})
_THINKING_VALUES = frozenset({"thinking", "reasoning"})

# Lemonade ``labels`` vocabulary: hyphenated, engine-specific spellings.
_LABEL_TOOLS_VALUES = frozenset({"tool-calling"})
_LABEL_EMBEDDING_VALUES = frozenset({"embeddings"})
_LABEL_AUDIO_VALUES = frozenset({"audio-generation", "tts", "transcription"})
_LABEL_IMAGE_GEN_VALUES = frozenset({"image", "edit"})
_LABEL_VISION_VALUES = frozenset({"vision"})


def _norm(value: object) -> str:
    """Normalized string form; non-strings normalize to "" (ignored)."""
    return value.strip().lower() if isinstance(value, str) else ""


def _strings(container: object) -> set[str]:
    """Normalized strings from a list/tuple value; anything else is empty."""
    if isinstance(container, (list, tuple)):
        return {_norm(item) for item in container if isinstance(item, str)}
    return set()


def _get(extra: Mapping[str, Any], key: str) -> Any:
    """Case-insensitive key lookup; first normalized match wins."""
    if key in extra:
        return extra[key]
    for k, v in extra.items():
        if _norm(k) == key:
            return v
    return None


def _capability_names(extra: Mapping[str, Any]) -> set[str]:
    """Names a capabilities-style value asserts: list items, or dict keys."""
    names: set[str] = set()
    for key in _CAPABILITY_KEYS:
        value = _get(extra, key)
        if isinstance(value, dict):
            names.update(_norm(k) for k in value if isinstance(k, str))
        elif isinstance(value, (list, tuple)):
            names.update(_norm(item) for item in value if isinstance(item, str))
    return names


def _flag(extra: Mapping[str, Any], *keys: str) -> bool:
    return any(_get(extra, key) is True for key in keys)


def derive_model_tags(model: Mapping[str, Any]) -> frozenset[str]:
    """Canonical tags the model metadata supports (spec #189 vocabulary,
    retargeted in Phase 5 to pi's ``get_available_models`` entries).

    Two layers:

    1. **pi first-class fields** (rpc.md ModelInfo): ``reasoning: true``
       → ``thinking``; ``input`` containing ``image`` → ``vision``,
       ``audio`` → ``audio``.
    2. **raw metadata heuristics** (spec #189 table) run over the whole
       entry — Lemonade-style dialect keys (``labels``, ``capabilities``,
       ``architecture.*``) pass through pi catalogs unchanged when the
       provider carries them.

    Keys are matched case-insensitively. Unrecognized keys and values are
    ignored, never raised on. ``tools`` is deliberately NOT derived from
    pi first-class fields: pi assumes tool support; only explicit
    metadata mints the tag.
    """
    tags: set[str] = set()

    # Layer 1: pi's own vocabulary.
    if model.get("reasoning") is True:
        tags.add("thinking")
    input_mods = _strings(model.get("input"))
    if input_mods & _VISION_VALUES:
        tags.add("vision")
    if input_mods & _AUDIO_VALUES:
        tags.add("audio")

    # Layer 2: the spec #189 heuristics over the full entry.
    extra = model
    arch_raw = _get(extra, "architecture")
    arch = arch_raw if isinstance(arch_raw, Mapping) else {}

    arch_input = _strings(arch.get("input_modalities"))
    output_mods = _strings(arch.get("output_modalities"))
    content_types = _strings(_get(extra, "supported_content_types"))
    modality = _norm(arch.get("modality"))
    out_modality = _norm(arch.get("output_modality"))
    caps = _capability_names(extra)
    labels = _strings(_get(extra, "labels"))

    if (
        arch_input & _VISION_VALUES
        or modality in _VISION_VALUES
        or content_types & _VISION_VALUES
        or caps & _VISION_VALUES
    ):
        tags.add("vision")
    if (
        arch_input & _AUDIO_VALUES
        or modality == "audio"
        or content_types & _AUDIO_VALUES
        or caps & _AUDIO_VALUES
    ):
        tags.add("audio")
    if (
        output_mods & _IMAGE_GEN_VALUES
        or out_modality in _IMAGE_GEN_VALUES
        or caps & _IMAGE_GEN_VALUES
    ):
        tags.add("image_gen")
    if (
        caps & _TOOLS_VALUES
        or _flag(
            extra, "supports_tools", "function_calling", "supports_function_calling"
        )
        or labels & _LABEL_TOOLS_VALUES
    ):
        tags.add("tools")
    if caps & _THINKING_VALUES or _flag(extra, "supports_thinking", "thinking"):
        tags.add("thinking")
    if (
        "embedding" in caps
        or _norm(_get(extra, "object")) == "embedding"
        or _norm(_get(extra, "model_type")) == "embedding"
        or labels & _LABEL_EMBEDDING_VALUES
    ):
        tags.add("embedding")
    if labels & _LABEL_AUDIO_VALUES:
        tags.add("audio")
    if labels & _LABEL_IMAGE_GEN_VALUES:
        tags.add("image_gen")
    if labels & _LABEL_VISION_VALUES:
        tags.add("vision")
    return frozenset(tags)


# -- probe (writes derived tags through the store) ------------------------------

DETECTED_DEF_DESCRIPTION = "auto-detected from engine metadata"


@dataclass(frozen=True)
class ProbeReport:
    """Outcome of one probe pass over a fetched model list."""

    ok: bool
    models_derived: int
    defs_created: tuple[str, ...]
    error: str | None


async def probe_model_tags(
    models: Sequence[Mapping[str, Any]], store: ModelTagStore
) -> ProbeReport:
    """Apply derived tags: create missing defs, union into assignments.

    A model is counted in ``models_derived`` only when the union adds at
    least one tag (idempotent re-probes write nothing). ``ModelTagConfigMissing``
    (no saved config row) is a report, not an exception. Never commits.
    """
    defs_created: list[str] = []
    models_derived = 0
    try:
        for model in models:
            derived = derive_model_tags(model)
            if not derived:
                continue
            for tag in sorted(derived):
                if await store.get_tag_def(tag) is None:
                    await store.create_tag_def(
                        name=tag, description=DETECTED_DEF_DESCRIPTION
                    )
                    defs_created.append(tag)
            existing = await store.tags_for(model_id=str(model.get("id", "")))
            union = set(existing) | derived
            if union != set(existing):
                await store.assign_tags(
                    model_id=str(model.get("id", "")), tags=sorted(union)
                )
                models_derived += 1
    except ModelTagConfigMissing as exc:
        return ProbeReport(
            ok=False,
            models_derived=0,
            defs_created=tuple(defs_created),
            error=str(exc),
        )
    return ProbeReport(
        ok=True,
        models_derived=models_derived,
        defs_created=tuple(defs_created),
        error=None,
    )
