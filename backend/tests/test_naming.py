"""Session auto-naming service — sanitizer + failure paths.

The sanitizer is the last line of defense before a title hits the DB; the
failure paths guard the incident where a silent ``None`` hid a broken model
call (2026-12-26: no visibility for days).
"""

from __future__ import annotations

import pytest

from octave.services import naming


class TestSanitize:
    def test_plain_name_passthrough(self):
        assert naming._sanitize("markdown notes setup") == "markdown notes setup"

    def test_strips_wrapping_quotes(self):
        assert naming._sanitize('"setting up margins"') == "setting up margins"
        assert naming._sanitize("\u201cquoted name\u201d") == "quoted name"

    def test_strips_trailing_punctuation(self):
        assert naming._sanitize("deploy fixes.") == "deploy fixes"
        assert naming._sanitize("a note;") == "a note"

    def test_takes_first_line_only(self):
        assert naming._sanitize("real title\nextra rambling line") == "real title"

    def test_runaway_trimmed_to_first_words(self):
        long = " ".join(["word"] * 30)
        out = naming._sanitize(long)
        assert out is not None
        assert len(out.split()) <= 5

    def test_empty_returns_none(self):
        assert naming._sanitize("") is None
        assert naming._sanitize("   \n  ") is None
        assert naming._sanitize(None) is None


class _FakeResp:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class _FakeClient:
    response = None  # set per test

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, *args, **kwargs):
        assert _FakeClient.response is not None
        return _FakeClient.response


@pytest.mark.asyncio
async def test_suggest_title_non200_returns_none(monkeypatch, caplog):
    _FakeClient.response = _FakeResp(503, text="model unavailable")
    monkeypatch.setattr(naming.httpx, "AsyncClient", _FakeClient)
    with caplog.at_level("WARNING", logger="octave.services.naming"):
        assert await naming.suggest_title("hello world") is None
    assert any("503" in r.getMessage() for r in caplog.records if r.levelno >= 30)


@pytest.mark.asyncio
async def test_suggest_title_success(monkeypatch):
    _FakeClient.response = _FakeResp(
        200, {"choices": [{"message": {"content": "markdown notes"}}]}
    )
    monkeypatch.setattr(naming.httpx, "AsyncClient", _FakeClient)
    assert await naming.suggest_title("hello world") == "markdown notes"
