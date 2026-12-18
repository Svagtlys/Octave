"""TranscriptSummarizer: pi JSONL transcript -> LLM summary -> vault item.

Mirrors the old ``SessionSummarizer``'s external contract exactly (vault
id/meta shape, peek/collect semantics, empty-transcript -> None) while
replacing both data sources the swap invalidated: the ``events`` table
becomes the pi session JSONL, and the ``octave/inference`` adapter stack
becomes one boring httpx chat call.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from octave.db.models import Session
from octave.db.types import VaultKind
from octave.db.vault_store import VaultStore
from octave.ingest.transcripts import parse_transcript_lines

__all__ = ["ChatError", "TranscriptSummarizer", "build_summary_prompt"]

log = logging.getLogger(__name__)

#: Transcript budget sent to the model (chars). Long tails: most recent
#: wins — recent context matters most for "what was this session".
MAX_TRANSCRIPT_CHARS = 12_000
#: A conversation with fewer usable chars gets no summary attempt.
MIN_TRANSCRIPT_CHARS = 80

_SYSTEM_INSTRUCTION = (
    "You summarize a conversation between a user and their personal "
    "assistant. Reply with ONLY a JSON object of the form "
    '{"title": "<=8 words>", "summary": "2-3 sentences"}.'
)

_PROMPT_TEMPLATE = (
    "You summarize a conversation between a user and their personal "
    "assistant for a session list. Reply with ONLY a JSON object of the "
    'form {{"title": "<=8 words>", "summary": "2-3 sentences"}} — no '
    "markdown fences, no prose outside the JSON.\n\n"
    "<conversation>\n{transcript}\n</conversation>"
)


class ChatError(RuntimeError):
    """Upstream generation failure (surfaced as 502 by the route)."""


@dataclass(frozen=True)
class SessionSummary:
    title: str
    content: str
    model_name: str | None
    generated_at: datetime


def _item_id(session_id: str) -> str:
    return f"session_summary:{session_id}"


def _to_summary(item, session_id: str) -> SessionSummary | None:  # noqa: ANN001
    meta = item.meta if isinstance(item.meta, dict) else {}
    if meta.get("session_id") != session_id:
        return None
    model_name = meta.get("model_name")
    return SessionSummary(
        title=item.name,
        content=item.content,
        model_name=model_name if isinstance(model_name, str) else None,
        generated_at=item.updated_at,
    )


def build_summary_prompt(lines: list[str]) -> str:
    """Conversation text (role-prefixed) from transcript lines."""
    chunks = parse_transcript_lines(lines)
    body = "\n".join(f"{c.role}: {c.text}" for c in chunks)
    if len(body) > MAX_TRANSCRIPT_CHARS:
        body = "[… earlier turns truncated …]\n" + body[-MAX_TRANSCRIPT_CHARS:]
    return body


async def _default_chat(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
) -> tuple[str, str]:
    """Minimal OpenAI-compatible chat call. Returns (text, model)."""
    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        async with httpx.AsyncClient(timeout=180.0, verify=False) as client:
            r = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": _SYSTEM_INSTRUCTION},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                },
            )
    except httpx.HTTPError as exc:
        raise ChatError(f"summary endpoint unreachable: {exc}") from exc
    if r.status_code != 200:
        raise ChatError(
            f"summary endpoint returned {r.status_code}: {r.text[:200]}"
        )
    try:
        data = r.json()
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, ValueError) as exc:
        raise ChatError(f"unexpected chat response shape: {exc}") from exc
    return text.strip(), model


def _parse_llm_output(
    raw: str, *, fallback_title: str, fallback_body: str
) -> tuple[str, str]:
    """Lenient JSON parse; fences tolerated; total failure falls back to
    the raw text as the body."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return fallback_title, fallback_body[:2000] or text[:2000]
    if not isinstance(parsed, dict):
        return fallback_title, fallback_body[:2000] or text[:2000]
    title = str(parsed.get("title") or "").strip() or fallback_title
    summary = str(parsed.get("summary") or "").strip()
    return title, summary or text[:2000]


class TranscriptSummarizer:
    """One per request; caller owns the transaction (never commits)."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        db_adapter,  # noqa: ANN001
        sessions_dir_for_user,  # Callable[[str], Path | None]
        chat,  # async (base_url, api_key, model, prompt) -> (text, model)
        llm_config_resolver,  # async (session) -> (base_url, api_key, model) | None
    ) -> None:
        self._session = session
        self._vault = VaultStore(db_adapter, session)
        self._sessions_dir_for_user = sessions_dir_for_user
        self._chat = chat
        self._llm_resolver = llm_config_resolver

    async def peek(self, session_id: str) -> SessionSummary | None:
        """Cached summary only — never calls the LLM."""
        item = await self._vault.get(_item_id(session_id))
        return _to_summary(item, session_id) if item else None

    async def collect(
        self, session_id: str, *, force: bool = False
    ) -> SessionSummary | None:
        if not force:
            cached = await self.peek(session_id)
            if cached is not None:
                return cached

        row = await self._session.get(Session, session_id)
        if row is None:
            return None
        owner = row.created_by_user_id

        transcript_lines = self._read_transcript(owner, row)
        if transcript_lines is None:
            # No pi transcript (legacy session or remote runner) — the
            # caller sees null/503; never fabricate.
            return None
        body = build_summary_prompt(transcript_lines)
        if len(body) < MIN_TRANSCRIPT_CHARS:
            return None

        config = await self._llm_resolver(self._session)
        if config is None:
            raise ChatError("no inference config set (Settings → Inference)")
        base_url, api_key, model = config
        title_fallback = (row.title or "Conversation").strip()[:60] or "Conversation"
        prompt = _PROMPT_TEMPLATE.format(transcript=body)
        raw, used_model = await self._chat(base_url, api_key, model, prompt)
        if not raw:
            raise ChatError("summary generation returned empty content")
        title, summary = _parse_llm_output(
            raw, fallback_title=title_fallback, fallback_body=body
        )
        item = await self._vault.upsert(
            item_id=_item_id(row.id),
            user_id=owner,
            kind=VaultKind.SESSION_SUMMARY,
            name=title,
            content=summary,
            meta={"session_id": row.id, "model_name": used_model},
        )
        out = _to_summary(item, row.id)
        if out is None:  # pragma: no cover — we wrote it ourselves
            raise ChatError("summary meta malformed after write")
        return out

    def _read_transcript(self, owner: str, row: Session) -> list[str] | None:
        """Locate the pi JSONL: Octave spawns pi with its own session id,
        so the filename is ``<ts>_<octave_id>.jsonl``; pi_session_id (if
        ever recorded) wins otherwise."""
        ids = [row.id]
        if row.pi_session_id and row.pi_session_id != row.id:
            ids.insert(0, row.pi_session_id)
        sessions_dir = self._sessions_dir_for_user(owner)
        if sessions_dir is None or not sessions_dir.is_dir():
            return None
        for sid in ids:
            files = sorted(sessions_dir.glob(f"*_{sid}.jsonl"))
            if files:
                text = files[-1].read_text(encoding="utf-8", errors="replace")
                return text.splitlines()
        return None
