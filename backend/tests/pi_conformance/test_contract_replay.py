"""Replay recorded pi protocol fixtures through the structural contract.

CI-runnable without pi or inference (P1-2). If no fixtures are committed
(e.g. before the first recording), every test skips rather than fails —
`tests/pi_conformance/record.py` produces them; the recording review is
manual, the conformance check is not.
"""

import pytest

from .contract import (
    fixture_names,
    load_fixture,
    validate_lifecycle,
    validate_stream,
)

FIXTURES = fixture_names()

if not FIXTURES:
    pytest.skip(
        "no pi protocol fixtures recorded; run "
        "`python -m tests.pi_conformance.record` (needs live pi)",
        allow_module_level=True,
    )


@pytest.mark.parametrize("name", FIXTURES)
def test_meta_records_pinned_pi(name: str) -> None:
    _records, meta = load_fixture(name)
    assert meta.get("pi_version"), "fixture meta must record pi version"
    assert meta.get("recorded_at")


@pytest.mark.parametrize("name", FIXTURES)
def test_stream_conforms_to_protocol_shape(name: str) -> None:
    records, _meta = load_fixture(name)
    problems = validate_stream(records)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("name", FIXTURES)
def test_stream_lifecycle_brackets(name: str) -> None:
    records, _meta = load_fixture(name)
    problems = validate_lifecycle(records)
    assert not problems, "\n".join(problems)


def test_tool_roundtrip_fixture_carries_structured_details() -> None:
    """The core swap assumption: tool `details` survive the wire intact."""
    if "tool_roundtrip" not in FIXTURES:
        pytest.skip("tool_roundtrip fixture not recorded")
    records, _ = load_fixture("tool_roundtrip")
    ends = [
        r
        for r in records
        if r.get("type") == "tool_execution_end" and not r.get("isError")
    ]
    assert ends, "no successful tool_execution_end in fixture"
    assert any(
        (r.get("result") or {}).get("details") for r in ends
    ), "no tool result carried structured `details`"


def test_extension_ui_fixture_exercises_request_round_trip() -> None:
    if "extension_ui" not in FIXTURES:
        pytest.skip("extension_ui fixture not recorded")
    records, _ = load_fixture("extension_ui")
    reqs = [r for r in records if r.get("type") == "extension_ui_request"]
    assert reqs, "no extension_ui_request recorded"
    assert "_recorder_ui_timeout" not in [r.get("type") for r in records]
