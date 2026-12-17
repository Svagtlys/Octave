"""Loopback integration: PiRpcClient ⇄ WsTransport ⇄ pi-host ⇄ fake pi.

Proves the ADR 0005 personal-PC path end-to-end on localhost: handshake,
prompt streaming, stderr forwarding via control frames, child-crash
reporting, and bearer auth rejection.
"""

import asyncio
import sys
from pathlib import Path

import pytest
import websockets

from octave.pi_bridge.client import PiRpcClient
from octave.pi_bridge.host import PiHost
from octave.pi_bridge.ws_transport import WsTransport

FAKE = str(Path(__file__).parent / "fake_pi_server.py")
TOKEN = "test-token-123"


@pytest.fixture
async def pi_host():
    """Serve PiHost(fake pi 'basic') on an ephemeral localhost port."""
    host = PiHost(
        pi_argv=[sys.executable, FAKE, "basic"],
        token=TOKEN,
    )
    async with websockets.serve(
        host.handle, "127.0.0.1", 0, process_request=host.process_request
    ) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}"


def make_client(url: str, events: list[dict]) -> PiRpcClient:
    return PiRpcClient(
        WsTransport(url, token=TOKEN), on_event=events.append
    )


async def wait_for(pred, timeout: float = 15.0) -> None:
    while True:
        if pred():
            return
        await asyncio.sleep(0.02)
        timeout -= 0.02
        if timeout <= 0:
            raise AssertionError("condition timed out")


async def test_rpc_over_ws_transport(pi_host: str) -> None:
    events: list[dict] = []
    client = make_client(pi_host, events)
    state = await client.start()
    assert state == {"model": {"id": "fake"}}
    assert client.pid is not None  # _host_ready surfaced the child pid

    assert await client.prompt("hi") == "started"
    await wait_for(
        lambda: any(e.get("type") == "agent_settled" for e in events)
    )
    text = "".join(
        e["assistantMessageEvent"]["delta"]
        for e in events
        if e.get("type") == "message_update"
    )
    assert text == "Hello world"
    # Control frames never leaked into the protocol stream.
    assert not any(str(e.get("type", "")).startswith("_host") for e in events)
    await client.close()


async def test_child_crash_surfaces_with_stderr() -> None:
    """Daemon's pi child dying: _host_exit code + stderr lines reach us."""
    host = PiHost(
        pi_argv=[sys.executable, FAKE, "crash_mid"], token=TOKEN
    )
    async with websockets.serve(host.handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        exits: list[int | None] = []
        client = PiRpcClient(
            WsTransport(f"ws://127.0.0.1:{port}", token=TOKEN),
            on_transport_exit=exits.append,
        )
        await client.start()
        await client.prompt("hi")
        await wait_for(lambda: exits, timeout=10)
        assert exits[0] == 1
        await wait_for(
            lambda: "simulated crash" in " ".join(client.stderr_tail)
        )
        assert not client.alive
        await client.close()


async def test_unauthorized_connection_rejected(pi_host: str) -> None:
    with pytest.raises(websockets.exceptions.InvalidStatus) as exc:
        async with websockets.connect(
            pi_host, additional_headers={"Authorization": "Bearer wrong"}
        ):
            pass  # pragma: no cover
    assert exc.value.response.status_code == 401


async def test_token_query_param_accepted(pi_host: str) -> None:
    events: list[dict] = []
    # token="" makes the header Bearer invalid; only the query param can pass.
    client = PiRpcClient(
        WsTransport(f"{pi_host}/?token={TOKEN}", token=""),
        on_event=events.append,
    )
    assert await client.start() == {"model": {"id": "fake"}}
    await client.close()


async def test_ws_drop_reports_unknown_exit() -> None:
    """Connection gone without _host_exit (dead-tunnel analog) -> exit(None)."""
    host = PiHost(pi_argv=[sys.executable, FAKE, "basic"], token=TOKEN)
    async with websockets.serve(
        host.handle, "127.0.0.1", 0, process_request=host.process_request
    ) as server:
        port = server.sockets[0].getsockname()[1]

        exits: list[int | None] = []
        transport = WsTransport(
            f"ws://127.0.0.1:{port}", token=TOKEN, ping_interval=None
        )
        transport.set_callbacks(
            on_line=lambda line: None, on_exit=exits.append
        )
        await transport.start()
        await wait_for(lambda: transport.pid is not None)

        # Server vanishes (no _host_exit; daemon's child still alive).
        server.close()

        await wait_for(lambda: exits, timeout=10)
        assert exits == [None]
        assert not transport.alive


async def test_json_records_are_the_wire(pi_host: str) -> None:
    """U+2028 inside JSON strings survives the ws pipe intact."""
    events: list[dict] = []
    client = make_client(pi_host, events)
    await client.start()
    assert await client.prompt("line\u2028sep") == "started"
    await wait_for(
        lambda: any(e.get("type") == "agent_settled" for e in events)
    )
    await client.close()
