"""Heuristic capability derivation from engine metadata (issue #189).

Pure module: no I/O, no session, deterministic. ``derive_model_tags`` reads
the raw dialect keys the adapter parked in ``ModelInfo.extra`` and maps them
to the canonical derived-tag vocabulary (spec #189 §2):

| Metadata key(s)                              | Value test                | Tag        |
|----------------------------------------------|---------------------------|------------|
| architecture.input_modalities (list),        | contains image / vision   | vision     |
| architecture.modality (str),                 | equals image / vision     |            |
| supported_content_types (list)               |                           |            |
| same modality keys                           | contains / equals audio   | audio      |
| architecture.output_modalities (list),       | contains image /          | image_gen  |
| architecture.output_modality (str),          | image_gen / image_        |            |
| capabilities                                 | generation                |            |
| capabilities, supports_tools /               | contains tools /          | tools      |
| function_calling / supports_function_calling | tool_calling /            |            |
| (boolean true)                               | function_calling, or true |            |
| capabilities, supports_thinking / thinking   | contains thinking /       | thinking   |
| (boolean true)                               | reasoning, or true        |            |
| capabilities, object / model_type            | contains embedding,       | embedding  |
|                                              | or equals embedding       |            |

Keys are matched case-insensitively. Unrecognized keys and values are
ignored, never raised on. Model-name heuristics are out of scope (false
positives on finetune slugs).
"""

from __future__ import annotations

from typing import Any

from octave.inference.types import ModelInfo

__all__ = ["DERIVED_TAG_NAMES", "derive_model_tags"]

DERIVED_TAG_NAMES = frozenset(
    {"vision", "tools", "thinking", "embedding", "image_gen", "audio"}
)

_CAPABILITY_KEYS = ("capabilities", "capability", "supports")
_VISION_VALUES = frozenset({"image", "vision"})
_AUDIO_VALUES = frozenset({"audio"})
_IMAGE_GEN_VALUES = frozenset({"image", "image_gen", "image_generation"})
_TOOLS_VALUES = frozenset({"tools", "tool_calling", "function_calling"})
_THINKING_VALUES = frozenset({"thinking", "reasoning"})


def _norm(value: object) -> str:
    """Normalized string form; non-strings normalize to "" (ignored)."""
    return value.strip().lower() if isinstance(value, str) else ""


def _strings(container: object) -> set[str]:
    """Normalized strings from a list/tuple value; anything else is empty."""
    if isinstance(container, (list, tuple)):
        return {_norm(item) for item in container if isinstance(item, str)}
    return set()


def _get(extra: dict[str, Any], key: str) -> Any:
    """Case-insensitive key lookup; first normalized match wins."""
    if key in extra:
        return extra[key]
    for k, v in extra.items():
        if _norm(k) == key:
            return v
    return None


def _capability_names(extra: dict[str, Any]) -> set[str]:
    """Names a capabilities-style value asserts: list items, or dict keys."""
    names: set[str] = set()
    for key in _CAPABILITY_KEYS:
        value = _get(extra, key)
        if isinstance(value, dict):
            names.update(_norm(k) for k in value if isinstance(k, str))
        elif isinstance(value, (list, tuple)):
            names.update(_norm(item) for item in value if isinstance(item, str))
    return names


def _flag(extra: dict[str, Any], *keys: str) -> bool:
    return any(_get(extra, key) is True for key in keys)


def derive_model_tags(model: ModelInfo) -> frozenset[str]:
    """Canonical tags the engine metadata supports (see module docstring)."""
    extra = model.extra if isinstance(model.extra, dict) else {}
    arch = extra.get("architecture")
    arch = arch if isinstance(arch, dict) else {}

    input_mods = _strings(arch.get("input_modalities"))
    output_mods = _strings(arch.get("output_modalities"))
    content_types = _strings(_get(extra, "supported_content_types"))
    modality = _norm(arch.get("modality"))
    out_modality = _norm(arch.get("output_modality"))
    caps = _capability_names(extra)

    tags: set[str] = set()
    if (
        input_mods & _VISION_VALUES
        or modality in _VISION_VALUES
        or content_types & _VISION_VALUES
        or caps & _VISION_VALUES
    ):
        tags.add("vision")
    if (
        input_mods & _AUDIO_VALUES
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
    if caps & _TOOLS_VALUES or _flag(
        extra, "supports_tools", "function_calling", "supports_function_calling"
    ):
        tags.add("tools")
    if caps & _THINKING_VALUES or _flag(extra, "supports_thinking", "thinking"):
        tags.add("thinking")
    if (
        "embedding" in caps
        or _norm(_get(extra, "object")) == "embedding"
        or _norm(_get(extra, "model_type")) == "embedding"
    ):
        tags.add("embedding")
    return frozenset(tags)
