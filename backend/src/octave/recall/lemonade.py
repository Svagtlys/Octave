"""Lemonade embeddings client for the recall path (small, boring, loud).

Env:
- ``OCTAVE_EMBED_BASE_URL`` (default ``https://lemonade.internal/api/v1``)
- ``OCTAVE_EMBED_MODEL`` (default ``Qwen3-Embedding-4B-GGUF-F16``)

Lemonade serves a self-signed cert on the LAN — verification is off by
design (``OCTAVE_EMBED_VERIFY_TLS=1`` to opt back in). Failures raise
:class:`EmbeddingError` with actionable text; the MCP layer turns those
into tool results, never tracebacks at the model.
"""

from __future__ import annotations

import os

import httpx

__all__ = ["EmbeddingError", "embed", "embedding_model_name"]


class EmbeddingError(RuntimeError):
    pass


def embedding_model_name() -> str:
    return os.environ.get("OCTAVE_EMBED_MODEL", "Qwen3-Embedding-4B-GGUF-F16")


async def embed(text: str, *, timeout: float = 120.0) -> list[float]:
    """One-shot embedding via Lemonade's OpenAI-compatible endpoint."""
    base = os.environ.get("OCTAVE_EMBED_BASE_URL", "https://lemonade.internal/api/v1")
    verify = os.environ.get("OCTAVE_EMBED_VERIFY_TLS", "0") == "1"
    try:
        async with httpx.AsyncClient(verify=verify, timeout=timeout) as client:
            r = await client.post(
                f"{base.rstrip('/')}/embeddings",
                json={"model": embedding_model_name(), "input": text},
            )
    except httpx.HTTPError as exc:
        raise EmbeddingError(f"embedding service unreachable: {exc}") from exc
    if r.status_code != 200:
        raise EmbeddingError(
            f"embedding service returned {r.status_code}: {r.text[:200]}"
        )
    try:
        vec = r.json()["data"][0]["embedding"]
    except (KeyError, IndexError, ValueError) as exc:
        raise EmbeddingError(f"unexpected embedding response shape: {exc}") from exc
    if not isinstance(vec, list) or not all(isinstance(x, float) for x in vec[:8]):
        raise EmbeddingError("embedding payload is not a float vector")
    return vec
