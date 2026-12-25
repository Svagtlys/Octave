"""Dial-in device connections: registry + transport (pairing flow).

The NAT-friendly direction of ADR 0005: the PC runs the Octave host app,
which dials OUT to ``/ws/pi-host`` and keeps one long-lived control
connection per device. When Octave needs a pi, it sends a spawn frame on
that socket and the device runs its *locally installed* pi — Octave owns
the args and the config bundle; the device owns the process and its own
disk.

Multi-session (v2)
------------------
One socket carries *several* pi processes (one per Octave chat). Every
frame is tagged with a session key ``sid`` (the ``--session-id`` Octave
nominates) so both ends demux to the right child. Hosts that predate this
send no ``sid`` and no ``_host_hello``; they are driven in the legacy
single-session way (one pi per device) for backward compatibility — see
:meth:`DeviceConnection.dispatch`.

Wire protocol (JSONL, same control frames as ``host.py``):

    Octave -> device : {"type":"octave_spawn","sid":S,"args":[...],"home":H}
    Octave -> device : {"type":"octave_data","sid":S,"line":"<pi jsonl>"}
    Octave -> device : {"type":"octave_kill","sid":S}
    device -> Octave : {"type":"_host_hello","multi":true}
    device -> Octave : {"type":"_host_ready","sid":S,"pid":123}
    device -> Octave : {"type":"_host_data","sid":S,"line":"<pi jsonl>"}
    device -> Octave : {"type":"_host_stderr","sid":S,"line":"..."}
    device -> Octave : {"type":"_host_exit","sid":S,"code":0}

    (legacy hosts omit ``sid``/``_host_hello`` and pipe pi's RPC JSONL
    verbatim, in both directions, over a single implicit session)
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

#: Key for the implicit legacy session (hosts that never send a ``sid``).
_LEGACY = ""


class DeviceBusy(Exception):
    """A second pi was requested on a legacy host that still runs one."""


class DeviceOffline(Exception):
    """No live control connection for this device."""


class _Sess:
    """Per-session state on a device connection (one pi process)."""

    __slots__ = ("state", "pid", "stderr", "exit_signal", "ready", "on_line", "on_exit")

    def __init__(self) -> None:
        self.state = "idle"  # idle | spawning | active
        self.pid: int | None = None
        self.stderr: deque[str] = deque(maxlen=_STDERR_TAIL)
        self.exit_signal: str | None = None
        self.ready: asyncio.Future[None] | None = None
        self.on_line: LineCallback = lambda line: None
        self.on_exit: ExitCallback = lambda rc: None


class DeviceConnection:
    """One live device socket multiplexing zero or more pi sessions.

    The endpoint (routes/devices.py) feeds it frames; each session's
    transport subscribes for the duration of one pi process. Unknown
    frames are ignored (forward-compatible: devices may add status frames
    later). Legacy hosts (no ``sid``/``_host_hello``) collapse to a single
    implicit session."""

    def __init__(self, runner_id: str, runner_name: str, ws: Any) -> None:
        self.runner_id = runner_id
        self.runner_name = runner_name
        self.ws = ws
        self.multi = False  # host announced multi-session support
        self._sess: dict[str, _Sess] = {}
        self._send_lock = asyncio.Lock()
        self._file_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}

    # -- session addressing ---------------------------------------------------

    def _get(self, sid: str) -> _Sess:
        sess = self._sess.get(sid)
        if sess is None:
            sess = _Sess()
            self._sess[sid] = sess
        return sess

    def _primary(self) -> _Sess | None:
        """The session legacy readers (``state``/``pid``/``stderr``) see:
        the implicit ``_LEGACY`` slot if present, else the sole session."""
        if self._LEGACY_present():
            return self._sess[_LEGACY]
        if len(self._sess) == 1:
            return next(iter(self._sess.values()))
        return None

    def _LEGACY_present(self) -> bool:
        return _LEGACY in self._sess

    # -- legacy (single-session) API, kept for older callers/tests ----------

    def set_callbacks(self, *, on_line: LineCallback, on_exit: ExitCallback) -> None:
        sess = self._get(_LEGACY)
        sess.on_line = on_line
        sess.on_exit = on_exit

    @property
    def state(self) -> str:
        sess = self._primary()
        return sess.state if sess is not None else "idle"

    @property
    def pid(self) -> int | None:
        sess = self._primary()
        return sess.pid if sess is not None else None

    @property
    def stderr(self) -> deque[str]:
        sess = self._primary()
        return sess.stderr if sess is not None else deque(maxlen=_STDERR_TAIL)

    @property
    def exit_signal(self) -> str | None:
        sess = self._primary()
        return sess.exit_signal if sess is not None else None

    # -- multi-session API ----------------------------------------------------

    def set_session(
        self, sid: str, *, on_line: LineCallback, on_exit: ExitCallback
    ) -> None:
        sess = self._get(sid)
        sess.on_line = on_line
        sess.on_exit = on_exit

    def session_state(self, sid: str) -> str:
        sess = self._sess.get(sid)
        return sess.state if sess is not None else "idle"

    def session_pid(self, sid: str) -> int | None:
        sess = self._sess.get(sid)
        return sess.pid if sess is not None else None

    def session_stderr(self, sid: str) -> tuple[str, ...]:
        sess = self._sess.get(sid)
        return tuple(sess.stderr) if sess is not None else ()

    def session_exit_signal(self, sid: str) -> str | None:
        sess = self._sess.get(sid)
        return sess.exit_signal if sess is not None else None

    # -- outbound -------------------------------------------------------------

    async def send(self, record: dict[str, Any]) -> None:
        async with self._send_lock:
            import json

            try:
                await self.ws.send_text(json.dumps(record))
            except (RuntimeError, OSError):  # socket died mid-write
                self.handle_disconnect()
                raise DeviceOffline(f"device {self.runner_name} died mid-write")

    async def spawn(self, frame: SpawnFrame, *, sid: str = _LEGACY) -> None:
        """Spawn one pi for ``sid``. On a legacy host (not ``multi``) a
        second concurrent spawn is refused with :class:`DeviceBusy` — the
        old runner-mutex behavior."""
        if not self.multi:
            for other, sess in self._sess.items():
                if other != sid and sess.state in ("spawning", "active"):
                    raise DeviceBusy(
                        f"device {self.runner_name} is busy (one pi per device)"
                    )
        sess = self._get(sid)
        if sess.state in ("spawning", "active"):
            raise DeviceBusy(f"session {sid!r} is already running")
        sess.state = "spawning"
        sess.pid = None
        sess.exit_signal = None
        sess.stderr.clear()
        sess.ready = asyncio.get_running_loop().create_future()
        await self.send({"type": "octave_spawn", "sid": sid, **frame})
        assert sess.ready is not None
        try:
            await asyncio.wait_for(sess.ready, timeout=SPAWN_TIMEOUT)
        except TimeoutError as exc:
            sess.state = "idle"
            sess.ready = None
            raise DeviceOffline(
                f"device {self.runner_name} did not answer the spawn request"
            ) from exc

    async def kill(self, sid: str = _LEGACY) -> None:
        sess = self._sess.get(sid)
        if sess is not None and sess.state in ("spawning", "active"):
            try:
                await self.send({"type": "octave_kill", "sid": sid})
            except DeviceOffline:
                pass

    async def kill_all(self) -> None:
        for sid in list(self._sess):
            await self.kill(sid)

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

    # -- inbound --------------------------------------------------------------

    def _route(self, sid: Any) -> _Sess | None:
        """Pick the target session for an inbound frame. A tagged frame
        (multi host) uses its ``sid``; an untagged frame (legacy host) uses
        the implicit slot, or the sole session if there is exactly one."""
        if isinstance(sid, str) and sid:
            return self._sess.get(sid)
        if _LEGACY in self._sess:
            return self._sess[_LEGACY]
        if len(self._sess) == 1:
            return next(iter(self._sess.values()))
        return None

    def dispatch(self, text: str) -> None:
        """One inbound frame from the device (endpoint read loop)."""
        import json

        try:
            rec = json.loads(text)
        except json.JSONDecodeError:
            sess = self._route(None)
            if sess is not None and sess.state == "active":
                sess.on_line(text)  # legacy raw pi line
            return
        if not isinstance(rec, dict):
            return
        ctype = rec.get("type")
        sid = rec.get("sid")
        if ctype == "_host_hello":
            self.multi = bool(rec.get("multi"))
        elif ctype == "_host_files_resp":
            fut = self._file_waiters.get(str(rec.get("req", "")))
            if fut is not None and not fut.done():
                fut.set_result(rec)
        elif ctype in ("_host_ready", "_host_stderr", "_host_data", "_host_exit"):
            sess = self._route(sid)
            if sess is None:
                return
            if ctype == "_host_ready":
                sess.pid = rec.get("pid")
                sess.state = "active"
                if sess.ready is not None and not sess.ready.done():
                    sess.ready.set_result(None)
            elif ctype == "_host_stderr":
                line = str(rec.get("line", ""))
                sess.stderr.append(line)
                if _DEBUG_STDERR:  # OCTAVE_PI_DEBUG_STDERR=1: live tail to server log
                    log.warning("device pi[%s/%s]: %s", self.runner_name, sid, line)
            elif ctype == "_host_data":
                if sess.state == "active":
                    sess.on_line(str(rec.get("line", "")))
            else:  # _host_exit
                self._finish_sess(sid or _LEGACY, rec.get("code"), signal=rec.get("signal"))
        elif ctype is not None and str(ctype).startswith("_host_"):
            pass  # unknown control frame: ignore (forward compat)
        else:
            # Not a control frame: a pi JSON line (legacy hosts send these
            # raw; a multi host wraps them in _host_data above).
            sess = self._route(sid)
            if sess is not None and sess.state == "active":
                sess.on_line(text)

    def handle_disconnect(self) -> None:
        for sid in list(self._sess):
            self._finish_sess(sid, None)

    def _finish_sess(self, sid: str, code: int | None, *, signal: str | None = None) -> None:
        sess = self._sess.get(sid)
        if sess is None:
            return
        sess.exit_signal = signal
        was_live = sess.state in ("spawning", "active")
        sess.state = "idle"
        if sess.ready is not None and not sess.ready.done():
            sess.ready.set_exception(
                DeviceOffline(f"device {self.runner_name} vanished")
            )
        sess.ready = None
        self._sess.pop(sid, None)
        if was_live:
            sess.on_exit(code)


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
            previous.handle_disconnect()  # reconnect replaces: old pis die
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
    """PiTransport over one *session* of an accepted device connection
    (same duck-type as WsTransport; the supervisor cannot tell the
    difference). Several of these share a single :class:`DeviceConnection`
    when the host advertises multi-session support."""

    def __init__(
        self,
        registry: DeviceRegistry,
        runner_id: str,
        runner_name: str,
        *,
        args: list[str],
        home: str,
        sid: str = _LEGACY,
    ) -> None:
        self._registry = registry
        self._runner_id = runner_id
        self._runner_name = runner_name
        self._args = args
        self._home = home
        self._sid = sid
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
        conn.set_session(self._sid, on_line=self._on_line, on_exit=self._on_exit)
        await conn.spawn({"args": self._args, "home": self._home}, sid=self._sid)
        self._conn = conn

    def write(self, record: dict[str, Any]) -> None:
        conn = self._conn
        if conn is None:
            raise RuntimeError("transport not started")
        import json

        if conn.multi:
            payload = {"type": "octave_data", "sid": self._sid, "line": json.dumps(record)}
        else:
            payload = record  # legacy host: raw pi JSONL
        # Fire-and-forget, mirroring WsTransport (request-driven flow).
        asyncio.get_running_loop().create_task(self._send(conn, payload))

    async def _send(self, conn: DeviceConnection, record: dict[str, Any]) -> None:
        try:
            await conn.send(record)
        except DeviceOffline:
            pass  # read loop / disconnect reports the exit once

    async def close(self, grace: float = 30.0) -> None:
        self._closed = True
        if self._conn is not None:
            await self._conn.kill(self._sid)

    @property
    def alive(self) -> bool:
        return (
            not self._closed
            and self._conn is not None
            and self._conn.session_state(self._sid) == "active"
        )

    @property
    def pid(self) -> int | None:
        return self._conn.session_pid(self._sid) if self._conn is not None else None

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return self._conn.session_stderr(self._sid) if self._conn is not None else ()

    @property
    def exit_signal(self) -> str | None:
        """Signal that ended this session's pi process (from the host's
        _host_exit frame; None on clean exit or older hosts)."""
        return self._conn.session_exit_signal(self._sid) if self._conn is not None else None

    def describe(self) -> str:
        return f"device:{self._runner_name}"


LineSink = Callable[[str], None]
