"""Structural contract for recorded pi RPC event fixtures (ADR 0004 / P1-2).

The protocol surface Octave depends on, encoded as shape assertions — NOT
byte goldens: model prose varies per recording, the *protocol shape* must
not. CI replays every committed fixture through ``validate_stream``; an
upgrade to pi that renames an event, drops a field, or reorders a lifecycle
fails here with an exact complaint.

Synthetic record types (``_recorder_*``, ``_command_data``,
``_expected_error``) are the recorder's own additions and validated per se.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent.parent / "fixtures" / "pi"

#: Event types Octave translates or must at least tolerate knowingly.
#: Unknown types are a hard contract failure (they'd be silently dropped
#: by the hub — exactly the drift we want caught).
KNOWN_EVENTS = {
    "agent_start",
    "agent_end",
    "agent_settled",
    "turn_start",
    "turn_end",
    "message_start",
    "message_update",
    "message_end",
    "tool_execution_start",
    "tool_execution_update",
    "tool_execution_end",
    "queue_update",
    "entry_appended",
    "compaction_start",
    "compaction_end",
    "extension_ui_request",
}

#: Which assistantMessageEvent subtypes we translate (json.md streaming).
KNOWN_ASSISTANT_EVENTS = {
    "start",
    "text_start",
    "text_delta",
    "text_end",
    "thinking_start",
    "thinking_delta",
    "thinking_end",
    "toolcall_start",
    "toolcall_delta",
    "toolcall_end",
    "done",
    "error",
}

#: Required fields per event (subset of docs — the ones hub v2 reads).
REQUIRED: dict[str, tuple[str, ...]] = {
    "message_update": ("assistantMessageEvent",),
    "tool_execution_start": ("toolCallId", "toolName", "args"),
    "tool_execution_update": ("toolCallId", "toolName", "args"),
    "tool_execution_end": ("toolCallId", "toolName", "result", "isError"),
    "message_end": ("message",),
    "message_start": ("message",),
    "extension_ui_request": ("id", "method"),
    "queue_update": ("steering", "followUp"),
}

UI_METHODS = {"select", "confirm", "input", "editor", "notify", "setStatus",
              "setWidget", "setTitle", "set_editor_text"}


def load_fixture(name: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records = [
        json.loads(line)
        for line in (FIXTURES / f"{name}.jsonl").read_text().splitlines()
        if line.strip()
    ]
    meta = json.loads((FIXTURES / f"{name}.meta.json").read_text())
    return records, meta


def fixture_names() -> list[str]:
    return sorted(p.stem for p in FIXTURES.glob("*.jsonl"))


def validate_stream(records: list[dict[str, Any]]) -> list[str]:
    """Return a list of contract violations ([] == conformant)."""
    problems: list[str] = []
    if not records:
        return ["empty stream"]

    for i, rec in enumerate(records):
        where = f"record {i}"
        typ = rec.get("type")
        if not isinstance(typ, str):
            problems.append(f"{where}: missing string 'type'")
            continue

        if typ.startswith("_"):  # recorder-synthetic
            if typ in ("_command_data",):
                if "command" not in rec or "data" not in rec:
                    problems.append(f"{where}: _command_data lacks command/data")
                if not isinstance(rec.get("data"), dict):
                    problems.append(f"{where}: _command_data.data not an object")
            continue

        if typ not in KNOWN_EVENTS:
            problems.append(f"{where}: unknown event type {typ!r}")
            continue

        for field in REQUIRED.get(typ, ()):
            if field not in rec:
                problems.append(f"{where} ({typ}): missing field {field!r}")

        if typ == "message_update":
            amev = rec.get("assistantMessageEvent") or {}
            sub = amev.get("type")
            if sub not in KNOWN_ASSISTANT_EVENTS:
                problems.append(
                    f"{where}: unknown assistantMessageEvent type {sub!r}"
                )
            if sub in ("text_delta", "thinking_delta") and not isinstance(
                amev.get("delta"), str
            ):
                problems.append(f"{where}: {sub} without string 'delta'")
            if sub == "toolcall_start":
                for f in ("id", "toolName"):
                    if f not in amev:
                        problems.append(
                            f"{where}: toolcall_start missing {f!r}"
                        )

        if typ == "message_end":
            msg = rec.get("message") or {}
            role = msg.get("role")
            if role not in ("user", "assistant", "toolResult", "system",
                            "bashExecution", "custom", "branchSummary",
                            "compactionSummary"):
                problems.append(f"{where}: unexpected message.role {role!r}")
            if role == "assistant":
                if "stopReason" not in msg:
                    problems.append(
                        f"{where}: assistant message_end without stopReason"
                    )
                if "usage" not in msg:
                    problems.append(f"{where}: assistant message_end without usage")

        if typ == "tool_execution_end":
            result = rec.get("result")
            if not isinstance(result, dict) or "content" not in result:
                problems.append(
                    f"{where}: result must be an object with 'content'"
                )

        if typ == "extension_ui_request":
            if rec.get("method") not in UI_METHODS:
                problems.append(
                    f"{where}: unknown ui method {rec.get('method')!r}"
                )

    # Lifecycle invariants (lax direction, strict endpoints):
    types = [r.get("type") for r in records]
    if "agent_start" in types and types.index("agent_start") > next(
        (i for i, t in enumerate(types) if t.startswith("message_")), 0
    ):
        problems.append("agent_start appeared after message activity")
    return problems


def validate_lifecycle(records: list[dict[str, Any]]) -> list[str]:
    """Turn bracketing + settle — the assumptions the hub's state machine
    makes about a normal completed run."""
    problems: list[str] = []
    types = [r.get("type") for r in records if not str(r.get("type")).startswith("_")]
    depth = 0
    for i, t in enumerate(types):
        if t in ("turn_start", "message_start", "tool_execution_start"):
            depth += 1
        elif t in ("turn_end", "message_end", "tool_execution_end"):
            depth -= 1
            if depth < 0:
                problems.append(f"record {i}: unmatched {t}")
                depth = 0
    if depth:
        problems.append(f"stream ended with {depth} open construct(s)")
    if types and types[-1] != "agent_settled" and "_recorder_timeout" not in types:
        problems.append(f"stream ended with {types[-1]!r}, expected agent_settled")
    return problems
