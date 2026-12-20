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
import base64
import json
import logging
import os
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import websockets
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

log = logging.getLogger("octave.pi_host")

CLOSE_UNAUTHORIZED = 4401
_STDOUT_CHUNK = 65536


def _files_op_frame(text: str) -> bool:
    """True iff text is a ``_host_files`` control frame (session-file
    handoff) — the daemon answers these itself, never pi."""
    stripped = text.lstrip()
    return '"_host_files"' in stripped[:64] and text.lstrip().startswith("{")


def _infer_sessions_dir(pi_argv: Sequence[str]) -> Path | None:
    """Reuse the ``--session-dir`` the spawn plan already passes pi, so
    a runner needs no second config knob."""
    args = list(pi_argv)
    if "--session-dir" in args:
        idx = args.index("--session-dir") + 1
        if idx < len(args):
            return Path(args[idx])
    return None


def _unauthorized_response() -> Response:
    from websockets.datastructures import Headers

    return Response(
        401,
        "Unauthorized",
        Headers([("content-type", "text/plain")]),
        b"unauthorized\n",
    )


class PiHost:
    """WebSocket server: one proxied `pi --mode rpc` child per connection.

    ``sessions_dir`` enables the session-file control frames (ADR 0006
    M0): ``_host_files`` with ``op`` export/import, answered by
    ``_host_files_resp``. A connection opened with ``?role=files``
    serves ONLY those frames (no pi child) — the handoff channel that
    must work while no session is running."""

    def __init__(
        self, *, pi_argv: Sequence[str], token: str, sessions_dir: object = None
    ) -> None:
        if not pi_argv:
            raise ValueError("pi argv must not be empty")
        if not token:
            raise ValueError("pi-host requires a non-empty token")
        self._pi_argv = list(pi_argv)
        self._token = token
        self._sessions_dir = sessions_dir
        # Serializes ws writes: the stdout pump and any _host_files_resp
        # share the socket. Cross-connection serialization is harmless
        # (tiny frames, LAN) and deadlock-free (held only across send).
        self._write_lock = asyncio.Lock()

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
        if self._wants_files_only(request):
            await self._serve_files(ws)
            return
        proc = await asyncio.create_subprocess_exec(
            *self._pi_argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
        )
        log.info("session pi spawned pid=%s", proc.pid)
        await self._send(ws, {"type": "_host_ready", "pid": proc.pid})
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
                text = message if isinstance(message, str) else message.decode()
                if _files_op_frame(text):
                    # Reserved control frame (ADR 0006): answered by the
                    # daemon itself — must never reach pi's stdin.
                    await self._serve_files_frame(ws, text)
                    continue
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

    # -- session-file control frames (ADR 0006 M0) -------------------------

    @staticmethod
    def _wants_files_only(request: object) -> bool:
        qs = parse_qs(urlparse(getattr(request, "path", "")).query)
        return qs.get("role", [""]) == ["files"]

    async def _serve_files(self, ws: object) -> None:
        """Files-only connection (``?role=files``): no pi child; answers
        ``_host_files`` frames until the peer closes. This is the
        handoff channel — it must work while no session runs."""
        try:
            async for message in ws:  # type: ignore[attr-defined]
                text = message if isinstance(message, str) else message.decode()
                await self._serve_files_frame(ws, text)
        except (ConnectionClosed, OSError):
            pass

    async def _serve_files_frame(self, ws: object, text: str) -> None:
        resp = await self._files_op(text)
        if resp is not None:
            await self._send(ws, resp)

    async def _files_op(self, text: str) -> dict | None:
        """Run one ``_host_files`` frame; returns the response record.
        Unknown req/op → loud ok:False; malformed JSON → None (never
        answers junk)."""
        from octave.pi_bridge import session_files as sf

        try:
            rec = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(rec, dict) or rec.get("type") != "_host_files":
            return None
        req_id = rec.get("req", "")
        resp: dict = {"type": "_host_files_resp", "req": req_id}
        if self._sessions_dir is None:
            return {**resp, "ok": False, "reason": "sessions_dir_not_configured"}
        sessions_dir = Path(self._sessions_dir)
        sid = str(rec.get("pi_session_id", ""))
        op = rec.get("op")

        if op == "export":
            path = sf.find_session_file(sessions_dir, sid)
            if path is None:
                return {**resp, "ok": False, "reason": "not_found"}
            data = path.read_bytes()
            return {
                **resp,
                "ok": True,
                "data_b64": base64.b64encode(data).decode(),
                "byte_len": len(data),
                "head_sha256": sf.head_sha256(data),
            }

        if op == "import":
            data = base64.b64decode(rec.get("data_b64", "") or "")
            if not sf.validate_session_bytes(data, sid):
                return {**resp, "ok": False, "reason": "bad_header"}
            path = sf.find_session_file(sessions_dir, sid)
            if path is not None:
                relation = sf.classify_copy(path.read_bytes(), data)
                if relation != "incoming_newer":
                    # identical → no-op success; local_newer/diverged →
                    # refuse (the caller decides: force-reclaim or fork).
                    return {
                        **resp,
                        "ok": relation == "identical",
                        "applied": False,
                        "reason": relation,
                    }
                target = path
            else:
                from octave.db.models.base import utcnow

                stamp = utcnow().strftime("%Y-%m-%dT%H-%M-%S-%f")[:-3]
                target = sessions_dir / f"{stamp}Z_{sid}.jsonl"
            sf.atomic_write(target, data)
            return {
                **resp,
                "ok": True,
                "applied": True,
                "head_sha256": sf.head_sha256(data),
            }

        return {**resp, "ok": False, "reason": "unknown_op"}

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
            async with self._write_lock:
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
    parser.add_argument(
        "--sessions-dir",
        default=None,
        help="session-file handoff root (ADR 0006); defaults to the "
        "--session-dir passed through to pi",
    )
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
    host = PiHost(
        pi_argv=[pi_bin, *pi_args],
        token=token,
        sessions_dir=(
            Path(args.sessions_dir)
            if args.sessions_dir
            else _infer_sessions_dir(pi_args)
        ),
    )
    async with websockets.serve(
        host.handle, args.host, args.port, process_request=host.process_request
    ):
        log.info("pi-host listening on %s:%d -> %s", args.host, args.port, pi_bin)
        await asyncio.Future()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(amain()))
