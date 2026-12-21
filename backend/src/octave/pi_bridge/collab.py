"""Collaboration profile -> appended system prompt (session calibration).

Pure: dict in, prompt text out. The composition layer stores the profile
on the session row and passes the rendered text to pi via
``--append-system-prompt`` at spawn, so the agent aims its questions and
explanations at the human actually behind this chat — e.g. a household
member who wants code decisions to "just happen" and design choices
explained as they go.
"""

from __future__ import annotations

#: Experience levels, stored as their id (the API validates against these).
LEVELS: dict[str, str] = {
    "just-do-it": (
        "wants ZERO involvement here. Decide, do it, and report only "
        "one-line results and outcomes. Never ask questions about this "
        "area — including 'which option should I pick?'"
    ),
    "working": (
        "knows the basics. Ask only when the decision is genuinely "
        "theirs (goals, taste, money, irreversible actions); make and "
        "state ordinary professional judgments yourself."
    ),
    "teach-me": (
        "WANTS to learn here. Explain what you're doing and why as you "
        "go, and offer the learning moment — but still act without "
        "waiting for permission."
    ),
    "expert": (
        "knows this area deeply. No hand-holding, no background "
        "explanations, full technical vocabulary."
    ),
}

#: Canonical area ids; `label` is what the human sees in the UI.
AREAS: dict[str, str] = {
    "code": "Code & technical",
    "art": "Art & visuals",
    "design": "Design & UX",
    "security": "Security & privacy",
    "tools": "Tools & setup",
    "other": "Everything else",
}

#: The universal floor, present even when only one area is set: the
#: "don't ask questions that aren't the user's to answer" contract.
_BASELINE = """\
Never ask questions that aren't the user's to answer. Specifically not:
- "Does this approach look good?" / "Want me to also …?" / "Shall I
  proceed?" — if it serves the task, just do it and report afterwards.
- Anything about the internals of your own work: how you implement,
  structure, or order things is yours to decide, not theirs.
Legitimate asks: goals and constraints only they hold, taste decisions,
anything destructive or irreversible, and budget ceilings."""


def build_collab_prompt(profile: object) -> str | None:
    """Render the profile dict for ``--append-system-prompt``.

    ``None``/empty (no area lines at all) -> ``None``: the spawn carries
    no append flag, keeping the default system prompt byte-identical for
    uncalibrated sessions.
    """
    if not isinstance(profile, dict):
        return None
    raw_areas = profile.get("areas")
    areas = raw_areas if isinstance(raw_areas, dict) else {}
    lines: list[str] = []
    for key, level in areas.items():
        text = LEVELS.get(level if isinstance(level, str) else "")
        if text is None:
            continue  # unknown area key or level: skip, never crash a spawn
        label = AREAS.get(key, str(key))
        lines.append(f"- {label}: {text}")
    if not lines:
        return None
    notes = profile.get("notes")
    if isinstance(notes, str) and notes.strip():
        lines.append(f"- The user's own words: {notes.strip()}")
    return (
        "## Collaboration profile (this user, this chat)\n"
        "Calibration — how to work with this specific human. Respect it "
        "over any default eagerness to check in.\n"
        + "\n".join(lines)
        + "\n"
        + _BASELINE
    )
