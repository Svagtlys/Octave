"""pi-host daemon: exposes local `pi --mode rpc` over WebSocket (ADR 0005).

Runs on the user's PC, binds localhost only. Each incoming connection gets
its own pi child process; JSONL records are proxied both ways. The Octave
server connects via the ws transport (typically through an outbound reverse
SSH tunnel from the PC, so nothing here is ever publicly exposed).

Out-of-band control frames (consumed by the ws transport, never delivered
as protocol lines):

- ``{"type": "_host_ready", "pid": int}`` — child spawned
- ``{"type": "_host_stderr", "line": str}`` — one pi stderr line
- ``{"type": "_host_exit", "code": int | null}`` — child ended

Auth: ``Authorization: Bearer <token>`` (or ``?token=``); mismatch closes
with code 4401. The token is reach protection, not a sandbox — see ADR
0005's trust note.

Run:
    python -m octave.pi_bridge.host --port 8733 --token-env PI_HOST_TOKEN -- \
        --mode rpc -e /path/to/extensions.ts
Everything after ``--`` is pi's argv (binary via --pi-bin or PATH).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import sys
from collections.abc import Sequence
from urllib.parse import parse_qs, urlparse

import websockets
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

log = logging.getLogger("octave.pi_host")

CLOSE_UNAUTHORIZED = 4401
_STDOUT_CHUNK = 65536


def _unauthorized_response() -> Response:
    from websockets.datastructures import Headers

    return Response(
        401,
        "Unauthorized",
        Headers([("content-type", "text/plain")]),
        b"unauthorized\n",
    )


class PiHost:
    """WebSocket server: one proxied `pi --mode rpc` child per connection."""

    def __init__(self, *, pi_argv: Sequence[str], token: str) -> None:
        if not pi_argv:
            raise ValueError("pi argv must not be empty")
        if not token:
            raise ValueError("pi-host requires a non-empty token")
        self._pi_argv = list(pi_argv)
        self._token = token

    async def process_request(
        self, connection: object, request: object
    ) -> Response | None:
        """Reject unauthenticated peers at the HTTP layer (no ws session)."""
        if not self._request_authorized(request):
            return _unauthorized_response()
        return None

    def _request_authorized(self, request: object) -> bool:
        headers = getattr(request, "headers", None)
        if headers is None:
            return False
        header = headers.get("Authorization", "")
        if header == f"Bearer {self._token}":
            return True
        qs = parse_qs(urlparse(getattr(request, "path", "")).query)
        return qs.get("token", [""]) == [self._token]

    async def handle(self, ws: object) -> None:
        """websockets.serve handler; auth re-checked (defense in depth)."""
        request = getattr(ws, "request", None)
        if request is None or not self._request_authorized(request):
            await ws.close(CLOSE_UNAUTHORIZED, "unauthorized")
            return
        proc = await asyncio.create_subprocess_exec(
            *self._pi_argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
        )
        log.info("session pi spawned pid=%s", proc.pid)
        await self._send(
            ws, {"type": "_host_ready", "pid": proc.pid}
        )
        pumps = [
            asyncio.create_task(self._pump_ws_to_stdin(ws, proc)),
            asyncio.create_task(self._pump_stdout(ws, proc)),
            asyncio.create_task(self._pump_stderr(ws, proc)),
            asyncio.create_task(self._announce_exit(ws, proc)),
        ]
        try:
            await asyncio.wait(pumps)
        finally:
            for task in pumps:
                task.cancel()
            await self._stop_child(proc)

    # -- auth ---------------------------------------------------------------

    # -- pumps ---------------------------------------------------------------

    async def _pump_ws_to_stdin(
        self, ws: object, proc: asyncio.subprocess.Process
    ) -> None:
        assert proc.stdin is not None
        try:
            async for message in ws:  # type: ignore[attr-defined]
                data = message if isinstance(message, bytes) else message.encode()
                if not data.endswith(b"\n"):
                    data += b"\n"
                proc.stdin.write(data)
                await proc.stdin.drain()
        except (ConnectionClosed, OSError):
            pass
        finally:
            # Client gone (or we're being cancelled): let pi shut down.
            try:
                proc.stdin.close()
            except OSError:
                pass

    async def _pump_stdout(self, ws: object, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        buf = b""
        try:
            while True:
                chunk = await proc.stdout.read(_STDOUT_CHUNK)
                if not chunk:
                    break
                buf += chunk
                while True:
                    nl = buf.find(b"\n")
                    if nl < 0:
                        break
                    line, buf = buf[:nl].rstrip(b"\r"), buf[nl + 1 :]
                    if line:
                        await self._send_raw(ws, line.decode("utf-8", "replace"))
        except (ConnectionClosed, asyncio.CancelledError):
            raise
        except asyncio.LimitOverrunError:  # pragma: no cover - defensive
            log.exception("stdout chunk exceeded limit")

    async def _pump_stderr(self, ws: object, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                await self._send(
                    ws,
                    {
                        "type": "_host_stderr",
                        "line": line.decode("utf-8", "replace").rstrip(),
                    },
                )
        except (ConnectionClosed, asyncio.CancelledError):
            raise

    async def _announce_exit(
        self, ws: object, proc: asyncio.subprocess.Process
    ) -> None:
        await proc.wait()
        await self._send(ws, {"type": "_host_exit", "code": proc.returncode})
        try:
            await ws.close()  # type: ignore[attr-defined]
        except (ConnectionClosed, OSError):
            pass

    # -- send/stop helpers -----------------------------------------------------

    async def _send(self, ws: object, record: dict) -> None:
        await self._send_raw(ws, json.dumps(record))

    async def _send_raw(self, ws: object, text: str) -> None:
        try:
            await ws.send(text)  # type: ignore[attr-defined]
        except ConnectionClosed:
            pass

    async def _stop_child(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        try:
            assert proc.stdin is not None
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), 15.0)
        except TimeoutError:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5.0)
            except TimeoutError:
                proc.kill()
                await proc.wait()


async def amain(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="octave-pi-host")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8733)
    parser.add_argument("--token", default=os.environ.get("PI_HOST_TOKEN", ""))
    parser.add_argument("--token-env", default=None)
    parser.add_argument("--pi-bin", default=None)
    parser.add_argument("pi_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    token = os.environ.get(args.token_env, "") if args.token_env else args.token
    if not token:
        parser.error("a token is required (--token or --token-env)")
    pi_args = [a for a in args.pi_args if a != "--"]
    if not pi_args:
        pi_args = ["--mode", "rpc"]
    pi_bin = args.pi_bin or shutil.which("pi")
    if not pi_bin:
        parser.error("pi binary not found (use --pi-bin)")

    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    host = PiHost(pi_argv=[pi_bin, *pi_args], token=token)
    async with websockets.serve(
        host.handle, args.host, args.port, process_request=host.process_request
    ):
        log.info("pi-host listening on %s:%d -> %s", args.host, args.port, pi_bin)
        await asyncio.Future()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(amain()))
