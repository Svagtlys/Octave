"""Speech-to-text bridge: browser mic → configured engine.

The engine does the actual work — Lemonade (and any OpenAI-compatible
server that follows) exposes ``POST {base}/audio/transcriptions`` with
whisper-family models registered. Octave proxies so the browser never
learns engine URLs or keys, size/type limits live in one place, and the
text lands in the composer *editable* (the client owns when to send).

Test seam: ``app.state.speech_transcriber`` (async callable
``(data: bytes, filename: str, model: str) -> str``).
"""

from __future__ import annotations

import logging
import os
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from octave.auth.deps import get_current_user
from octave.db.deps import get_db_session
from octave.db.models import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/speech", tags=["speech"])

MAX_BYTES = 12 * 1024 * 1024
"""A ~15 min webm clip; generous for dictation, cheap to enforce."""

DEFAULT_MODEL = "Whisper-Small"
"""Lemonade recipe id; override with OCTAVE_SPEECH_MODEL. Whisper-Small
loads beside a resident big model (slot rules) and is plenty for
dictation; Large-v3-Turbo is the accuracy option."""


class TranscriptionResponse(BaseModel):
    text: str


async def _engine_transcribe(
    session: AsyncSession, data: bytes, filename: str, model: str, ctype: str
) -> str:
    from octave.db.models import InferenceConfig

    row = await session.get(InferenceConfig, "default")
    if row is None or not row.base_url:
        raise HTTPException(
            status_code=503, detail="no inference engine configured (Appendix)"
        )
    headers = {"Authorization": f"Bearer {row.api_key}"} if row.api_key else {}
    verify = os.environ.get("OCTAVE_ENGINE_VERIFY_TLS", "0") == "1"
    try:
        async with httpx.AsyncClient(verify=verify, timeout=120.0) as client:
            r = await client.post(
                f"{row.base_url.rstrip('/')}/audio/transcriptions",
                headers=headers,
                files={"file": (filename, data, ctype or "audio/wav")},
                data={"model": model},
            )
        if r.status_code >= 400:
            detail = ""
            try:
                detail = str(r.json().get("error", {}).get("message", ""))[:200]
            except ValueError:
                pass
            raise HTTPException(
                status_code=502,
                detail=(
                    f"engine rejected the clip (HTTP {r.status_code}"
                    + (f": {detail})" if detail else ")")
                ),
            )
        return str(r.json().get("text", ""))
    except httpx.HTTPError as exc:
        logger.warning("speech transcription failed", exc_info=True)
        raise HTTPException(
            status_code=502, detail="engine unreachable for transcription"
        ) from exc


@router.post("/transcribe", response_model=TranscriptionResponse)
async def transcribe(
    request: Request,
    _user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    file: Annotated[UploadFile | None, Form()] = None,
    model: Annotated[str | None, Form()] = None,
) -> Any:
    """Transcribe one audio clip (mic recording). Auth: any logged-in user."""
    if file is None:
        raise HTTPException(status_code=422, detail="multipart 'file' field required")
    ctype = (file.content_type or "").lower()
    allowed = ctype.startswith("audio/") or ctype in (
        "video/webm",
        "application/octet-stream",
    )
    if ctype and not allowed:
        raise HTTPException(
            status_code=415, detail=f"unsupported audio type: {ctype}"
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="empty clip")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="clip too large (12 MB cap)")

    chosen = (model or os.environ.get("OCTAVE_SPEECH_MODEL") or DEFAULT_MODEL).strip()
    custom = getattr(request.app.state, "speech_transcriber", None)
    if custom is not None:
        text = await custom(data, file.filename or "clip.wav", chosen)
    else:
        text = await _engine_transcribe(
            session, data, file.filename or "clip.wav", chosen, ctype
        )
    cleaned = (text or "").strip()
    # Whisper backends answer silence with sentinel tokens (llama.cpp:
    # "[BLANK_AUDIO]"; others "(silence)"). They must never reach the
    # composer as dictated text.
    if cleaned.strip("[]() ").upper().replace("-", "_") in {"BLANK_AUDIO", "SILENCE", ""}:
        cleaned = ""
    return {"text": cleaned}
