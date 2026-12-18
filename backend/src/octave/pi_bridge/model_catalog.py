"""The model catalog, answered by pi (Phase 5).

``GET /settings/inference/models`` used to mean "Octave speaks OpenAI to
your engine". Now pi owns provider config (models.json, local-models
discovery, OAuth), so the honest source of "which models can we run" is
pi's ``get_available_models`` RPC. We spawn a THROWAWAY pi — a fresh
home rendered from the template plus the current inference row's
``local-models.json`` — ask once, and terminate. ~350ms measured; the
live per-user homes are never touched (a second process against a
running home is a race we refuse to take).

The response is pi's ModelInfo shape (docs/rpc.md): id, name, api,
provider, baseUrl, reasoning, input[], contextWindow, maxTokens, cost.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path
from typing import Any

__all__ = ["ModelCatalogError", "list_models_via_pi"]

logger = logging.getLogger(__name__)


class ModelCatalogError(Exception):
    """pi failed to answer (missing binary, crash, bad JSON, timeout)."""


async def list_models_via_pi(
    pi_bin: str,
    home_dir: Path,
    *,
    home_env: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> list[dict[str, Any]]:
    """Ask a throwaway pi (rpc mode) for its model catalog, once.

    ``home_dir`` must be a complete pi home (template files + projected
    local-models.json); ``home_env`` is the home's env overlay from
    ``PiHomePaths.env()``. The process is terminated in all paths.
    """
    env = {**os.environ, **(home_env or {})}
    try:
        proc = await asyncio.create_subprocess_exec(
            pi_bin,
            "--mode",
            "rpc",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=str(home_dir),
            env=env,
        )
    except OSError as exc:
        raise ModelCatalogError(f"cannot spawn pi for the catalog: {exc}") from exc

    request = {"type": "get_available_models", "id": "octave-catalog"}
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write((json.dumps(request) + "\n").encode())
        await proc.stdin.drain()
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise ModelCatalogError("pi did not answer get_available_models")
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), remaining)
            except TimeoutError as exc:
                raise ModelCatalogError(
                    "timed out waiting for the pi model catalog"
                ) from exc
            if not raw:  # stdout closed: pi died
                raise ModelCatalogError("pi exited before answering the catalog")
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue  # stray non-JSON line (extension chatter)
            if msg.get("id") != request["id"]:
                continue
            if not msg.get("success", False):
                raise ModelCatalogError(
                    str(msg.get("error") or "pi rejected get_available_models")
                )
            data = msg.get("data") or {}
            models = data.get("models") if isinstance(data, dict) else data
            if not isinstance(models, list):
                raise ModelCatalogError(
                    "unexpected get_available_models payload shape"
                )
            return [m for m in models if isinstance(m, dict)]
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=5)
