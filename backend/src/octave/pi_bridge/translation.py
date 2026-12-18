"""pi event vocabulary -> Octave WS v2 envelope (swap P1-6 / ADR 0004).

ONE module owns both directions of protocol-shape knowledge:

- :func:`translate_event` maps pi session events to the Octave envelope
  (``{"t": ...}``) the web UI consumes; unknown pi events are dropped with
  a debug log (``tests/pi_conformance`` keeps the vocabulary current, so a
  new pi event that matters arrives here as a TODO, never silently).
- :func:`shape_ui_request` maps an ``extension_ui_request`` to the web
  dialog descriptor, and :func:`shape_ui_response` maps the user's answer
  BACK to pi's per-method field shape — the Phase-0 gotcha (``confirm``
  wants ``confirmed``, not ``value``, and a wrong shape resolves falsy
  *silently*) can only be wrong in exactly one place, here.

UI decisions (2026-12-17): tool-call args and output ALWAYS cross the
wire; the client renders them collapsed with an expand affordance (wire
faithful, UI quiet). Thinking deltas are always emitted; per-user thinking
visibility is a client/hub preference, not translation policy. Text output
extraction truncates at ``OUTPUT_PREVIEW_CHARS`` with an explicit
``outputTruncated`` flag so "collapsed" never means "lost without saying".

Envelope (``t`` = tag):

- ``delta`` {data}                  assistant text stream
- ``thinking`` {data}               thinking stream
- ``tool_start`` {callId, name, args}
- ``tool_update`` {callId, name, output, outputTruncated}
- ``tool_end`` {callId, name, isError, output, outputTruncated, details}
- ``settled`` {}                    turn complete, pi idle (authoritative)
- ``queue`` {steering, followUp}    pending-message state (full queues)
- ``compaction`` {phase, reason?, tokensBefore?, estimatedTokensAfter?}
- ``retry`` {kind, phase, attempt?, maxAttempts?, delayMs?, error?}
  (kind: ``assistant`` | ``summarization``)
- ``ui_request`` {id, dialog: {...}} extension interaction for the web UI

Everything else (message_start/end, turn_*, agent_*, entry_appended,
bash_execution_update) is not translated: the client assembles from deltas
and ``settled``; lifecycle is tracked by the hub's own state.
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)

#: Text kept from tool results/output previews in the envelope. Beyond this
#: the client shows "…truncated" — full output stays in the pi transcript.
OUTPUT_PREVIEW_CHARS = 8000

#: extension_ui_request methods the web UI can present.
DIALOG_METHODS = frozenset({"select", "confirm", "input", "editor"})

_KNOWN_UNMAPPED = frozenset(
    {
        "agent_start",
        "agent_end",
        "turn_start",
        "turn_end",
        "message_start",
        "message_end",
        "entry_appended",
        "bash_execution_update",
    }
)


def translate_event(ev: dict[str, Any]) -> dict[str, Any] | None:
    """One pi event -> zero or one Octave envelope records."""
    typ = ev.get("type")
    if not isinstance(typ, str):
        return None

    if typ == "message_update":
        return _translate_message_update(ev)
    if typ == "tool_execution_start":
        return {
            "t": "tool_start",
            "callId": ev.get("toolCallId"),
            "name": ev.get("toolName"),
            "args": ev.get("args"),
        }
    if typ == "tool_execution_update":
        text, truncated = _result_preview(ev.get("partialResult"))
        return {
            "t": "tool_update",
            "callId": ev.get("toolCallId"),
            "name": ev.get("toolName"),
            "output": text,
            "outputTruncated": truncated,
        }
    if typ == "tool_execution_end":
        result = ev.get("result") or {}
        text, truncated = _result_preview(result)
        return {
            "t": "tool_end",
            "callId": ev.get("toolCallId"),
            "name": ev.get("toolName"),
            "isError": bool(ev.get("isError")),
            "output": text,
            "outputTruncated": truncated,
            # Structured card payload (ADR: never sent to the model, always
            # delivered to the renderer). None = generic collapsed card.
            "details": result.get("details"),
        }
    if typ == "agent_settled":
        return {"t": "settled"}
    if typ == "queue_update":
        return {
            "t": "queue",
            "steering": ev.get("steering"),
            "followUp": ev.get("followUp"),
        }
    if typ == "compaction_start":
        return {"t": "compaction", "phase": "start", "reason": ev.get("reason")}
    if typ == "compaction_end":
        result = ev.get("result") or {}
        return {
            "t": "compaction",
            "phase": "end",
            "reason": ev.get("reason"),
            "tokensBefore": result.get("tokensBefore"),
            "estimatedTokensAfter": result.get("estimatedTokensAfter"),
        }
    if typ == "auto_retry_start":
        return {
            "t": "retry",
            "kind": "assistant",
            "phase": "scheduled",
            "attempt": ev.get("attempt"),
            "maxAttempts": ev.get("maxAttempts"),
            "delayMs": ev.get("delayMs"),
            "error": ev.get("errorMessage"),
        }
    if typ == "auto_retry_end":
        return {
            "t": "retry",
            "kind": "assistant",
            "phase": "ended",
            "success": ev.get("success"),
            "attempt": ev.get("attempt"),
            "error": ev.get("finalError"),
        }
    if typ == "summarization_retry_scheduled":
        return {
            "t": "retry",
            "kind": "summarization",
            "phase": "scheduled",
            "attempt": ev.get("attempt"),
            "maxAttempts": ev.get("maxAttempts"),
            "delayMs": ev.get("delayMs"),
            "error": ev.get("errorMessage"),
        }
    if typ == "summarization_retry_attempt_start":
        return {"t": "retry", "kind": "summarization", "phase": "attempt"}
    if typ == "summarization_retry_finished":
        return {"t": "retry", "kind": "summarization", "phase": "ended"}
    if typ == "extension_ui_request":
        dialog = shape_ui_request(ev)
        if dialog is None:
            return None
        return {"t": "ui_request", "id": ev.get("id"), "dialog": dialog}

    if typ in _KNOWN_UNMAPPED:
        return None
    log.debug("pi event not translated (unknown to hub v2): %s", typ)
    return None


def _translate_message_update(ev: dict[str, Any]) -> dict[str, Any] | None:
    amev = ev.get("assistantMessageEvent") or {}
    sub = amev.get("type")
    if sub == "text_delta":
        return {"t": "delta", "data": amev.get("delta", "")}
    if sub == "thinking_delta":
        return {"t": "thinking", "data": amev.get("delta", "")}
    # start/end boundaries and toolcall_* streams: the client assembles
    # text by tag and tool lifecycle comes from tool_execution_*.
    return None


def _result_preview(result: Any) -> tuple[str, bool]:
    """Concatenate text content blocks; truncate with an honest flag."""
    if not isinstance(result, dict):
        return "", False
    blocks = result.get("content")
    if not isinstance(blocks, list):
        return "", False
    parts: list[str] = []
    total = 0
    truncated = False
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = str(block.get("text", ""))
        if total + len(text) > OUTPUT_PREVIEW_CHARS:
            parts.append(text[: max(0, OUTPUT_PREVIEW_CHARS - total)])
            truncated = True
            break
        parts.append(text)
        total += len(text)
    return "".join(parts), truncated


# -- extension UI: request -> web dialog, answer -> pi fields ---------------


#: Octave's show_form extension smuggles its spec inside ui.input's
#: placeholder as {"__octave_form__": {...}}; recognized here, upgraded
#: to method "form" for the web client (docs: octave-ui-tools.ts).
FORM_MARKER = "__octave_form__"


def _form_spec(ev: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("placeholder", "message"):
        raw = ev.get(key)
        if not isinstance(raw, str) or not raw.startswith("{"):
            continue
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get(FORM_MARKER), dict):
            return parsed[FORM_MARKER]
    return None


def shape_ui_request(ev: dict[str, Any]) -> dict[str, Any] | None:
    """``extension_ui_request`` -> web dialog descriptor (or None)."""
    method = ev.get("method")
    if method not in DIALOG_METHODS:
        # notify/setStatus/setWidget/... are fire-and-forget presentation;
        # the hub handles those separately (status bar), not as dialogs.
        log.debug("extension_ui_request not a dialog: %r", method)
        return None
    if method == "input":
        spec = _form_spec(ev)
        if spec is not None:
            return {
                "method": "form",
                "title": spec.get("title") or ev.get("title"),
                "message": spec.get("description"),
                "form": spec,
                "timeoutMs": ev.get("timeout"),
            }
    return {
        "method": method,
        "title": ev.get("title"),
        "message": ev.get("message") or ev.get("placeholder"),
        "options": ev.get("options"),
        "timeoutMs": ev.get("timeout"),
    }


def shape_ui_response(method: str, answer: dict[str, Any]) -> dict[str, Any]:
    """Web answer -> pi ``extension_ui_response`` fields (per-method!).

    ``answer`` comes off the wire as ``{"confirmed": bool}`` |
    ``{"value": str}`` | ``{"cancelled": true}`` — the client picks the key
    by dialog method. This function is the ONLY place allowed to know pi's
    per-method expectation: ``confirm`` -> ``confirmed`` (bool),
    ``select``/``input``/``editor`` -> ``value`` (str). Wrong shapes
    resolve falsy silently (Phase-0 finding), so an unmapped method is a
    hard error, never a guess.
    """
    if answer.get("cancelled"):
        return {"cancelled": True}
    if method == "confirm":
        confirmed = answer.get("confirmed")
        if not isinstance(confirmed, bool):
            raise ValueError("confirm answer requires boolean 'confirmed'")
        return {"confirmed": confirmed}
    if method in ("select", "input", "editor"):
        value = answer.get("value")
        if not isinstance(value, str):
            raise ValueError(f"{method} answer requires string 'value'")
        return {"value": value}
    raise ValueError(f"cannot shape ui response for method {method!r}")
