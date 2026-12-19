"""Serving the built frontend from the API process (production layout).

Dev mode never touches this: vite serves the SPA and proxies /api + /ws.
The container build bakes ``frontend/dist`` into the image and sets
``OCTAVE_STATIC_DIR``; one origin then serves everything — no CORS, no
separate web server, same-origin WebSocket, and device-pairing URLs are
whatever host the browser actually used.

Registered after every API/WS router so real routes always win; unknown
``/api/*`` paths still answer JSON 404 instead of the SPA shell.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

log = logging.getLogger(__name__)


def mount_frontend(app: FastAPI, static_dir: str | None = None) -> bool:
    """Mount the SPA from ``$OCTAVE_STATIC_DIR`` (or an explicit path).

    Returns whether the mount happened (missing dir => API-only, warning).
    """
    raw = static_dir
    if raw is None:
        raw = os.environ.get("OCTAVE_STATIC_DIR", "")
    if not raw:
        return False
    root = Path(raw).resolve()
    index = root / "index.html"
    if not index.is_file():
        log.warning("OCTAVE_STATIC_DIR=%s has no index.html; frontend not served", root)
        return False

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="not found")
        if full_path == "ws" or full_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="not found")
        if full_path:
            candidate = (root / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(root):
                return FileResponse(candidate)
        return FileResponse(index)

    log.info("serving frontend from %s", root)
    return True
