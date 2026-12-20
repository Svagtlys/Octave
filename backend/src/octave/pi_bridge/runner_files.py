"""Server-side file ops against remote runners (ADR 0006 M1).

One call surface over both runner kinds:

- **device** (dial-in): rides the live ``DeviceConnection`` control
  channel via ``request_files`` — no pi child involved.
- **dial** (Octave dials out): a one-shot WebSocket to the daemon with
  ``?role=files``; the daemon answers without spawning pi.

``home`` names the user's pi home and is only meaningful for device
runners (sessions live under ``homes/<home>/sessions`` there); the
dial daemon has a single configured sessions dir.

Errors surface as :class:`RunnerFileError` carrying the daemon's
``reason`` string (``not_found`` / ``diverged`` / ``local_newer`` /
``bad_header`` / ``offline`` ...).
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

log = logging.getLogger(__name__)

_LOCAL_REASONS = ("not_found", "diverged", "local_newer", "bad_header")


class RunnerFileError(RuntimeError):
    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or f"runner file op failed: {reason}")


class RunnerFiles:
    """Duck-typed deps so the whole surface is unit-testable:
    ``device_registry.get(runner_id) -> DeviceConnection | None`` and
    ``ws_connect(url, **kw) -> ws`` (defaults to ``websockets.connect``)."""

    def __init__(
        self,
        device_registry: Any = None,
        *,
        ws_connect: Any = None,
        timeout: float = 60.0,
    ) -> None:
        self._registry = device_registry
        self._connect = ws_connect
        self._timeout = timeout

    async def call(self, runner: Any, op: str, args: dict[str, Any]) -> dict:
        if getattr(runner, "kind", "dial") == "device":
            return await self._call_device(runner, op, args)
        return await self._call_dial(runner, op, args)

    async def export(self, runner: Any, pi_session_id: str, *, home: str = "") -> bytes:
        """Session bytes; None if the runner has no such file."""
        args: dict[str, Any] = {"pi_session_id": pi_session_id}
        if home:
            args["home"] = home
        resp = await self.call(runner, "export", args)
        if not resp.get("ok"):
            reason = str(resp.get("reason", ""))
            if reason == "not_found":
                return None  # type: ignore[return-value]
            raise RunnerFileError(reason or "export_failed")
        return base64.b64decode(resp.get("data_b64", "") or "")

    async def import_(
        self, runner: Any, pi_session_id: str, data: bytes, *, home: str = ""
    ) -> dict:
        """Apply bytes on the runner. Returns the response record:
        ``ok`` with ``applied``/``reason`` (``identical`` /
        ``local_newer`` / ``diverged`` / ``bad_header``)."""
        args = {
            "pi_session_id": pi_session_id,
            "data_b64": base64.b64encode(data).decode(),
        }
        if home:
            args["home"] = home
        return await self.call(runner, "import", args)

    # -- per-kind transports --------------------------------------------------

    async def _call_device(self, runner: Any, op: str, args: dict) -> dict:
        if self._registry is None:
            raise RunnerFileError("offline", "no device registry (device runtime off)")
        conn = self._registry.get(runner.id)
        if conn is None:
            raise RunnerFileError("offline", f"device {runner.name} is offline")
        return await conn.request_files({"op": op, **args}, timeout=self._timeout)

    async def _call_dial(self, runner: Any, op: str, args: dict) -> dict:
        import asyncio

        if self._connect is None:
            import websockets

            self._connect = websockets.connect
        req_id = secrets.token_hex(8)
        ws = await self._connect(
            _files_url(runner.endpoint),
            additional_headers={"Authorization": f"Bearer {runner.bearer_token}"},
            open_timeout=min(10.0, self._timeout),
            max_size=64 * 1024 * 1024,
        )
        try:
            await ws.send(
                json.dumps({"type": "_host_files", "req": req_id, "op": op, **args})
            )
            async def _await_resp() -> dict:
                async for raw in ws:
                    try:
                        rec = json.loads(raw)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if (
                        isinstance(rec, dict)
                        and rec.get("type") == "_host_files_resp"
                        and rec.get("req") == req_id
                    ):
                        return rec
                raise RunnerFileError("offline", "files channel closed mid-request")

            return await asyncio.wait_for(_await_resp(), timeout=self._timeout)
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001 - close is best-effort
                pass


def _files_url(endpoint: str) -> str:
    """Daemon endpoint + ``role=files`` (preserving any existing query)."""
    parts = urlparse(endpoint)
    query = parse_qs(parts.query)
    query["role"] = ["files"]
    flat = "&".join(f"{k}={v[0]}" for k, v in query.items())
    return urlunparse(parts._replace(query=flat))
