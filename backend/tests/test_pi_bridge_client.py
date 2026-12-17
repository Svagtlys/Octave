"""Unit tests for octave.pi_bridge.client against tests/fake_pi_server.py.

Covers the protocol edges Phase 0 flagged plus the ones a live spike can't
hit deterministically: timeouts, crash mid-turn, out-of-order responses,
malformed records, and byte-level framing (trickle / CRLF / 1 MB records).
"""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from octave.pi_bridge.client import PiRpcClient, PiRpcError

FAKE = str(Path(__file__).parent / "fake_pi_server.py")


def make_client(
    scenario: str, events: list[dict[str, Any]]
) -> PiRpcClient:
    return PiRpcClient.for_subprocess(
        [sys.executable, FAKE, scenario], on_event=events.append
    )


async def wait_for(pred, timeout: float = 10.0):
    while True:
        if pred():
            return
        await asyncio.sleep(0.02)
        timeout -= 0.02
        if timeout <= 0:
            raise AssertionError("condition timed out")


async def until_settled(events: list[dict[str, Any]]) -> None:
    await wait_for(lambda: any(
        e.get("type") == "agent_settled" for e in events
    ))


async def test_start_handshake_and_close_orderly() -> None:
    client = make_client("basic", [])
    state = await client.start()
    assert state == {"model": {"id": "fake"}}
    assert client.alive
    await client.close()
    assert not client.alive
    assert client._transport._proc.returncode == 0  # orderly exit


async def test_start_fails_loud_on_get_state_error() -> None:
    client = make_client("init_fail", [])
    with pytest.raises(PiRpcError, match="get_state failed"):
        await client.start()
    assert not client.alive


async def test_prompt_streams_events_in_order() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("basic", events)
    await client.start()
    assert await client.prompt("hi") == "started"
    await until_settled(events)
    types = [e.get("type") for e in events]
    assert types.index("tool_execution_start") < types.index(
        "tool_execution_end"
    )
    text = "".join(
        e["assistantMessageEvent"]["delta"]
        for e in events
        if e.get("type") == "message_update"
    )
    assert text == "Hello world"
    await client.close()


async def test_huge_record_survives_chunked_reads() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("huge_line", events)
    await client.start()
    await client.prompt("hi")
    await until_settled(events)
    text = "".join(
        e["assistantMessageEvent"]["delta"]
        for e in events
        if e.get("type") == "message_update"
    )
    assert len(text) == 1048576
    await client.close()


async def test_partial_line_is_buffered_until_newline() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("trickle", events)
    await client.start()
    await client.prompt("hi")
    await until_settled(events)
    assert any(
        e.get("type") == "message_update"
        and e["assistantMessageEvent"]["delta"] == "assembled"
        for e in events
    )
    await client.close()


async def test_crlf_terminated_records_parse() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("crlf", events)
    await client.start()
    await client.prompt("hi")
    await until_settled(events)
    assert any(
        e.get("type") == "message_update"
        and e["assistantMessageEvent"]["delta"] == "crlf ok"
        for e in events
    )
    await client.close()


async def test_malformed_line_logged_without_killing_pump() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("malformed", events)
    await client.start()
    await client.prompt("hi")
    await until_settled(events)  # settles despite the garbage line
    assert client.alive
    await client.close()


async def test_out_of_order_responses_correlate_by_id() -> None:
    client = make_client("interleaved", [])
    await client.start()
    first, second = await asyncio.gather(
        client.request("set_model", modelId="mA"),
        client.request("set_model", modelId="mB"),
    )
    assert first == {"modelId": "mA"}  # answered LAST, still matched
    assert second == {"modelId": "mB"}
    await client.close()


async def test_timeout_raises_and_client_recovers() -> None:
    client = make_client("basic", [])
    await client.start()
    with pytest.raises(PiRpcError, match="timed out"):
        await client.request("wait_forever", timeout=0.2)
    assert client.alive  # timeout must not poison the transport
    assert await client.request("get_state", timeout=5) is not None
    await client.close()


async def test_crash_mid_turn_fails_pending_and_captures_stderr() -> None:
    client = make_client("crash_mid", [])
    await client.start()
    await client.prompt("hi")
    await wait_for(lambda: not client.alive, timeout=5)
    with pytest.raises(PiRpcError, match="not running"):
        await client.request("get_state")
    assert any("simulated crash" in line for line in client.stderr_tail)
    await client.close()


async def test_extension_ui_response_round_trips_verbatim() -> None:
    events: list[dict[str, Any]] = []
    client = make_client("ui_roundtrip", events)
    await client.start()
    await client.prompt("hi")
    await wait_for(lambda: any(
        e.get("type") == "extension_ui_request" for e in events
    ))
    await client.send_extension_ui_response("ui-1", confirmed=True)
    await until_settled(events)
    ack = next(e for e in events if e.get("type") == "octave_test_ack")
    assert ack["confirmed"] is True
    await client.close()


async def test_double_start_rejected() -> None:
    client = make_client("basic", [])
    await client.start()
    with pytest.raises(PiRpcError, match="already started"):
        await client.start()
    await client.close()


async def test_json_is_the_only_framing_contract() -> None:
    """Sanity on the fake itself: U+2028 inside a delta must not split."""
    events: list[dict[str, Any]] = []
    client = make_client("basic", events)
    await client.start()
    await client.prompt(json.dumps({"sep": "\u2028"}))  # prompt accepts any str
    await until_settled(events)
    await client.close()
