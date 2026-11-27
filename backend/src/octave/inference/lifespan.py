"""App lifespan for the inference engine (issues #60, #57).

Boot precedence: the saved ``inference_config`` row wins; no row — or a row
naming an unresolvable adapter — falls back to env ``InferenceSettings``.
The MCP skip-corrupt-row posture: Octave never bricks on a bad saved config.
Hot-swapped adapters are retired (not closed) by the settings routes and
closed here at shutdown, so in-flight turns finish on their engine.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from octave.inference.config import AdapterConfig, InferenceSettings
from octave.inference.config_store import InferenceConfigStore
from octave.inference.errors import AdapterError
from octave.inference.registry import default_registry

__all__ = ["inference_lifespan", "resolve_boot_config"]

logger = logging.getLogger(__name__)


async def resolve_boot_config(app: FastAPI) -> AdapterConfig:
    """Saved DB row > env settings. Unresolvable saved adapter: warn + env.

    Public for direct testing; the lifespan is otherwise a thin publisher.
    """
    factory = getattr(app.state, "db_session_factory", None)
    if factory is not None:
        async with factory() as session:
            entry = await InferenceConfigStore(session).get()
        if entry is not None:
            try:
                default_registry.resolve(entry.adapter)
            except AdapterError:
                logger.warning(
                    "saved inference adapter %r is unresolvable; "
                    "falling back to env settings",
                    entry.adapter,
                )
            else:
                return entry.to_adapter_config()
    return InferenceSettings().to_adapter_config()


@asynccontextmanager
async def inference_lifespan(app: FastAPI) -> AsyncIterator[None]:
    config = await resolve_boot_config(app)
    adapter = default_registry.create(config)
    app.state.inference_adapter = adapter
    app.state.inference_adapter_name = config.adapter
    app.state.inference_adapter_retired = []
    logger.info("inference adapter ready: %s", config.adapter)
    try:
        yield
    finally:
        await adapter.aclose()
        for retired in app.state.inference_adapter_retired:
            await retired.aclose()
