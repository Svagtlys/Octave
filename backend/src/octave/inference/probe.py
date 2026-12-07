"""Capability probe (issue #189): derive model tags from engine metadata.

Mirrors ``octave/mcp/probe.py`` — reports outcomes as data, never raises.
Takes the ALREADY-FETCHED model list (spec D7): it never calls the engine.
Writes through ``ModelTagStore`` (def auto-create, additive union — spec
D1/D2) and never commits: routes own transactions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from octave.inference.capabilities import derive_model_tags
from octave.inference.errors import ModelTagConfigMissing
from octave.inference.tagging import ModelTagStore
from octave.inference.types import ModelInfo

__all__ = ["DETECTED_DEF_DESCRIPTION", "ProbeReport", "probe_model_tags"]

DETECTED_DEF_DESCRIPTION = "auto-detected from engine metadata"


@dataclass(frozen=True)
class ProbeReport:
    """Outcome of one probe pass over a fetched model list."""

    ok: bool
    models_derived: int
    defs_created: tuple[str, ...]
    error: str | None


async def probe_model_tags(
    models: Sequence[ModelInfo], store: ModelTagStore
) -> ProbeReport:
    """Apply derived tags: create missing defs, union into assignments.

    A model is counted in ``models_derived`` only when the union adds at
    least one tag (idempotent re-probes write nothing). ``ModelTagConfigMissing``
    (no saved config row) is a report, not an exception.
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
            existing = await store.tags_for(model_id=model.id)
            union = set(existing) | derived
            if union != set(existing):
                await store.assign_tags(model_id=model.id, tags=sorted(union))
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
