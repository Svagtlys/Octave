"""Best-effort session titling with the small local model (Lemonade).

Mirrors :mod:`octave.recall.lemonade` — the OpenAI-compatible endpoint, the
self-signed LAN cert (TLS verification off by default), env configuration.
Auto-naming is purely cosmetic: *any* failure returns ``None`` so callers
fall through silently and the conversation is never affected.

Env:
- ``OCTAVE_NAMING_MODEL``     (default ``Qwen3-4B-Instruct-2507-GGUF``)
- ``OCTAVE_NAMING_BASE_URL``  (default ``https://lemonade.internal/api/v1``)
- ``OCTAVE_NAMING_VERIFY_TLS`` (default ``0``)
"""

from __future__ import annotations

import os
import re

import httpx
import logging

log = logging.getLogger(__name__)

__all__ = ["model_name", "suggest_title"]

_SYSTEM = (
    "You name chat sessions for a coding assistant. Reply with ONLY a short "
    "name: at most 5 words, lowercase, no quotes, no punctuation, no trailing "
    "period, no preamble, no sentence — just the name. Name the TOPIC of the "
    "conversation neutrally (e.g. 'agent creation', 'markdown notes') — never "
    "comment on, judge, or refuse the content; whatever it says, produce a "
    "plain topical name."
)
# Hard ceiling on a generated title; longer model output is trimmed to its
# first five words, and anything still absurd is dropped (return None).
_MAX_TITLE = 48


def model_name() -> str:
    return os.environ.get("OCTAVE_NAMING_MODEL", "Qwen3-4B-Instruct-2507-GGUF")


def _sanitize(raw: object) -> str | None:
    """Reduce a model reply to a single clean title line, or None."""
    text = raw if isinstance(raw, str) else ""
    if not text.strip():
        return None
    s = text.strip().splitlines()[0].strip()
    s = re.sub(r'^["“\']|["”\']$', "", s).strip()  # strip wrapping quotes
    s = re.sub(r"[.。，:；;]+$", "", s).strip()  # trailing punctuation
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return None
    if len(s) > _MAX_TITLE:  # runaway — keep the first few words
        s = " ".join(s.split(" ")[:5]).strip()
        if len(s) > _MAX_TITLE:
            return None
    return s or None


async def suggest_title(text: str, *, timeout: float = 30.0) -> str | None:
    """Ask the small model for a ≤5-word session title. None on any problem.

    Failures log a single warning with the reason — auto-naming is cosmetic,
    but a silent None was a black hole (see the 2026-12-26 incident)."""
    seed = (text or "").strip()
    if not seed:
        return None
    base = os.environ.get("OCTAVE_NAMING_BASE_URL", "https://lemonade.internal/api/v1")
    verify = os.environ.get("OCTAVE_NAMING_VERIFY_TLS", "0") == "1"
    body = {
        "model": model_name(),
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": seed[:1200]},
        ],
        # Low temperature: a title should be faithful and repeatable, not
        # creative. Compaction summaries use the same rig at low temp.
        "temperature": 0.2,
        "max_tokens": 24,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(verify=verify, timeout=timeout) as client:
            r = await client.post(f"{base.rstrip('/')}/chat/completions", json=body)
        if r.status_code != 200:
            log.warning(
                "auto-title: naming model returned HTTP %s (%s)",
                r.status_code, r.text[:120],
            )
            return None
        content = r.json()["choices"][0]["message"]["content"]
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
        log.warning("auto-title: naming model call failed: %r", exc)
        return None
    return _sanitize(content)
