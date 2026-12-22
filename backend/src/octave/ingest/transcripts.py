"""Transcript ingest: pi session JSONL -> searchable vault chunks (P3-4).

The recall pillar so far only knew what the model deliberately stored.
Ingest closes the loop: whole conversations become ``transcript_chunk``
memories, so "what did we decide about the attic AC?" answers from an
old chat — with provenance (pi session id, timestamp) in metadata.

Design:
* pure parser (this module) — JSONL in, :class:`Chunk` list out; no IO,
  no DB, no embeddings. The pi JSONL format (session/version 3) is a
  append-only log of envelope rows; only ``type=="message"`` rows with
  text blocks become chunks. thinking/toolCall/toolResult/system are
  deliberately dropped: memory is about the *conversation*, not the
  scratchpad.
* worker (``worker.py``) — byte-offset cursors per (user, file), so a
  restart never re-embeds; embed failures keep committed progress.
"""

from __future__ import annotations

from ..pi_bridge.datetime_ctx import strip_stamp

import json
from dataclasses import dataclass

__all__ = ["Chunk", "MIN_CHUNK_CHARS", "parse_transcript_lines"]

#: Chunks shorter than this are conversational noise ("ok", "thanks").
MIN_CHUNK_CHARS = 20


@dataclass(frozen=True)
class Chunk:
    seq: int
    """Monotonic index among *emit-able* lines, used for stable chunk ids."""

    ts: str
    role: str
    text: str
    line: int
    """Index of the source line WITHIN the list passed to the parser —
    the worker turns this into a byte offset. Chunks dropped by the
    per-run budget leave the offset before them, so they are re-parsed
    (with stable ids) on the next run."""


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            block.get("text", "").strip()
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(p for p in parts if p)
    return ""


def parse_transcript_lines(
    lines: list[str], *, seq_start: int = 0
) -> list[Chunk]:
    """Extract conversation chunks from whole JSONL lines.

    ``seq_start`` continues the file-wide emit counter (persisted with
    the cursor) so chunk ids stay stable across runs.

    Malformed lines are skipped (a torn final line will be re-fed on the
    next run — callers only hand complete lines and only advance past
    what this function consumed... by index, which is line order).
    """
    chunks: list[Chunk] = []
    seq = seq_start
    for idx, raw in enumerate(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if row.get("type") != "message":
            continue
        message = row.get("message") or {}
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        text = strip_stamp(_text_of(message))
        # F: pi's JSONL carries the [ctx: ...] stamp when an agent opted
        # into date/time injection — memory must not learn the stamped
        # form as if the user said it.
        if len(text) < MIN_CHUNK_CHARS:
            continue
        chunks.append(
            Chunk(
                seq=seq,
                ts=str(row.get("timestamp", "")),
                role=role,
                text=text,
                line=idx,
            )
        )
        seq += 1
    return chunks
