"""Transports for the pi RPC protocol (ADR 0005).

A transport ferries JSONL records between Octave and *some* pi: a sandboxed
child process (``SubprocessTransport``) or a `pi-host` daemon on another
machine (``ws.py`` in a later unit). Everything above this seam —
``PiRpcClient``, ``PiSupervisor``, the hub — is transport-agnostic.

Transport contract:

- emits protocol lines via ``on_line`` (raw text, already record-framed);
  parsing stays the client's job
- fires ``on_exit(code)`` exactly once when the pi side ends — ``None``
  when the reason the code is unknown (e.g. the network dropped)
- ``close(grace)`` is idempotent and must not fire ``on_exit`` for exits
  it caused itself; callers use that to distinguish intentional teardown
- ``stderr_tail`` reports pi's diagnostics out-of-band; it is never part of
  the protocol stream

Control frames (``_host_*``) belong to the ws transport's private protocol
with the pi-host daemon and are consumed there, never emitted as lines.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger(__name__)

LineCallback = Callable[[str], None]
ExitCallback = Callable[[int | None], None]

_READ_CHUNK = 65536
#: JSONL records can be huge (tool results carry base64 images).
_STREAM_LIMIT = 64 * 1024 * 1024
_STDERR_TAIL = 50


@runtime_checkable
class PiTransport(Protocol):
    """One JSONL record pipe to a pi instance (ADR 0005 seam).

    Callbacks are set via :meth:`set_callbacks` (the client wires itself in
    after construction); transports call them with raw protocol lines and
    a single terminal exit.
    """

    async def start(self) -> None: ...
    def set_callbacks(
        self, *, on_line: LineCallback, on_exit: ExitCallback
    ) -> None: ...
    def write(self, record: dict[str, Any]) -> None: ...
    async def close(self, grace: float = 30.0) -> None: ...
    @property
    def alive(self) -> bool: ...
    @property
    def pid(self) -> int | None: ...
    @property
    def stderr_tail(self) -> tuple[str, ...]: ...
    def describe(self) -> str: ...


class SubprocessTransport:
    """Pi as a sandboxed child process (the in-container mode)."""

    def __init__(
        self,
        cmd: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> None:
        self._cmd = list(cmd)
        self._env = env
        self._cwd = cwd
        self._on_line: LineCallback = lambda line: None
        self._on_exit: ExitCallback = lambda rc: None
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr: deque[str] = deque(maxlen=_STDERR_TAIL)
        self._tasks: list[asyncio.Task[None]] = []
        self._closing = False

    def set_callbacks(
        self, *, on_line: LineCallback, on_exit: ExitCallback
    ) -> None:
        self._on_line = on_line
        self._on_exit = on_exit

    async def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError("transport already started")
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
            asyncio.create_task(self._pump_stdout()),
            asyncio.create_task(self._pump_stderr()),
        ]

    def write(self, record: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("transport not started")
        self._proc.stdin.write(json.dumps(record).encode("utf-8") + b"\n")

    async def close(self, grace: float = 30.0) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        self._closing = True
        try:
            assert proc.stdin is not None
            proc.stdin.close()  # EOF => orderly pi shutdown (rpc.md)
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

    @property
    def alive(self) -> bool:
        return (
            self._proc is not None
            and self._proc.returncode is None
            and self._proc.stdin is not None
            and not self._proc.stdin.is_closing()
        )

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._stderr)

    def describe(self) -> str:
        return f"local:{self._cmd[0] if self._cmd else '?'}"

    # -- internals -----------------------------------------------------------

    async def _pump_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        stream = self._proc.stdout
        buf = b""
        try:
            while True:
                chunk = await stream.read(_READ_CHUNK)
                if not chunk:
                    break
                buf += chunk
                while True:
                    nl = buf.find(b"\n")  # LF-only framing (rpc.md)
                    if nl < 0:
                        break
                    line, buf = buf[:nl].rstrip(b"\r"), buf[nl + 1 :]
                    if line:
                        self._on_line(line.decode("utf-8", "replace"))
        finally:
            await self._report_exit()

    async def _pump_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while True:
            line = await self._proc.stderr.readline()
            if not line:
                break
            self._stderr.append(line.decode("utf-8", "replace").rstrip())

    async def _report_exit(self) -> None:
        proc = self._proc
        if proc is None:
            return
        returncode = proc.returncode
        if returncode is None:
            try:
                returncode = await asyncio.wait_for(proc.wait(), timeout=2.0)
            except (TimeoutError, asyncio.CancelledError):
                pass
        if self._closing:
            return  # intentional teardown: the supervisor already knows
        self._on_exit(returncode)
