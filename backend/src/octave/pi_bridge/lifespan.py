"""pi runtime lifespan (swap P1-7).

Disabled (default) = no-op: the legacy in-house path stays authoritative
and nothing is validated. Enabled = fail-fast: template dir and home
root must exist at startup — a half-configured runtime at first message
is worse than a dead startup.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from octave.websocket.hub import get_hub

from .config import PiRuntimeSettings
from .device_registry import DeviceRegistry
from .mcp_render import MCP_JSON_NAME
from .pihome import (
    DEFAULT_SECRET_FILES,
    DEFAULT_TEMPLATE_FILES,
    GATE_POLICY_NAME,
    PihomeRenderer,
)
from .runtime import PiRuntime

log = logging.getLogger(__name__)


@asynccontextmanager
async def pi_lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = PiRuntimeSettings()
    app.state.pi_runtime_settings = settings
    if not settings.runtime_enabled:
        yield
        return

    if not settings.template_dir or not Path(settings.template_dir).is_dir():
        raise RuntimeError(
            "OCTAVE_PI_RUNTIME is enabled but OCTAVE_PI_TEMPLATE_DIR is "
            f"missing or not a directory: {settings.template_dir!r}"
        )
    if not settings.home_root:
        raise RuntimeError(
            "OCTAVE_PI_RUNTIME is enabled but OCTAVE_PI_HOME_ROOT is unset"
        )
    renderer = PihomeRenderer(
        base_dir=Path(settings.home_root),
        template_dir=Path(settings.template_dir),
        shared_extensions_dir=(
            Path(settings.extensions_dir) if settings.extensions_dir else None
        ),
        shared_npm_dir=Path(settings.npm_dir) if settings.npm_dir else None,
        # octave-gate.json: policy the gate extension reads at session start.
        template_files=DEFAULT_TEMPLATE_FILES + (GATE_POLICY_NAME,),
        # mcp.json carries env/header secrets -> 0600 like auth.json.
        secret_files=DEFAULT_SECRET_FILES | {MCP_JSON_NAME},
    )
    registry = DeviceRegistry()
    app.state.pi_device_registry = registry
    app.state.pi_renderer = renderer
    runtime = PiRuntime(
        settings=settings,
        session_factory=app.state.db_session_factory,
        renderer=renderer,
        adapter=getattr(app.state, "db_adapter", None),
        device_registry=registry,
    )
    runtime.attach_broadcast(get_hub(app).broadcast)
    app.state.pi_runtime = runtime
    await runtime.start()
    log.info("pi runtime enabled (bin=%s, homes=%s)", settings.bin, settings.home_root)
    try:
        yield
    finally:
        await runtime.shutdown()
