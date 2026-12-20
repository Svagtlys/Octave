"""Dial-in device connections: registry + transport (pairing flow).

The NAT-friendly direction of ADR 0005: the PC runs the Octave host app,
which dials OUT to ``/ws/pi-host`` and keeps one long-lived control
connection per device. When Octave needs a pi, it sends a spawn frame on
that socket and the device runs its *locally installed* pi — Octave owns
the args and the config bundle; the device owns the process and its own
disk. Wire protocol (JSONL, same control frames as ``host.py``):

    Octave -> device : {"type":"octave_spawn","args":[...],"home":"<user>"}
    Octave -> device : {"type":"octave_kill"}
    device -> Octave : {"type":"_host_ready","pid":123}
    device -> Octave : {"type":"_host_stderr","line":"..."}
    device -> Octave : {"type":"_host_exit","code":0}
    (then pi's own RPC JSONL, verbatim, in both directions)

v1 keeps the runner mutex: one pi process per device at a time. The
WS endpoint owns the socket's read loop; transports attach their
callbacks to the :class:`DeviceConnection` between frames.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections import deque
from collections.abc import Callable
from typing import Any

from .transport import _STDERR_TAIL, ExitCallback, LineCallback

log = logging.getLogger(__name__)

_DEBUG_STDERR = bool(os.environ.get("OCTAVE_PI_DEBUG_STDERR"))

SPAWN_TIMEOUT = 30.0

SpawnFrame = dict[str, Any]


class DeviceBusy(Exception):
    """The device already runs a pi process (v1 mutex)."""


class DeviceOffline(Exception):
    """No live control connection for this device."""


class DeviceConnection:
    """One live device socket + the spawn state machine on top of it.

    The endpoint (routes/devices.py) feeds it frames; transports subscribe
    for the duration of one pi process. Unknown frames are ignored
    (forward-compatible: devices may add status frames later)."""

    def __init__(self, runner_id: str, runner_name: str, ws: Any) -> None:
        self.runner_id = runner_id
        self.runner_name = runner_name
        self.ws = ws
        self.state = "idle"  # idle | spawning | active
        self.pid: int | None = None
        self.stderr: deque[str] = deque(maxlen=_STDERR_TAIL)
        self.exit_signal: str | None = None
        self._on_line: LineCallback = lambda line: None
        self._on_exit: ExitCallback = lambda rc: None
        self._ready: asyncio.Future[None] | None = None
        self._send_lock = asyncio.Lock()
        self._file_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def set_callbacks(self, *, on_line: LineCallback, on_exit: ExitCallback) -> None:
        self._on_line = on_line
        self._on_exit = on_exit

    async def send(self, record: dict[str, Any]) -> None:
        async with self._send_lock:
            import json

            try:
                await self.ws.send_text(json.dumps(record))
            except (RuntimeError, OSError):  # socket died mid-write
                self.handle_disconnect()
                raise DeviceOffline(f"device {self.runner_name} died mid-write")

    async def spawn(self, frame: SpawnFrame) -> None:
        if self.state != "idle":
            raise DeviceBusy(f"device {self.runner_name} is already running a pi")
        self.state = "spawning"
        self.pid = None
        self.stderr.clear()
        self._ready = asyncio.get_running_loop().create_future()
        await self.send({"type": "octave_spawn", **frame})
        assert self._ready is not None
        try:
            await asyncio.wait_for(self._ready, timeout=SPAWN_TIMEOUT)
        except TimeoutError as exc:
            self.state = "idle"
            self._ready = None
            raise DeviceOffline(
                f"device {self.runner_name} did not answer the spawn request"
            ) from exc

    async def kill(self) -> None:
        if self.state in ("spawning", "active"):
            try:
                await self.send({"type": "octave_kill"})
            except DeviceOffline:
                pass

    async def request_files(
        self, frame: dict[str, Any], *, timeout: float = 60.0
    ) -> dict[str, Any]:
        """Send a ``_host_files`` op on the live control channel and
        await its matching ``_host_files_resp`` (ADR 0006 M0). Works
        while idle — no pi involved. Raises DeviceOffline when the link
        dies before the answer."""
        req_id = frame.get("req") or uuid.uuid4().hex
        frame = {"type": "_host_files", "req": req_id, **frame}
        fut: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        self._file_waiters[req_id] = fut
        try:
            await self.send(frame)
            return await asyncio.wait_for(fut, timeout=timeout)
        except TimeoutError as exc:
            raise DeviceOffline(
                f"device {self.runner_name} did not answer the file request"
            ) from exc
        finally:
            self._file_waiters.pop(req_id, None)

    def dispatch(self, text: str) -> None:
        """One inbound frame from the device (endpoint read loop)."""
        import json

        try:
            rec = json.loads(text)
        except json.JSONDecodeError:
            self._on_line(text)  # not JSON: pi protocol line
            return
        ctype = rec.get("type") if isinstance(rec, dict) else None
        if ctype == "_host_files_resp":
            fut = self._file_waiters.get(str(rec.get("req", "")))
            if fut is not None and not fut.done():
                fut.set_result(rec)
        elif ctype == "_host_ready":
            self.pid = rec.get("pid")
            self.state = "active"
            if self._ready is not None and not self._ready.done():
                self._ready.set_result(None)
        elif ctype == "_host_stderr":
            line = str(rec.get("line", ""))
            self.stderr.append(line)
            if _DEBUG_STDERR:  # OCTAVE_PI_DEBUG_STDERR=1: live tail to server log
                log.warning("device pi[%s]: %s", self.runner_name, line)
        elif ctype == "_host_exit":
            self._finish(rec.get("code"), signal=rec.get("signal"))
        elif ctype is not None and str(ctype).startswith("_host_"):
            pass  # unknown control frame: ignore (forward compat)
        elif self.state == "active":
            self._on_line(text)
        # frames while idle/spawning that aren't control: dropped — pi
        # cannot talk before _host_ready or after _host_exit.

    def handle_disconnect(self) -> None:
        self._finish(None)

    def _finish(self, code: int | None, *, signal: str | None = None) -> None:
        self.exit_signal = signal
        was_live = self.state in ("spawning", "active")
        self.state = "idle"
        if self._ready is not None and not self._ready.done():
            self._ready.set_exception(
                DeviceOffline(f"device {self.runner_name} vanished")
            )
        self._ready = None
        for fut in list(self._file_waiters.values()):
            if not fut.done():
                fut.set_exception(
                    DeviceOffline(f"device {self.runner_name} vanished")
                )
        self._file_waiters.clear()
        if was_live:
            self._on_exit(code)


class DeviceRegistry:
    """Live device connections, keyed by runner id. Process-local: the
    WS endpoint and the runtime live in the same event loop."""

    def __init__(self) -> None:
        self._conns: dict[str, DeviceConnection] = {}

    def attach(self, runner_id: str, runner_name: str, ws: Any) -> DeviceConnection:
        previous = self._conns.get(runner_id)
        conn = DeviceConnection(runner_id, runner_name, ws)
        self._conns[runner_id] = conn
        if previous is not None:
            previous.handle_disconnect()  # reconnect replaces: old pi dies
        return conn

    def detach(self, conn: DeviceConnection) -> None:
        if self._conns.get(conn.runner_id) is conn:
            del self._conns[conn.runner_id]
        conn.handle_disconnect()

    def get(self, runner_id: str) -> DeviceConnection | None:
        return self._conns.get(runner_id)

    def is_online(self, runner_id: str) -> bool:
        return runner_id in self._conns


class DialInTransport:
    """PiTransport over an accepted device connection (same duck-type as
    WsTransport; the supervisor cannot tell the difference)."""

    def __init__(
        self,
        registry: DeviceRegistry,
        runner_id: str,
        runner_name: str,
        *,
        args: list[str],
        home: str,
    ) -> None:
        self._registry = registry
        self._runner_id = runner_id
        self._runner_name = runner_name
        self._args = args
        self._home = home
        self._conn: DeviceConnection | None = None
        self._on_line: LineCallback = lambda line: None
        self._on_exit: ExitCallback = lambda rc: None
        self._closed = False

    def set_callbacks(self, *, on_line: LineCallback, on_exit: ExitCallback) -> None:
        self._on_line = on_line
        self._on_exit = on_exit

    async def start(self) -> None:
        conn = self._registry.get(self._runner_id)
        if conn is None:
            raise DeviceOffline(
                f"device {self._runner_name!r} is offline — is the Octave "
                "host app running on that PC?"
            )
        conn.set_callbacks(on_line=self._on_line, on_exit=self._on_exit)
        await conn.spawn({"args": self._args, "home": self._home})
        self._conn = conn

    def write(self, record: dict[str, Any]) -> None:
        conn = self._conn
        if conn is None:
            raise RuntimeError("transport not started")
        # Fire-and-forget, mirroring WsTransport (request-driven flow).
        asyncio.get_running_loop().create_task(self._send(conn, record))

    async def _send(self, conn: DeviceConnection, record: dict[str, Any]) -> None:
        try:
            await conn.send(record)
        except DeviceOffline:
            pass  # read loop / disconnect reports the exit once

    async def close(self, grace: float = 30.0) -> None:
        self._closed = True
        if self._conn is not None:
            await self._conn.kill()

    @property
    def alive(self) -> bool:
        return (
            not self._closed
            and self._conn is not None
            and self._conn.state == "active"
        )

    @property
    def pid(self) -> int | None:
        return self._conn.pid if self._conn is not None else None

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._conn.stderr) if self._conn is not None else ()

    @property
    def exit_signal(self) -> str | None:
        """Signal that ended the last pi process (from the host's
        _host_exit frame; None on clean exit or older hosts)."""
        return self._conn.exit_signal if self._conn is not None else None

    def describe(self) -> str:
        return f"device:{self._runner_name}"


LineSink = Callable[[str], None]
