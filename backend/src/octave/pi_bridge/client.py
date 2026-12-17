"""Asyncio JSONL RPC client for `pi --mode rpc` child processes (ADR 0004).

Protocol (pi docs `rpc.md`, vendored knowledge — do not re-derive at call
sites):

- One JSON object per line on both directions. Framing splits **on LF only**;
  U+2028/U+2029 are valid inside JSON strings and must not split records.
- Commands we write carry an `id`; pi echoes it on a single `response`
  record (`success`, `data`/`error`). Everything else on stdout is a session
  event delivered to ``on_event``.
- ``extension_ui_response`` replies to an ``extension_ui_request`` by that
  request's id and produces no normal response. Field shape is per-method:
  ``confirm`` -> ``confirmed`` (bool), ``select``/``input`` -> ``value``.
  A wrong shape resolves falsy **silently** — shaping belongs to the hub
  translation module, never here (we pass fields through verbatim).
- Stdout is reserved for protocol; diagnostics arrive on stderr, captured
  into a bounded tail for crash reporting.

Seed: ``~/pi-octave-spike/pi_client.py`` (Phase 0, 2026-12-17, PASS).
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections import deque
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

EventCallback = Callable[[dict[str, Any]], None]

#: stdout is split on b"\n" only — never a generic text reader.
_READ_CHUNK = 65536
#: JSONL records can be huge (tool results carry base64 images).
_STREAM_LIMIT = 64 * 1024 * 1024
_STDERR_TAIL = 50


class PiRpcError(RuntimeError):
    """Command failure, timeout, or transport loss."""


class PiRpcClient:
    """One `pi --mode rpc` child process with correlated commands.

    The caller owns the command line (binary, flags, extension paths); this
    class owns framing, correlation, lifecycles, and stderr hygiene. Not
    thread-safe: bind to one asyncio event loop.
    """

    def __init__(
        self,
        cmd: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        on_event: EventCallback = lambda ev: None,
        on_stderr: Callable[[str], None] | None = None,
    ) -> None:
        self._cmd = list(cmd)
        self._env = env
        self._cwd = cwd
        self._on_event = on_event
        self._on_stderr = on_stderr
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_TAIL)
        self._proc: asyncio.subprocess.Process | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._id_seq = itertools.count(1)
        self._buf = b""
        self._tasks: list[asyncio.Task[None]] = []

    # -- lifecycle ---------------------------------------------------------

    async def start(self, ready_timeout: float = 120.0) -> dict[str, Any]:
        """Spawn pi and confirm the protocol is live via ``get_state``."""
        if self._proc is not None:
            raise PiRpcError("client already started")
        self._proc = await asyncio.create_subprocess_exec(
            *self._cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._env,
            cwd=self._cwd,
            limit=_STREAM_LIMIT,
        )
        self._tasks = [
            asyncio.create_task(self._read_stdout()),
            asyncio.create_task(self._read_stderr()),
        ]
        try:
            return await self.request("get_state", timeout=ready_timeout)
        except PiRpcError:
            await self.close(grace=2.0)
            raise

    async def close(self, grace: float = 30.0) -> None:
        """Orderly shutdown: stdin EOF, then escalate terminate/kill.

        Pi drains pending work on stdin EOF (rpc.md "Shutdown"); give it
        ``grace`` seconds before SIGTERM, and 5 more before SIGKILL.
        """
        proc = self._proc
        if proc is None or proc.returncode is not None:
            self._fail_pending(PiRpcError("pi process stopped"))
            return
        try:
            assert proc.stdin is not None
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), grace)
        except TimeoutError:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5.0)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        for task in self._tasks:
            task.cancel()
        self._fail_pending(PiRpcError("client closed"))

    @property
    def alive(self) -> bool:
        return (
            self._proc is not None
            and self._proc.returncode is None
            and self._proc.stdin is not None
            and not self._proc.stdin.is_closing()
        )

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._stderr_tail)

    # -- commands ----------------------------------------------------------

    async def request(
        self, command: str, timeout: float = 120.0, **fields: Any
    ) -> dict[str, Any] | None:
        """Send one command, await its correlated response, return ``data``.

        Raises :class:`PiRpcError` on ``success: false``, timeout, or
        transport loss mid-request.
        """
        if not self.alive:
            raise PiRpcError("pi process not running")
        assert self._proc is not None and self._proc.stdin is not None
        rid = f"req-{next(self._id_seq)}"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut
        self._write({"id": rid, "type": command, **fields})
        try:
            rec = await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            self._pending.pop(rid, None)
            raise PiRpcError(f"{command} timed out after {timeout}s") from None
        except asyncio.CancelledError:
            self._pending.pop(rid, None)
            raise
        if not rec.get("success"):
            raise PiRpcError(f"{command} failed: {rec.get('error')}")
        data: dict[str, Any] | None = rec.get("data")
        return data

    async def prompt(self, message: str, timeout: float = 30.0) -> str:
        """Send a user prompt; returns the disposition (not the answer).

        ``"started"`` means run events will follow — completion is
        ``agent_settled`` on the event stream, never this response.
        """
        data = await self.request("prompt", timeout=timeout, message=message)
        return (data or {}).get("disposition", "?")

    async def send_extension_ui_response(
        self, request_id: str, **fields: Any
    ) -> None:
        """Reply to an ``extension_ui_request`` by its id.

        Field shape is per-method and must be produced by the caller's
        translation layer (see module docstring); passed verbatim here.
        """
        if not self.alive:
            raise PiRpcError("pi process not running")
        self._write(
            {"type": "extension_ui_response", "id": request_id, **fields}
        )

    # -- plumbing ----------------------------------------------------------

    def _write(self, record: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        self._proc.stdin.write(
            json.dumps(record).encode("utf-8") + b"\n"
        )

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        stream = self._proc.stdout
        try:
            while True:
                chunk = await stream.read(_READ_CHUNK)
                if not chunk:
                    break
                self._buf += chunk
                while True:
                    nl = self._buf.find(b"\n")  # LF-only framing (rpc.md)
                    if nl < 0:
                        break
                    line, self._buf = (
                        self._buf[:nl].rstrip(b"\r"),
                        self._buf[nl + 1 :],
                    )
                    if not line:
                        continue
                    try:
                        self._dispatch(json.loads(line))
                    except json.JSONDecodeError as exc:
                        # A corrupt record is pi's problem to notice, not
                        # ours to die from — log and keep pumping.
                        log.error(
                            "pi: malformed JSONL (%s): %.200r", exc, line
                        )
        finally:
            self._fail_pending(PiRpcError("pi stdout EOF"))

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while True:
            line = await self._proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").rstrip()
            self._stderr_tail.append(text)
            if self._on_stderr is not None:
                self._on_stderr(text)

    def _dispatch(self, rec: dict[str, Any]) -> None:
        rtype = rec.get("type")
        if rtype == "response":
            fut = self._pending.pop(rec.get("id"), None)
            if fut is not None and not fut.done():
                fut.set_result(rec)
        elif rtype == "parse":
            log.error("pi: parse error reported: %s", rec.get("error"))
        else:
            self._on_event(rec)

    def _fail_pending(self, exc: PiRpcError) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()
