import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from octave.db.lifespan import db_lifespan
from octave.middleware import LogRequestMiddleware, add_cors, add_error_handlers
from octave.pi_bridge.lifespan import pi_lifespan
from octave.routes.agents import router as agents_router
from octave.routes.auth import router as auth_router
from octave.routes.automations import router as automations_router
from octave.routes.devices import router as devices_router
from octave.routes.devices import ws_router as pi_host_ws_router
from octave.routes.files import router as files_router
from octave.routes.frontend import mount_frontend
from octave.routes.health import router as health_router
from octave.routes.mcp_servers import router as mcp_servers_router
from octave.routes.notebooks import router as notebooks_router
from octave.routes.oidc import router as oidc_router
from octave.routes.runners import router as runners_router
from octave.routes.sessions import router as sessions_router
from octave.routes.settings_inference import router as settings_inference_router
from octave.routes.settings_mcp import router as settings_mcp_router
from octave.routes.speech import router as speech_router
from octave.routes.stickies import router as stickies_router
from octave.routes.summaries import router as summaries_router
from octave.websocket.connection import router as ws_router

AppLifespan = Callable[[FastAPI], AbstractAsyncContextManager[None, bool | None]]
"""A lifespan callable: async context factory taking the app."""


# Alembic's fileConfig(alembic.ini) runs at startup inside db_lifespan and
# pins the root logger to WARN. Pin the octave subtree to INFO so plane logs
# (MCP fleet summary, server state transitions) propagate to the root's
# handler regardless: an explicit level on this logger wins over inherited
# effective levels, and propagation does not re-filter at the root.
logging.getLogger("octave").setLevel(logging.INFO)


def compose_lifespans(*lifespans: AppLifespan) -> AppLifespan:
    """Compose lifespans: enter in order, exit in reverse (stack semantics)."""

    @asynccontextmanager
    async def _composed(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for lifespan in lifespans:
                await stack.enter_async_context(lifespan(app))
            yield

    return _composed


app = FastAPI(
    title="Octave Backend",
    lifespan=compose_lifespans(db_lifespan, pi_lifespan),
)

# Middleware
add_cors(app)
add_error_handlers(app)
app.add_middleware(LogRequestMiddleware)

# Routes
app.include_router(health_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(oidc_router, prefix="/api")
app.include_router(agents_router, prefix="/api")
app.include_router(mcp_servers_router, prefix="/api")
app.include_router(sessions_router, prefix="/api")
app.include_router(automations_router, prefix="/api")
app.include_router(runners_router, prefix="/api")
app.include_router(settings_inference_router, prefix="/api")
app.include_router(settings_mcp_router, prefix="/api")
app.include_router(summaries_router, prefix="/api")
app.include_router(devices_router, prefix="/api")
app.include_router(files_router, prefix="/api")
app.include_router(notebooks_router, prefix="/api")
app.include_router(stickies_router, prefix="/api")
app.include_router(speech_router, prefix="/api")
app.include_router(ws_router)
app.include_router(pi_host_ws_router)


# -- frontend (production container build) --------------------------------------
# When OCTAVE_STATIC_DIR points at a built SPA (frontend/dist), the UI is
# served from the same origin as the API: one port, no CORS, same-origin WS,
# and pair-time URLs work from any host. Unset (dev) => no-op; dev keeps the
# vite proxy. See octave.routes.frontend.
mount_frontend(app)
