"""JSONL RPC client speaking the pi protocol over a :class:`PiTransport`.

Protocol (pi docs `rpc.md` — vendored knowledge, do not re-derive at call
sites):

- One JSON object per record. Framing splits **on LF only**; U+2028/U+2029
  are valid inside JSON strings and must not split records (the transport
  delivers raw lines; we parse).
- Commands we write carry an `id`; pi echoes it on a single `response`
  record (`success`, `data`/`error`). Everything else is a session event
  delivered to ``on_event``.
- ``extension_ui_response`` replies to an ``extension_ui_request`` by that
  request's id and produces no normal response. Field shape is per-method:
  ``confirm`` -> ``confirmed`` (bool), ``select``/``input`` -> ``value``.
  A wrong shape resolves falsy **silently** — shaping belongs to the hub
  translation module, never here (we pass fields through verbatim).

Transport-agnostic per ADR 0005: sandbox mode uses
:func:`PiRpcClient.for_subprocess`; personal-PC mode will use the ws
transport. Seed: ``~/pi-octave-spike/pi_client.py`` (Phase 0, PASS).
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Callable
from typing import Any

from .transport import PiTransport, SubprocessTransport

log = logging.getLogger(__name__)

EventCallback = Callable[[dict[str, Any]], None]


class PiRpcError(RuntimeError):
    """Command failure, timeout, or transport loss."""


class PiRpcClient:
    """Correlated command channel to one pi instance via a transport.

    Not thread-safe: bind to one asyncio event loop.
    """

    def __init__(
        self,
        transport: PiTransport,
        *,
        on_event: EventCallback = lambda ev: None,
        on_transport_exit: Callable[[int | None], None] | None = None,
    ) -> None:
        self._transport = transport
        self._on_event = on_event
        self._on_transport_exit = on_transport_exit
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._id_seq = itertools.count(1)
        self._started = False

    @classmethod
    def for_subprocess(
        cls,
        cmd: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        on_event: EventCallback = lambda ev: None,
    ) -> PiRpcClient:
        """Sandbox mode: pi as a local child process (ADR 0005)."""
        return cls(SubprocessTransport(cmd, env=env, cwd=cwd), on_event=on_event)

    # -- lifecycle ---------------------------------------------------------

    async def start(self, ready_timeout: float = 120.0) -> dict[str, Any]:
        """Open the transport and confirm the protocol is live via ``get_state``."""
        if self._started:
            raise PiRpcError("client already started")
        self._started = True
        self._transport.set_callbacks(on_line=self._on_line, on_exit=self._on_exit)
        await self._transport.start()
        try:
            return await self.request("get_state", timeout=ready_timeout)
        except PiRpcError:
            await self.close(grace=2.0)
            raise

    async def close(self, grace: float = 30.0) -> None:
        """Orderly shutdown via the transport, then fail all pending."""
        await self._transport.close(grace)
        self._fail_pending(PiRpcError("client closed"))

    @property
    def alive(self) -> bool:
        return self._transport.alive

    @property
    def pid(self) -> int | None:
        return self._transport.pid

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        return self._transport.stderr_tail

    def describe(self) -> str:
        return self._transport.describe()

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
        rid = f"req-{next(self._id_seq)}"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut
        self._transport.write({"id": rid, "type": command, **fields})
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

    async def prompt(
        self,
        message: str,
        timeout: float = 30.0,
        images: list[dict] | None = None,
        streaming_behavior: str | None = None,
    ) -> str:
        """Send a user prompt; returns the disposition (not the answer).

        ``"started"`` means run events will follow — completion is
        ``agent_settled`` on the event stream, never this response.
        ``"queued"`` means pi parked it for the running turn
        (``streaming_behavior``: "steer" | "followUp").

        ``images``: optional list of pi ``ImageContent`` objects
        (``{"type":"image","data":<base64>,"mimeType":...}``) forwarded
        verbatim to the RPC ``prompt`` command.
        """
        fields: dict[str, Any] = {"message": message}
        if images:
            fields["images"] = images
        if streaming_behavior is not None:
            fields["streamingBehavior"] = streaming_behavior
        data = await self.request("prompt", timeout=timeout, **fields)
        return (data or {}).get("disposition", "?")

    async def send_extension_ui_response(self, request_id: str, **fields: Any) -> None:
        """Reply to an ``extension_ui_request`` by its id.

        Field shape is per-method and must be produced by the caller's
        translation layer (see module docstring); passed verbatim here.
        """
        if not self.alive:
            raise PiRpcError("pi process not running")
        self._transport.write(
            {"type": "extension_ui_response", "id": request_id, **fields}
        )

    # -- plumbing ----------------------------------------------------------

    def _on_line(self, line: str) -> None:
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            # A corrupt record is pi's problem to notice, not ours to die
            # from — log and keep pumping.
            log.error("pi: malformed JSONL (%s): %.200r", exc, line)
            return
        if not isinstance(rec, dict):
            log.error("pi: non-object JSONL record: %.200r", line)
            return
        self._dispatch(rec)

    def _on_exit(self, returncode: int | None) -> None:
        self._fail_pending(PiRpcError("pi stdout EOF"))
        if self._on_transport_exit is not None:
            self._on_transport_exit(returncode)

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
