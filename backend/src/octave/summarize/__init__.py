"""Session summaries on the pi runtime (Phase 5).

The old summarizer read the legacy ``events`` table — dead weight after
the swap (pi sessions have no event rows). This one reads the real
transcript: the pi session JSONL in the user's home, parsed with the
same chunker the ingest worker uses, summarized by a direct call to the
configured OpenAI-compatible endpoint (Lemonade). Vault contract is
byte-compatible with the old one (``session_summary:{id}`` items,
``meta.session_id`` + ``meta.model_name``), so the API and the web UI
are untouched.
"""

from .service import ChatError, TranscriptSummarizer, build_summary_prompt

__all__ = ["ChatError", "TranscriptSummarizer", "build_summary_prompt"]
