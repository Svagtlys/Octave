#!/usr/bin/env python3
"""Record pi RPC protocol fixtures against a live, pinned pi (manual run).

CI never runs this (no pi, no inference); it replays the committed fixtures
through `contract.py`. Re-record when bumping the pinned pi version, then
review the fixture diff — that review *is* the conformance check.

    cd backend && .venv/bin/python -m tests.pi_conformance.record

Requires: `pi` on PATH or PI_BIN set; a working model config; the resident
recipe loaded (prompts are tiny, but each scenario spawns a session).
Scenarios use --no-session; fixtures are transcripts of stdout records only
(stderr goes to the meta file for post-mortem).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from octave.pi_bridge.client import PiRpcClient

HERE = Path(__file__).parent
FIXTURES = HERE.parent / "fixtures" / "pi"
EXT = HERE / "ext" / "conformance_tools.ts"
PI_BIN = str(Path.home() / ".pi" / "agent" / "bin" / "pi")
SETTLE_TIMEOUT = 240.0


def pi_version() -> str:
    return subprocess.run(
        [PI_BIN, "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()


class Recorder:
    """One recording session: spawns pi, captures every stdout record."""

    def __init__(self, scenario: str, prompt_words: list[str]) -> None:
        self.scenario = scenario
        self.records: list[dict[str, Any]] = []
        self.prompt_words = prompt_words
        self._settle: asyncio.Future[bool] | None = None

    def on_event(self, ev: dict[str, Any]) -> None:
        self.records.append(ev)
        if ev.get("type") == "agent_settled" and self._settle is not None:
            if not self._settle.done():
                self._settle.set_result(True)

    async def run(self, fn) -> None:
        loop = asyncio.get_running_loop()
        self._settle = loop.create_future()
        client = PiRpcClient.for_subprocess(
            [PI_BIN, "--mode", "rpc", "--no-session", "-e", str(EXT)],
            on_event=self.on_event,
        )
        try:
            await client.start()
            await fn(client)
            if not self._settle.done():
                try:
                    await asyncio.wait_for(asyncio.shield(self._settle), SETTLE_TIMEOUT)
                except TimeoutError:
                    self.records.append({"type": "_recorder_timeout"})
        finally:
            stderr = list(client.stderr_tail)
            await client.close()
        self.save(stderr)

    def save(self, stderr: list[str]) -> None:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        (FIXTURES / f"{self.scenario}.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in self.records)
        )
        (FIXTURES / f"{self.scenario}.meta.json").write_text(
            json.dumps(
                {
                    "pi_version": pi_version(),
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "prompt_words": self.prompt_words,
                    "stderr_lines": len(stderr),
                },
                indent=1,
            )
            + "\n"
        )
        print(f"  recorded {self.scenario}: {len(self.records)} records")


# -- scenarios -------------------------------------------------------------


async def sc_stream(client: PiRpcClient) -> None:
    words = [
        "Reply", "with", "exactly", "two", "short", "sentences",
        "about", "kitchen", "drawers.",
    ]
    await client.prompt(" ".join(words))


async def sc_tool_roundtrip(client: PiRpcClient) -> None:
    words = ["Call", "the", "show_card", "tool", "exactly", "once", "with", "title",
             "'Conformance'", "body", "'ok'", "items", "['a','b']."]
    await client.prompt(" ".join(words))


async def sc_extension_ui(client: PiRpcClient) -> None:
    words = ["Use", "the", "ask_confirm", "tool", "to", "ask", "me",
             "whether", "a", "test", "passed,", "then", "one", "short", "sentence."]
    await client.prompt(" ".join(words))
    # Answer the pending extension_ui_request exactly like hub v2 will:
    # wait for it, then reply `confirmed` (the per-method shape for confirm).
    deadline = asyncio.get_running_loop().time() + 120
    while asyncio.get_running_loop().time() < deadline:
        req = next(
            (r for r in recorder.records
             if r.get("type") == "extension_ui_request"),
            None,
        )
        if req is not None:
            await client.send_extension_ui_response(req["id"], confirmed=True)
            return
        await asyncio.sleep(0.05)
    recorder.records.append({"type": "_recorder_ui_timeout"})


async def sc_error(client: PiRpcClient) -> None:
    # Command-level failure shape: set_model to a nonsense id.
    try:
        await client.request("set_model", provider="nope", modelId="also-nope")
    except Exception as exc:  # PiRpcError expected; record the shape anyway
        recorder.records.append({"type": "_expected_error", "message": str(exc)})
    # Then a real prompt so the session still settles normally.
    await client.prompt("Reply with the single word: ok")


async def sc_state_shapes(client: PiRpcClient) -> None:
    for command in ("get_state", "get_available_models", "get_commands"):
        data = await client.request(command)
        recorder.records.append(
            {"type": "_command_data", "command": command, "data": data}
        )
    await client.prompt("Reply with the single word: ok")


SCENARIOS = {
    "stream": sc_stream,
    "tool_roundtrip": sc_tool_roundtrip,
    "extension_ui": sc_extension_ui,
    "error_paths": sc_error,
    "state_shapes": sc_state_shapes,
}


async def main() -> int:
    global recorder
    print(f"pi {pi_version()} — recording {len(SCENARIOS)} scenarios")
    for name, fn in SCENARIOS.items():
        recorder = Recorder(name, [])
        await recorder.run(fn)
    print("done; review `git diff` on tests/fixtures/pi/ before committing")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
