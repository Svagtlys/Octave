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
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, UploadFile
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

DEFAULT_TTS_MODEL = "kokoro-v1"
"""Text-to-speech recipe (Lemonade, kokoro-onnx). ~80MB, runs in its own
slot beside a resident big model (verified) — evicts nothing. Override
with OCTAVE_TTS_MODEL."""

DEFAULT_TTS_VOICE = "af_heart"
"""Kokoro voice id. Names are <lang><gender>_<name>; a curated set lives
in VOICES for the picker, but the engine accepts any it ships."""

VOICES: tuple[dict[str, str], ...] = (
    {"id": "af_heart", "label": "Heart (en-US, warm)"},
    {"id": "af_nova", "label": "Nova (en-US, bright)"},
    {"id": "am_michael", "label": "Michael (en-US, low)"},
    {"id": "bf_alice", "label": "Alice (en-GB, warm)"},
    {"id": "bm_daniel", "label": "Daniel (en-GB, low)"},
)
"""Voices surfaced in Settings. The engine accepts any kokoro id, these
are just the curated defaults so the picker isn't a wall of slugs."""

MAX_TTS_CHARS = 8000
"""Upper bound per synth request. A whole chat reply fits well under
this; it keeps a runaway auto-read from pegging the TTS slot."""


class TranscriptionResponse(BaseModel):
    text: str


class SynthesizeBody(BaseModel):
    text: str
    voice: str | None = None
    model: str | None = None


class VoicesResponse(BaseModel):
    voices: list[dict[str, str]]
    default_voice: str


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


def _strip_markdown(text: str) -> str:
    """Markdown → speakable prose. The engine reads EVERYTHING literally,
    so `# Heading` came out as "hash heading" and code fences droned on.
    Best-effort: drop code, unwrap links, shed emphasis/list/table marks.
    Idempotent-ish and never raises — worst case the original text."""
    import re

    try:
        t = text
        # fenced code blocks (with optional lang) → drop the body entirely
        t = re.sub(r"```[\w+-]*\n.*?```", " ", t, flags=re.DOTALL)
        t = re.sub(r"~~~[\w+-]*\n.*?~~~", " ", t, flags=re.DOTALL)
        # images ![alt](url) → drop; links [text](url) → text
        t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
        t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
        t = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", t)  # reference links
        # inline code / bold / italic / strike → keep the words, shed marks
        t = re.sub(r"`([^`]*)`", r"\1", t)
        t = re.sub(r"\*\*(.+?)\*\*", r"\1", t, flags=re.DOTALL)
        t = re.sub(r"__(.+?)__", r"\1", t, flags=re.DOTALL)
        t = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])", r"\1", t, flags=re.DOTALL)
        t = re.sub(r"~~(.+?)~~", r"\1", t, flags=re.DOTALL)
        # block-level line prefixes: headings, blockquotes, list bullets
        lines = []
        for ln in t.splitlines():
            ln = re.sub(r"^\s{0,3}#{1,6}\s+", "", ln)  # heading hashes
            ln = re.sub(r"^\s{0,3}>+\s?", "", ln)  # blockquote
            ln = re.sub(r"^\s*[-*+]\s+", "", ln)  # bullet
            ln = re.sub(r"^\s*\d+[.)]\s+", "", ln)  # ordered list
            # table separator rows (|---|:--:|) and pipes → prose
            if re.fullmatch(r"\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*", ln):
                continue
            ln = ln.replace("|", " , ") if ln.strip().startswith("|") else ln
            lines.append(ln)
        t = "\n".join(lines)
        # horizontal rules + stray html tags
        t = re.sub(r"^\s*([-*_])(\s*\1){2,}\s*$", "", t, flags=re.MULTILINE)
        t = re.sub(r"</?[a-zA-Z][^>]*>", " ", t)
        # collapse runs of spaces (keep newlines: they are natural pauses)
        t = re.sub(r"[ \t]+", " ", t)
        t = re.sub(r"\n{3,}", "\n\n", t)
        return t.strip()
    except Exception:  # noqa: BLE001 — a cleaner is never worth a 500
        return text


async def _engine_synth(
    session: AsyncSession, text: str, voice: str, model: str
) -> tuple[bytes, str]:
    """OpenAI-compatible TTS: POST {base}/audio/speech → raw audio bytes.
    Returns (bytes, media_type)."""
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
                f"{row.base_url.rstrip('/')}/audio/speech",
                headers=headers,
                json={"model": model, "input": text, "voice": voice,
                      "response_format": "mp3"},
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
                    "engine rejected the synthesis (HTTP " + str(r.status_code)
                    + (f": {detail})" if detail else ")")
                ),
            )
        return r.content, r.headers.get("content-type", "audio/mpeg")
    except httpx.HTTPError as exc:
        logger.warning("speech synthesis failed", exc_info=True)
        raise HTTPException(
            status_code=502, detail="engine unreachable for synthesis"
        ) from exc


@router.get("/voices", response_model=VoicesResponse)
async def list_voices(
    _user: Annotated[User, Depends(get_current_user)],
) -> Any:
    """Curated TTS voices for the Settings picker."""
    return {"voices": list(VOICES), "default_voice": DEFAULT_TTS_VOICE}


@router.post("/synthesize")
async def synthesize(
    request: Request,
    _user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    body: Annotated[SynthesizeBody, ...],
) -> Any:
    """Synthesize one text span to speech audio. Auth: any logged-in user.
    Returns raw audio (mp3) the client plays via a blob — the browser never
    sees the engine URL or key (same posture as /transcribe)."""
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="empty text")
    # Speak prose, not markup: strip markdown so `# Heading` isn't read as
    # "hash heading" and code fences don't drone. Cap AFTER stripping.
    text = _strip_markdown(text)
    if not text:
        raise HTTPException(status_code=422, detail="nothing left to speak")
    if len(text) > MAX_TTS_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"text too long for one synthesis ({MAX_TTS_CHARS} char cap)",
        )
    voice = (body.voice or DEFAULT_TTS_VOICE).strip()
    model = (
        body.model
        or os.environ.get("OCTAVE_TTS_MODEL")
        or DEFAULT_TTS_MODEL
    ).strip()
    custom = getattr(request.app.state, "speech_synth", None)
    if custom is not None:
        audio, ctype = await custom(text, voice, model)
    else:
        audio, ctype = await _engine_synth(session, text, voice, model)
    if not audio:
        raise HTTPException(status_code=502, detail="engine returned no audio")
    return Response(
        content=audio,
        media_type=ctype if ctype.startswith("audio/") else "audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )
