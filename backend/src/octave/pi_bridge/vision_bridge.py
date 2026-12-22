"""Vision bridge — eyes for text-only models (docs/TODO.md adjacent).

The session's serving model (e.g. Qwen3-30B-A3B) may lack vision while
the user attaches images. Instead of dropping or failing them, a small
VL model (default ``Qwen3-VL-4B-Instruct-GGUF``, resident-cheap at
3.3 GB — and a text-only session can never have the 84 GB recipe
resident beside it, so it always fits) reads each image and hands the
text model a dense, OCR-first description.

Flow (PiRuntime.prompt, before the datetime stamp):
  get_state → current model id → capability tags
  tags has ``vision``      → images pass through untouched
  tags lacks ``vision``    → ensure the VL model loaded, describe each
                             image, splice descriptions into the text,
                             send NO image blocks
  any bridge failure       → the message still goes through, images
                             dropped with an honest note (a chat page
                             must stay alive over a helper being down)
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

log = logging.getLogger(__name__)

DEFAULT_VISION_MODEL = "Qwen3-VL-4B-Instruct-GGUF"

_DESCRIBE_PROMPT = (
    "You are the eyes of a text-only assistant that cannot see this image. "
    "Describe it precisely and densely:\n"
    "1. TRANSCRIBE ALL VISIBLE TEXT verbatim first (OCR): errors, code, "
    "labels, chat text, numbers — keep line breaks and exact wording.\n"
    "2. Then describe layout, UI elements, chart contents (values/trends), "
    "people/objects and what they are doing.\n"
    "Be factual; do not speculate beyond what is visible."
)

_LOAD_POLL_S = 5.0
_LOAD_TIMEOUT_S = 180.0


def vision_model_name() -> str:
    return os.environ.get("OCTAVE_VISION_MODEL", DEFAULT_VISION_MODEL)


def bridge_enabled() -> bool:
    return os.environ.get("OCTAVE_VISION_BRIDGE", "1") != "0"


def _verify_tls() -> bool:
    return os.environ.get("OCTAVE_ENGINE_VERIFY_TLS", "0") == "1"


async def describe_images(
    images: list[dict[str, Any]],
    *,
    base_url: str,
    model: str,
    per_image_timeout_s: float = 120.0,
) -> list[str]:
    """One VL completion per image. ``base_url`` is the OpenAI-compatible
    root ending in ``/v1`` (Octave's stored inference base). Raises on
    any HTTP failure — the caller decides the fallback."""
    root = base_url.rstrip("/")
    url = f"{root}/chat/completions"
    out: list[str] = []
    async with httpx.AsyncClient(verify=_verify_tls(), timeout=per_image_timeout_s) as client:
        for i, img in enumerate(images):
            mime = img.get("mimeType") or img.get("mime_type") or "image/png"
            data = img.get("data")
            if not isinstance(data, str) or not data:
                out.append(f"[image {i + 1}: empty payload]")
                continue
            body = {
                "model": model,
                "temperature": 0.1,
                "max_tokens": 1500,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": _DESCRIBE_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{data}"},
                            },
                        ],
                    }
                ],
            }
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            text = (resp.json()["choices"][0]["message"]["content"] or "").strip()
            out.append(text or f"[image {i + 1}: the vision model returned nothing]")
    return out


async def ensure_loaded(*, base_url: str, model: str, poll_s: float = _LOAD_POLL_S,
                        timeout_s: float = _LOAD_TIMEOUT_S) -> None:
    """Ask Lemonade's management API to load ``model``, then wait until it
    actually answers (a GGUF cold boot can take minutes). No-op-friendly:
    servers without the /api/v1/load route fail with HTTPError upward.

    ``base_url`` here is the OpenAI-compatible root ending in ``/v1``;
    the management API is its sibling ``/api/v1``."""
    root = base_url.rstrip("/")
    api_root = root[: -len("/v1")] if root.endswith("/v1") else root
    timeout = httpx.Timeout(poll_s)
    deadline = poll_s * 2
    async with httpx.AsyncClient(verify=_verify_tls(), timeout=timeout) as client:
        # kick (already-loaded answers fast; 404-ish is fine, we poll anyway)
        try:
            await client.post(f"{api_root}/api/v1/load", json={"model_name": model})
        except httpx.HTTPError:
            pass
        waited = 0.0
        while waited < timeout_s:
            try:
                probe = await client.post(
                    f"{root}/chat/completions",
                    json={"model": model, "messages": [{"role": "user", "content": "ok"}],
                          "max_tokens": 1},
                    timeout=poll_s * 4,
                )
                if probe.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(poll_s)
            waited += poll_s
        raise TimeoutError(f"vision model {model!r} did not come up in {timeout_s}s")


def splice_descriptions(text: str, descriptions: list[str]) -> str:
    """The wire prompt: original user text + clearly-marked descriptions."""
    blocks = "\n\n".join(
        f"[image {i + 1} description, provided by a vision helper — "
        f"the image itself is not visible to you]\n{d}"
        for i, d in enumerate(descriptions)
    )
    return f"{text}\n\n{blocks}" if text.strip() else blocks
