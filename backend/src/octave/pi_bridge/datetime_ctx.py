"""F — date/time context injection (docs/TODO.md F).

The model otherwise has no idea what day it is. When an agent has
``assignments.inject_datetime`` on, every user-role prompt forwarded to
pi carries a compact stamp line:

    [ctx: 2027-01-05 Mon 15:04 America/Los_Angeles]
    <user text>

Rules (from the ticket):
- the stamp goes on the WIRE only — Octave's durable transcript stores
  the user's raw text (``record_user_message`` runs with clean text);
- pi's own JSONL does persist the stamped form, so anything that reads
  those files back (memory ingest) strips it again;
- the zone is ALWAYS labeled — an unmarked local time is a fresh
  ambiguity, not an answer.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_STAMP_RE = re.compile(r"^\[ctx: \d{4}-\d{2}-\d{2} \w{3} \d{2}:\d{2}[^\]]*\]\n?")


def resolve_tz_name(user_tz: str | None) -> str:
    """User preference → server TZ env → UTC. Always a usable zone name."""
    for candidate in (user_tz, os.environ.get("TZ")):
        if not candidate:
            continue
        try:
            ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
        return candidate
    return "UTC"


def format_stamp(user_tz: str | None, now: datetime | None = None) -> str:
    tz_name = resolve_tz_name(user_tz)
    moment = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(tz_name))
    return f"[ctx: {moment:%Y-%m-%d %a %H:%M} {tz_name}]"


def strip_stamp(text: str) -> str:
    """Remove a leading injection stamp (pi JSONL echo / memory-ingest side)."""
    return _STAMP_RE.sub("", text, count=1)
