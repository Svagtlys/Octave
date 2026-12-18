"""Translation golden replay + shaping unit tests (swap P1-6).

Golden half: every recorded pi_conformance fixture is translated to the
client envelope and compared to the committed golden. Protocol drift that
changes what the web UI would see fails here with the exact diff.

Unit half: the single-place knowledge — per-method extension_ui_response
shaping (the Phase-0 silent-falsy gotcha) and output preview truncation.
"""

import json
from pathlib import Path

import pytest

from octave.pi_bridge.translation import (
    OUTPUT_PREVIEW_CHARS,
    shape_ui_request,
    shape_ui_response,
    translate_event,
)
from tests.pi_conformance.contract import fixture_names, load_fixture

GOLDEN_DIR = Path(__file__).parent / "fixtures" / "pi" / "translated"

FIXTURES = fixture_names()
if not FIXTURES:
    pytest.skip("no pi protocol fixtures recorded", allow_module_level=True)


def _golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.golden.jsonl"


@pytest.mark.parametrize("name", FIXTURES)
def test_translation_matches_golden(name: str) -> None:
    golden_path = _golden_path(name)
    assert golden_path.is_file(), (
        f"missing golden {golden_path.name}; regenerate with "
        "`python -m tests.pi_conformance.generate_translations` (and review)"
    )
    records, _meta = load_fixture(name)
    actual = [
        translate_event(ev)
        for ev in records
        if not str(ev.get("type", "")).startswith("_")
    ]
    actual = [t for t in actual if t is not None]
    expected = [
        json.loads(line)
        for line in golden_path.read_text().splitlines()
        if line.strip()
    ]
    assert actual == expected, (
        "translation drifted from golden — if intentional, regenerate and "
        "review; if not, protocol changed under us"
    )


def test_tool_end_carries_details_and_output() -> None:
    out = translate_event(
        {
            "type": "tool_execution_end",
            "toolCallId": "c1",
            "toolName": "show_card",
            "isError": False,
            "result": {
                "content": [{"type": "text", "text": "Card displayed"}],
                "details": {"ui": "octave.card/v1", "title": "T"},
            },
        }
    )
    assert out["t"] == "tool_end"
    assert out["output"] == "Card displayed"
    assert out["outputTruncated"] is False
    assert out["details"] == {"ui": "octave.card/v1", "title": "T"}


def test_output_preview_truncates_with_flag() -> None:
    big = "x" * (OUTPUT_PREVIEW_CHARS + 500)
    out = translate_event(
        {
            "type": "tool_execution_end",
            "toolCallId": "c1",
            "toolName": "bash",
            "isError": False,
            "result": {"content": [{"type": "text", "text": big}]},
        }
    )
    assert len(out["output"]) == OUTPUT_PREVIEW_CHARS
    assert out["outputTruncated"] is True


def test_multiple_text_blocks_concatenated() -> None:
    out = translate_event(
        {
            "type": "tool_execution_end",
            "toolCallId": "c1",
            "toolName": "t",
            "isError": False,
            "result": {
                "content": [
                    {"type": "text", "text": "a"},
                    {"type": "image", "data": "...", "mimeType": "image/png"},
                    {"type": "text", "text": "b"},
                ]
            },
        }
    )
    assert out["output"] == "ab"


def test_text_delta_and_thinking_delta_translate() -> None:
    assert translate_event(
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_delta", "delta": "hi"},
        }
    ) == {"t": "delta", "data": "hi"}
    assert translate_event(
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "thinking_delta", "delta": "hmm"},
        }
    ) == {"t": "thinking", "data": "hmm"}


def test_boundaries_and_lifecycle_are_not_translated() -> None:
    for ev in [
        {"type": "turn_start"},
        {"type": "message_start", "message": {}},
        {"type": "message_end", "message": {"role": "assistant"}},
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "toolcall_start", "id": "x",
                                      "toolName": "y"},
        },
        {"type": "entry_appended", "entry": {}},
    ]:
        assert translate_event(ev) is None


def test_unknown_event_is_dropped_not_raised() -> None:
    assert translate_event({"type": "brand_new_pi_event"}) is None


# -- ui response shaping: the single place pi's per-method knowledge lives ---


def test_confirm_shapes_to_confirmed() -> None:
    assert shape_ui_response("confirm", {"confirmed": True}) == {
        "confirmed": True
    }
    assert shape_ui_response("confirm", {"confirmed": False}) == {
        "confirmed": False
    }


def test_select_and_input_shape_to_value() -> None:
    assert shape_ui_response("select", {"value": "Allow"}) == {"value": "Allow"}
    assert shape_ui_response("input", {"value": "x"}) == {"value": "x"}
    assert shape_ui_response("editor", {"value": "body"}) == {"value": "body"}


def test_cancelled_wins_over_payload() -> None:
    assert shape_ui_response("confirm", {"cancelled": True, "confirmed": True}) == {
        "cancelled": True
    }


def test_confirm_with_value_shape_is_a_hard_error() -> None:
    """Phase-0 gotcha locked in: the old bug sent `value` to a confirm and
    pi resolved it falsy *silently*. Now: refuse to guess."""
    with pytest.raises(ValueError, match="boolean 'confirmed'"):
        shape_ui_response("confirm", {"value": "Allow"})
    with pytest.raises(ValueError, match="string 'value'"):
        shape_ui_response("select", {"confirmed": True})


def test_unknown_method_hard_errors() -> None:
    with pytest.raises(ValueError, match="cannot shape"):
        shape_ui_response("notify", {"value": "x"})


def test_ui_request_dialog_descriptor() -> None:
    dialog = shape_ui_request(
        {
            "type": "extension_ui_request",
            "id": "u1",
            "method": "confirm",
            "title": "T",
            "message": "M",
            "timeout": 5000,
        }
    )
    assert dialog == {
        "method": "confirm",
        "title": "T",
        "message": "M",
        "options": None,
        "timeoutMs": 5000,
    }


def test_fire_and_forget_methods_are_not_dialogs() -> None:
    assert shape_ui_request({"method": "notify"}) is None
    assert shape_ui_request({"method": "setStatus"}) is None


def test_form_spec_input_upgrades_to_form_dialog():
    from octave.pi_bridge.translation import shape_ui_request

    spec = {
        "title": "Coffee order",
        "description": "for tomorrow",
        "fields": [
            {
                "name": "drink",
                "label": "Drink",
                "type": "select",
                "options": ["Latte", "Drip"],
            }
        ],
        "submit_label": "Send",
    }
    ev = {
        "type": "extension_ui_request",
        "method": "input",
        "id": "r1",
        "title": "Coffee order",
        "placeholder": json.dumps({"__octave_form__": spec}),
    }
    dialog = shape_ui_request(ev)
    assert dialog is not None
    assert dialog["method"] == "form"
    assert dialog["form"] == spec
    assert dialog["title"] == "Coffee order"


def test_plain_input_not_upgraded_and_bad_json_survives():
    from octave.pi_bridge.translation import shape_ui_request

    plain = shape_ui_request(
        {"method": "input", "title": "Name?", "placeholder": "{maybe {broken json"}
    )
    assert plain is not None and plain["method"] == "input"

    not_form = shape_ui_request(
        {"method": "input", "placeholder": json.dumps({"other": 1})}
    )
    assert not_form is not None and not_form["method"] == "input"


def test_form_response_shapes_as_input_value():
    from octave.pi_bridge.translation import shape_ui_response

    # the runtime recorded pi's RAW method ("input") — form answers ride
    # the input contract: one JSON string.
    shaped = shape_ui_response("input", {"value": '{"drink":"Latte"}'})
    assert shaped == {"value": '{"drink":"Latte"}'}
