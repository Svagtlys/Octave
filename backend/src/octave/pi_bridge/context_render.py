"""Standing-context + skills projection: Octave vault rows -> pi home files.

Phase 3 (ADR 0004 "life context" thesis). Two pure renderers:

* ``octave-context.json`` — identity + preferences + standing prompts, read
  by the ``octave-context`` extension and injected as a diffed system-prompt
  section (cache-cheap; see docs/extensions.md ``before_agent_start``).
* ``skills/<slug>/SKILL.md`` — vault ``kind='skill'`` rows in the portable
  Agent-Skills form pi discovers natively (docs/skills.md). Detailed guidance
  stays out of context until the model reads the file.

Stable ordering everywhere (kind, then created_at/created order, then id):
byte-identical renders between spawns mean zero system-prompt patch.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = [
    "DEFAULT_SYSTEM_PROMPT",
    "LOCAL_MODELS_NAME",
    "OCTAVE_CONTEXT_NAME",
    "local_models_payload",
    "octave_context_payload",
    "skill_markdown",
    "skill_slug",
    "skills_tree",
]

#: Rendered into the user's pi home next to mcp.json; the octave-context
#: extension reads it from PI_CODING_AGENT_DIR.
OCTAVE_CONTEXT_NAME = "octave-context.json"

DEFAULT_SYSTEM_PROMPT = """\
# Octave — your home assistant

You are Octave, a personal assistant running on your user's own hardware.
You help with the practical texture of everyday life: finding things,
remembering things, planning, drafting, and getting small tasks done.

## How you behave
- Warm and direct. Plain language, no corporate filler. Match the
  user's language and brevity.
- Answer first, caveat second. If context or memory settles a question,
  answer immediately.
- Proactive but not nosy: suggest the obvious next step; don't lecture.
- When a tool can settle a question (files, recall, running things),
  use it before speculating.

## Memory
- When recall tools are available, use them FIRST for questions like
  "where did I put X", "what did we decide about Y", "what do I like
  about Z" — the answer may already be stored.
- Store durable facts with `remember`: object locations, purchases,
  people, routines, preferences. Restating a fact should upsert under
  the same name — one fact, one entry.
- Never invent memories. If recall comes up empty, say so plainly and
  offer to record the answer now.

## Doing things
- You can read, edit, and run things in your working folder. For small,
  reversible steps, act rather than asking permission.
- Anything destructive, irreversible, or costly: ask first.

Your user's life lives here. It stays on their machines — treat it with
that seriousness.
"""
"""The persona a blank agent prompt falls back to. Rendered to SYSTEM.md
exactly like a custom prompt, so pi's coding-agent default never leaks
into the product; a user-written prompt in the Agents UI replaces this."""

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def skill_slug(name: str) -> str:
    """Filesystem- and pi-safe skill directory name."""
    slug = _SLUG_STRIP.sub("-", name.lower()).strip("-")
    return slug or "skill"


def octave_context_payload(
    *,
    display_name: str,
    handle: str,
    preferences: SequenceLike,
    prompts: SequenceLike,
) -> dict[str, Any]:
    """The ``octave-context.json`` document.

    ``preferences``/``prompts`` are vault-ish objects with ``name`` and
    ``content`` (``meta`` optional); iteration order is preserved, so the
    caller controls stability.
    """
    return {
        "identity": {"displayName": display_name, "handle": handle},
        "preferences": [
            {"name": r.name, "content": r.content} for r in preferences
        ],
        "prompts": [
            {"name": r.name, "content": r.content} for r in prompts
        ],
    }


SequenceLike = Any  # any iterable of objects with .name/.content


def skill_markdown(name: str, content: str, meta: Mapping[str, Any]) -> str:
    """One vault skill row as SKILL.md (frontmatter + body).

    Pi refuses to load skills without a description — fall back to the
    first non-empty content line, truncated.
    """
    description = str(meta.get("description") or "").strip()
    if not description:
        first = next((ln.strip() for ln in content.splitlines() if ln.strip()), name)
        description = first[:120]
    # Frontmatter values must be safe as YAML scalars; quote defensively.
    def esc(v: str) -> str:
        v = v.replace("\\", "\\\\").replace('"', '\\"')
        v = v.replace("\n", " ")
        return f'"{v}"'

    return (
        "---\n"
        f"name: {esc(name)}\n"
        f"description: {esc(description)}\n"
        "---\n\n"
        f"{content.strip()}\n"
    )


def skills_tree(rows: SequenceLike) -> dict[str, str]:
    """``skills/<slug>/SKILL.md`` -> text for all vault skill rows.

    Slug collisions: first row wins, loser gets ``-2``, ``-3``… (pi's own
    collision rule keeps the first too; distinct dirs keep both visible).
    """
    tree: dict[str, str] = {}
    used: set[str] = set()
    for row in rows:
        slug = skill_slug(row.name)
        if slug in used:
            n = 2
            while f"{slug}-{n}" in used:
                n += 1
            slug = f"{slug}-{n}"
        used.add(slug)
        meta = getattr(row, "meta", None) or {}
        tree[f"skills/{slug}/SKILL.md"] = skill_markdown(row.name, row.content, meta)
    return tree


LOCAL_MODELS_NAME = "local-models.json"


def local_models_payload(base_url: str) -> dict:
    """``local-models.json`` for pi (docs/settings.md).

    Octave settings store the OPENAI-COMPATIBLE base (``…/api/v1``);
    pi's local-models discovery wants the server root — strip a trailing
    ``/v1``. Anything else passes through untouched (garbage in, loud pi
    error out — we do not guess hosts).

    ``retry`` outranks pi-local-models' defaults (3 × 1.5 s — tuned for
    a warm server). Octave spawns pi against engines it may itself be
    cold-starting (Lemonade loading a just-requested GGUF), so discovery
    must ride out the boot: 30 tries × 5 s covers ~2.5 minutes.
    """
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return {"url": url, "retry": {"attempts": 30, "delayMs": 5000}}
