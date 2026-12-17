"""WebSocket transport: connect to a pi-host daemon on another machine.

Counterpart of :mod:`octave.pi_bridge.host` (ADR 0005, personal-PC mode).
Control frames (``_host_ready``/``_host_stderr``/``_host_exit``) are
consumed here — the client only ever sees pi's own protocol lines. A
dropped connection without ``_host_exit`` reports ``on_exit(None)``
(unknown cause: laptop slept, tunnel died).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

from .transport import _STDERR_TAIL, ExitCallback, LineCallback

log = logging.getLogger(__name__)

_CONTROL_PREFIX = "_host_"


class WsTransport:
    """JSONL record pipe to a remote pi via the pi-host daemon."""

    def __init__(
        self,
        url: str,
        *,
        token: str,
        open_timeout: float = 15.0,
        ping_interval: float = 20.0,
        ping_timeout: float = 20.0,
    ) -> None:
        self._url = url
        self._token = token
        self._open_timeout = open_timeout
        self._ping_interval = ping_interval
        self._ping_timeout = ping_timeout
        self._on_line: LineCallback = lambda line: None
        self._on_exit: ExitCallback = lambda rc: None
        self._ws: Any = None
        self._reader: asyncio.Task[None] | None = None
        self._stderr: deque[str] = deque(maxlen=_STDERR_TAIL)
        self._pid: int | None = None
        self._exited = False
        self._closing = False

    def set_callbacks(
        self, *, on_line: LineCallback, on_exit: ExitCallback
    ) -> None:
        self._on_line = on_line
        self._on_exit = on_exit

    async def start(self) -> None:
        if self._ws is not None:
            raise RuntimeError("transport already started")
        self._ws = await websockets.connect(
            self._url,
            additional_headers={"Authorization": f"Bearer {self._token}"},
            open_timeout=self._open_timeout,
            ping_interval=self._ping_interval,
            ping_timeout=self._ping_timeout,
            max_size=64 * 1024 * 1024,
        )
        self._reader = asyncio.create_task(self._read_loop())

    def write(self, record: dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("transport not started")
        # Fire-and-forget send scheduled on the loop; backpressure handled
        # by websockets' own write buffer (pi-side flow is request-driven).
        asyncio.get_running_loop().create_task(self._ws.send(json.dumps(record)))

    async def close(self, grace: float = 30.0) -> None:
        self._closing = True
        if self._ws is not None:
            try:
                await asyncio.wait_for(self._ws.close(), grace)
            except (TimeoutError, ConnectionClosed, OSError):
                pass
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None

    @property
    def alive(self) -> bool:
        return (
            self._ws is not None
            and not self._exited
            and not self._closing
        )

    @property
    def pid(self) -> int | None:
        return self._pid

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return tuple(self._stderr)

    def describe(self) -> str:
        return f"pi-host@{self._url}"

    # -- internals -----------------------------------------------------------

    async def _read_loop(self) -> None:
        try:
            async for message in self._ws:
                text = message if isinstance(message, str) else message.decode()
                if not text:
                    continue
                if self._is_control(text):
                    self._handle_control(text)
                else:
                    self._on_line(text)
        except (ConnectionClosed, OSError, asyncio.CancelledError):
            pass
        # Reader ended: either the daemon closed/exit was announced
        # (_exited already set), we're closing deliberately, or the
        # connection dropped — report the unknown cause exactly once.
        if not self._exited and not self._closing:
            self._exited = True
            self._on_exit(None)

    def _is_control(self, text: str) -> bool:
        return text.startswith('{"type":"_host_') or text.startswith(
            '{"type": "_host_'
        )

    def _handle_control(self, text: str) -> None:
        try:
            rec = json.loads(text)
        except json.JSONDecodeError:
            self._on_line(text)  # prefix false-positive; deliver as-is
            return
        ctype = rec.get("type", "")
        if not isinstance(ctype, str) or not ctype.startswith(_CONTROL_PREFIX):
            self._on_line(text)  # not ours; deliver as protocol line
            return
        if ctype == "_host_ready":
            self._pid = rec.get("pid")
        elif ctype == "_host_stderr":
            self._stderr.append(str(rec.get("line", "")))
        elif ctype == "_host_exit" and not self._exited:
            self._exited = True
            self._on_exit(rec.get("code"))
