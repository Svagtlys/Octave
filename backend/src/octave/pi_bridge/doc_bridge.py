"""PDF→text bridge for chat attachments (ledger rung, user request).

The resident models read text, not PDFs. An attached PDF is therefore
mirrored to the page ledger (bytes, viewer-downloadable) AND its text
is extracted server-side and spliced into the wire prompt — the model
gets the document's content, the page keeps the file.

Limits are deliberate: one chat message must not become a book.
"""

from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)

MAX_DOCS_PER_MESSAGE = 3
MAX_DOC_B64 = 12 * 1024 * 1024 * 4 // 3  # 12 MB of bytes, base64-encoded
MAX_DOC_PAGES = 60
MAX_DOC_CHARS = 24_000

PDF_MIME = "application/pdf"


def sanitize_docs(raw: object) -> list[dict]:
    """Validate a ``user_message.files`` array into
    ``{name, mimeType, data(b64)}`` dicts. PDF-only (images have their
    own lane). Raises ValueError on the first offender."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("files must be an array")
    if len(raw) > MAX_DOCS_PER_MESSAGE:
        raise ValueError(f"at most {MAX_DOCS_PER_MESSAGE} documents per message")
    out: list[dict] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"files[{i}] must be an object")
        mime = item.get("mimeType") or item.get("mime_type")
        if mime != PDF_MIME:
            raise ValueError(f"files[{i}].mimeType must be {PDF_MIME}")
        data = item.get("data")
        if not isinstance(data, str) or not data:
            raise ValueError(f"files[{i}].data must be non-empty base64")
        if len(data) > MAX_DOC_B64:
            raise ValueError(f"files[{i}] exceeds the 12 MB limit")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            name = f"document-{i + 1}.pdf"
        out.append({"name": name.strip()[:120], "mimeType": PDF_MIME, "data": data})
    return out


def extract_pdf_text(data: bytes, filename: str) -> str:
    """Best-effort text layer extraction. A PDF without a text layer
    (scan) answers with an honest note instead of silence."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        total = len(reader.pages)
        pages = reader.pages[:MAX_DOC_PAGES]
        chunks = []
        for n, page in enumerate(pages, start=1):
            try:
                txt = (page.extract_text() or "").strip()
            except Exception:  # noqa: BLE001 — one bad page must not sink the doc
                txt = ""
            if txt:
                chunks.append(f"--- page {n} ---\n{txt}")
        body = "\n".join(chunks)
    except PdfReadError:
        return (
            f'[PDF "{filename}" could not be parsed — it may be corrupt '
            "or an unsupported variant. The file is saved in the page ledger.]"
        )
    if not body:
        return (
            f'[PDF "{filename}" has {total} page(s) but NO extractable text '
            "layer — likely a scan. The file is saved in the page ledger; "
            "ask the user for screenshots of the relevant pages if needed.]"
        )
    clipped = ""
    if total > MAX_DOC_PAGES:
        clipped = f" …truncated at page {MAX_DOC_PAGES} of {total}"
    if len(body) > MAX_DOC_CHARS:
        body = body[:MAX_DOC_CHARS]
        clipped += " …text truncated"
    return (
        f'[attached PDF "{filename}" ({total} page(s)), text extracted by '
        f"Octave{clipped}; the file itself is in the page ledger]\n{body}"
    )


def splice_docs(text: str, blocks: list[str]) -> str:
    joined = "\n\n".join(blocks)
    if not text.strip():
        return joined
    return f"{text}\n\n{joined}"
