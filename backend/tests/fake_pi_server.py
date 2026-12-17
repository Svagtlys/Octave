#!/usr/bin/env python3
"""Fake `pi --mode rpc` server for pi_bridge tests (NOT a test module).

Speaks just enough of the JSONL protocol (docs/rpc.md) to exercise the
client's framing/correlation/lifecycle edges deterministically. Scenarios
selected by argv[1]. Writes with explicit flushes; `raw()` defeats line
buffering on purpose (trickle/CRLF cases).
"""

import json
import sys
import time

SCENARIO = sys.argv[1]


def out(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def raw(text: str) -> None:
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def delta(text: str) -> None:
    out(
        {
            "type": "message_update",
            "usage": {},
            "assistantMessageEvent": {"type": "text_delta", "delta": text},
        }
    )


def settled() -> None:
    out({"type": "agent_settled"})


def respond(cmd: dict, data: dict | None = None, success: bool = True) -> None:
    out(
        {
            "id": cmd.get("id"),
            "type": "response",
            "command": cmd.get("type"),
            "success": success,
            "data": data,
            **({} if success else {"error": "boom"}),
        }
    )


def read_cmd() -> dict | None:
    line = sys.stdin.readline()
    if not line:
        return None
    return json.loads(line)


def main() -> int:
    if SCENARIO == "die_on_start":
        sys.stderr.write("refusing to start\n")
        sys.stderr.flush()
        return 3  # never reads stdin -> get_state hits EOF -> spawn fails
    while True:
        cmd = read_cmd()
        if cmd is None:
            return 0  # stdin EOF -> orderly exit (like pi)
        ctype = cmd.get("type")

        if ctype == "get_state":
            if SCENARIO == "init_fail":
                respond(cmd, success=False)
                continue
            respond(cmd, {"model": {"id": "fake"}})

        elif ctype == "prompt":
            respond(cmd, {"disposition": "started"})
            if SCENARIO == "basic":
                delta("Hello ")
                delta("world")
                out({"type": "tool_execution_start", "toolCallId": "c1",
                     "toolName": "show_card", "args": {"title": "T"}})
                out({"type": "tool_execution_end", "toolCallId": "c1",
                     "toolName": "show_card", "isError": False,
                     "result": {"content": [{"type": "text", "text": "ok"}],
                                "details": {"ui": "octave.card/v1"}}})
                settled()
            elif SCENARIO == "huge_line":
                delta("x" * 1048576)  # >64KB read chunk; intact or corrupt
                settled()
            elif SCENARIO == "trickle":
                raw('{"type":"message_update","usage":{},')
                time.sleep(0.05)
                raw('"assistantMessageEvent":{"type":"text_delta",')
                time.sleep(0.05)
                raw('"delta":"assembled"}}\n')
                settled()
            elif SCENARIO == "crlf":
                raw('{"type":"message_update","usage":{},'
                    '"assistantMessageEvent":{"type":"text_delta",'
                    '"delta":"crlf ok"}}\r\n')
                raw(json.dumps({"type": "agent_settled"}) + "\r\n")
            elif SCENARIO == "malformed":
                raw("this is not json {{{\n")
                settled()
            elif SCENARIO == "ui_roundtrip":
                out({"type": "extension_ui_request", "id": "ui-1",
                     "method": "confirm", "title": "T", "message": "M"})
                reply = read_cmd()
                ok = (reply or {}).get("type") == "extension_ui_response" \
                    and (reply or {}).get("id") == "ui-1" \
                    and (reply or {}).get("confirmed") is True
                out({"type": "octave_test_ack", "confirmed": ok})
                settled()
            elif SCENARIO == "crash_mid":
                sys.stderr.write("simulated crash\n")
                sys.stderr.flush()
                time.sleep(0.1)
                sys.exit(1)

        elif ctype == "set_model":
            if SCENARIO == "interleaved":
                second = read_cmd()  # both must arrive before replies
                if second is not None:
                    respond(second, {"modelId": "mB"})  # answered first
                    time.sleep(0.15)
                respond(cmd, {"modelId": "mA"})
            else:
                respond(cmd, {"modelId": cmd.get("modelId")})

        elif ctype == "wait_forever":
            pass  # no response ever -> client timeout path

        else:
            respond(cmd, {})


if __name__ == "__main__":
    sys.exit(main())
