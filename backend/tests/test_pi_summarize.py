"""summarize module units: prompt builder + lenient LLM-output parsing."""

from octave.summarize.service import _parse_llm_output, build_summary_prompt


def _msg(role: str, text: str) -> str:
    import json

    return json.dumps(
        {
            "type": "message",
            "timestamp": "2026-12-18T10:00:00.000Z",
            "message": {"role": role, "content": [{"type": "text", "text": text}]},
        }
    )


class TestPrompt:
    def test_roles_prefixed_and_tool_noise_dropped(self):
        lines = [
            '{"type":"session","id":"x","version":3}',
            _msg("user", "Where is the warranty folder for the espresso machine?"),
            '{"type":"message","message":{"role":"toolResult","content":"37 KB json"}}',
            _msg("assistant", "In Downloads, under Appliances, with the receipt."),
        ]
        prompt = build_summary_prompt(lines)
        assert prompt.startswith("user: Where is the warranty")
        assert "assistant: In Downloads" in prompt
        assert "37 KB" not in prompt

    def test_long_transcripts_keep_the_tail(self):
        filler = "Some long conversation text that will exceed the budget eventually. "
        lines = [_msg("user", f"{i} {filler}") for i in range(400)]
        prompt = build_summary_prompt(lines)
        assert len(prompt) < 14_000
        assert "earlier turns truncated" in prompt
        assert "399" in prompt  # tail kept


class TestParsing:
    def test_clean_json(self):
        title, body = _parse_llm_output(
            '{"title": "T", "summary": "S."}', fallback_title="F", fallback_body="B"
        )
        assert (title, body) == ("T", "S.")

    def test_markdown_fences_tolerated(self):
        title, _ = _parse_llm_output(
            '```json\n{"title": "Fenced", "summary": "ok."}\n```',
            fallback_title="F",
            fallback_body="B",
        )
        assert title == "Fenced"

    def test_garbage_falls_back(self):
        title, body = _parse_llm_output(
            "The conversation was about many things...",
            fallback_title="Session 12",
            fallback_body="raw transcript body",
        )
        assert title == "Session 12"
        assert body == "raw transcript body"

    def test_missing_summary_uses_raw_text(self):
        _, body = _parse_llm_output(
            '{"title": "Only title"}', fallback_title="F", fallback_body="ignored"
        )
        assert body == '{"title": "Only title"}'
