"""Tests for the PDF→text bridge (doc_bridge)."""

import base64
import io

import pytest

from octave.pi_bridge import doc_bridge


def _pdf_with_text(text: str = "Hello PDF ledger") -> bytes:
    """One-page PDF with a real text layer, built with pypdf."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    content = DecodedStreamObject()
    safe = text.replace("(", "[").replace(")", "]").replace("\\", "/")
    content.set_data(f"BT /F1 12 Tf ({safe}) Tj ET".encode("latin-1"))
    page[NameObject("/Contents")] = content
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class TestSanitizeDocs:
    def test_none_is_empty(self):
        assert doc_bridge.sanitize_docs(None) == []

    def test_valid_roundtrip(self):
        raw = [{"name": "a.pdf", "mimeType": "application/pdf", "data": "AA=="}]
        out = doc_bridge.sanitize_docs(raw)
        assert out == [{"name": "a.pdf", "mimeType": "application/pdf", "data": "AA=="}]

    def test_rejects_non_list(self):
        with pytest.raises(ValueError):
            doc_bridge.sanitize_docs("nope")

    def test_rejects_image_mime(self):
        with pytest.raises(ValueError, match="application/pdf"):
            doc_bridge.sanitize_docs([{"mimeType": "image/png", "data": "AA=="}])

    def test_rejects_too_many(self):
        raw = [{"mimeType": "application/pdf", "data": "AA=="} for _ in range(4)]
        with pytest.raises(ValueError, match="at most"):
            doc_bridge.sanitize_docs(raw)

    def test_rejects_oversize(self):
        big = "A" * (doc_bridge.MAX_DOC_B64 + 1)
        with pytest.raises(ValueError, match="12 MB"):
            doc_bridge.sanitize_docs([{"mimeType": "application/pdf", "data": big}])

    def test_name_defaults_and_clamps(self):
        out = doc_bridge.sanitize_docs(
            [{"mimeType": "application/pdf", "data": "AA==", "name": " " * 300}]
        )
        assert out[0]["name"] == "document-1.pdf"


class TestExtractPdfText:
    def test_extracts_text_layer(self):
        data = _pdf_with_text("Quarterly figures look great")
        out = doc_bridge.extract_pdf_text(data, "report.pdf")
        assert "Quarterly figures look great" in out
        assert "attached PDF" in out and "report.pdf" in out

    def test_garbage_bytes_report_corrupt(self):
        out = doc_bridge.extract_pdf_text(b"not a pdf at all", "junk.pdf")
        assert "could not be parsed" in out

    def test_no_text_layer_is_honest(self):
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buf = io.BytesIO()
        writer.write(buf)
        out = doc_bridge.extract_pdf_text(buf.getvalue(), "scan.pdf")
        assert "NO extractable text" in out

    def test_truncation_note_on_long_text(self):
        data = _pdf_with_text("x" * (doc_bridge.MAX_DOC_CHARS + 10))
        out = doc_bridge.extract_pdf_text(data, "long.pdf")
        assert "truncated" in out
        assert len(out) < doc_bridge.MAX_DOC_CHARS + 400

    def test_b64_plumbing_matches_frontend_shape(self):
        data = _pdf_with_text("plumbed")
        b64 = base64.b64encode(data).decode()
        assert "plumbed" in doc_bridge.extract_pdf_text(base64.b64decode(b64), "p.pdf")


class TestSpliceDocs:
    def test_empty_text_returns_blocks_only(self):
        assert doc_bridge.splice_docs("", ["A", "B"]) == "A\n\nB"

    def test_text_comes_first(self):
        assert doc_bridge.splice_docs("hi", ["A"]) == "hi\n\nA"


class TestPopplerPrimary:
    def test_poppler_output_used_when_available(self, monkeypatch):
        data = _pdf_with_text("POPPLER PRIMARY PATH")
        out = doc_bridge.extract_pdf_text(data, "p.pdf")
        assert "POPPLER PRIMARY PATH" in out

    def test_fallback_to_pypdf_when_no_binary(self, monkeypatch):
        import shutil

        monkeypatch.setattr(shutil, "which", lambda _: None)
        data = _pdf_with_text("PYPDF FALLBACK PATH")
        out = doc_bridge.extract_pdf_text(data, "p.pdf")
        assert "PYPDF FALLBACK PATH" in out

    def test_field_lines_dump(self):
        from types import SimpleNamespace

        reader = SimpleNamespace(
            get_fields=lambda: {
                "name": {"/V": "WYATT"},
                "empty": {"/V": None},
                "plain": "MORGAN",
            }
        )
        assert doc_bridge._field_lines(reader) == ["name: WYATT", "plain: MORGAN"]

    def test_no_text_layer_note_survives_poppler(self, monkeypatch):
        import shutil

        monkeypatch.setattr(shutil, "which", lambda _: None)
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(width=100, height=100)
        import io

        buf = io.BytesIO()
        w.write(buf)
        out = doc_bridge.extract_pdf_text(buf.getvalue(), "scan.pdf")
        assert "NO extractable text" in out
