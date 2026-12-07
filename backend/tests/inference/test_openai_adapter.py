"""OpenAIAdapter: conformance suite + wire-boundary tests over httpx.MockTransport."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from octave.inference.config import AdapterConfig
from octave.inference.errors import (
    AdapterAuthError,
    AdapterConnectionError,
    AdapterError,
    AdapterRateLimitError,
    AdapterResponseError,
    ModelNotFoundError,
)
from octave.inference.openai_adapter import OpenAIAdapter
from octave.inference.types import CompletionRequest, Message, ToolCall, ToolDefinition
from tests.inference.conformance import InferenceAdapterConformanceSuite

BASE_URL = "http://engine.test/v1"

CHAT_RESPONSE = {
    "id": "chatcmpl-123",
    "object": "chat.completion",
    "created": 1725000000,
    "model": "fake-model",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello from the engine!"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 9, "completion_tokens": 12, "total_tokens": 21},
}

STREAM_CHUNKS = [
    {
        "id": "chatcmpl-123",
        "object": "chat.completion.chunk",
        "created": 1725000000,
        "model": "fake-model",
        "choices": [
            {"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}
        ],
    },
    {
        "id": "chatcmpl-123",
        "object": "chat.completion.chunk",
        "created": 1725000000,
        "model": "fake-model",
        "choices": [{"index": 0, "delta": {"content": "Hello"}, "finish_reason": None}],
    },
    {
        "id": "chatcmpl-123",
        "object": "chat.completion.chunk",
        "created": 1725000000,
        "model": "fake-model",
        "choices": [
            {"index": 0, "delta": {"content": " there"}, "finish_reason": "stop"}
        ],
    },
]

EMBEDDINGS_RESPONSE = {
    "object": "list",
    "data": [
        {"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]},
        {"object": "embedding", "index": 1, "embedding": [0.4, 0.5, 0.6]},
    ],
    "model": "fake-embed",
    "usage": {"prompt_tokens": 5, "total_tokens": 5},
}

MODELS_RESPONSE = {
    "object": "list",
    "data": [
        {
            "id": "fake-model",
            "object": "model",
            "created": 1700000000,
            "owned_by": "fake",
        },
        {
            "id": "fake-embed",
            "object": "model",
            "created": 1700000000,
            "owned_by": "fake",
        },
    ],
}


def _sse(events: list[dict]) -> str:
    frames = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return frames + "data: [DONE]\n\n"


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(
        status,
        json={"error": {"message": f"simulated {code}", "type": code, "code": None}},
    )


def _handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/chat/completions":
        body = json.loads(request.content)
        content = body["messages"][-1]["content"]
        if body.get("stream"):
            return httpx.Response(
                200,
                text=_sse(STREAM_CHUNKS),
                headers={"content-type": "text/event-stream"},
            )
        if "auth" in content:
            return _error(401, "authentication_error")
        if "ratelimit" in content:
            return _error(429, "rate_limit_error")
        if "missing-model" in content:
            return _error(404, "not_found_error")
        if "boom" in content:
            return _error(500, "server_error")
        return httpx.Response(200, json=CHAT_RESPONSE)
    if request.url.path == "/v1/embeddings":
        body = json.loads(request.content)
        inputs = body["input"]
        if isinstance(inputs, str):
            inputs = [inputs]
        payload = {
            "object": "list",
            "data": [
                {"object": "embedding", "index": i, "embedding": [0.1, 0.2, 0.3]}
                for i in range(len(inputs))
            ],
            "model": "fake-embed",
            "usage": {"prompt_tokens": len(inputs), "total_tokens": len(inputs)},
        }
        return httpx.Response(200, json=payload)
    if request.url.path == "/v1/models":
        return httpx.Response(200, json=MODELS_RESPONSE)
    return _error(404, "no_route")


def _mock_client(handler: object = None) -> httpx.AsyncClient:
    transport = httpx.MockTransport(handler or _handler)  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL)


def _adapter(client: httpx.AsyncClient, **overrides: object) -> OpenAIAdapter:
    fields: dict[str, object] = {
        "adapter": "openai",
        "base_url": BASE_URL,
        "api_key": "test-key",
        "default_model": "fake-model",
    }
    fields.update(overrides)
    config = AdapterConfig(**fields)  # type: ignore[arg-type]
    return OpenAIAdapter(config, http_client=client)


async def _expect_failure(content: str, error_type: type[AdapterError]) -> AdapterError:
    client = _mock_client()
    adapter = _adapter(client)
    with pytest.raises(error_type) as excinfo:
        await adapter.complete(
            CompletionRequest(
                model=None, messages=[Message(role="user", content=content)]
            )
        )
    await adapter.aclose()
    return excinfo.value


class TestOpenAIAdapterConformance(InferenceAdapterConformanceSuite):
    """The built-in adapter must pass the same bar as plugins."""

    @pytest.fixture
    async def adapter(self) -> AsyncIterator[OpenAIAdapter]:
        client = _mock_client()
        instance = _adapter(client)
        yield instance
        await instance.aclose()
        await client.aclose()


async def test_sends_bearer_key_and_resolves_default_model() -> None:
    captured: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=CHAT_RESPONSE)

    client = _mock_client(capture)
    adapter = _adapter(client)
    await adapter.complete(
        CompletionRequest(model=None, messages=[Message(role="user", content="hi")])
    )
    assert captured[0].headers["authorization"] == "Bearer test-key"
    assert json.loads(captured[0].content)["model"] == "fake-model"
    await adapter.aclose()
    await client.aclose()


async def test_extra_flows_to_wire_body() -> None:
    captured: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=CHAT_RESPONSE)

    client = _mock_client(capture)
    adapter = _adapter(client)
    request = CompletionRequest(
        model=None,
        messages=[Message(role="user", content="hi")],
        extra={"num_ctx": 8192},
    )
    await adapter.complete(request)
    assert json.loads(captured[0].content)["num_ctx"] == 8192
    await adapter.aclose()
    await client.aclose()


async def test_no_model_and_no_default_raises_adapter_error() -> None:
    client = _mock_client()
    adapter = _adapter(client, default_model=None)
    with pytest.raises(AdapterError):
        await adapter.complete(
            CompletionRequest(model=None, messages=[Message(role="user", content="hi")])
        )
    await adapter.aclose()
    await client.aclose()


async def test_auth_error_translates() -> None:
    await _expect_failure("trigger auth failure", AdapterAuthError)


async def test_rate_limit_translates() -> None:
    await _expect_failure("trigger ratelimit failure", AdapterRateLimitError)


async def test_not_found_translates_to_model_not_found() -> None:
    await _expect_failure("trigger missing-model failure", ModelNotFoundError)


async def test_server_error_carries_status_code() -> None:
    error = await _expect_failure("trigger boom failure", AdapterResponseError)
    assert error.status_code == 500  # type: ignore[attr-defined]


async def test_connection_failure_translates() -> None:
    def raiser(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _mock_client(raiser)
    adapter = _adapter(client)
    with pytest.raises(AdapterConnectionError):
        await adapter.complete(
            CompletionRequest(model=None, messages=[Message(role="user", content="hi")])
        )
    await adapter.aclose()
    await client.aclose()


def _tools_request() -> CompletionRequest:
    return CompletionRequest(
        model=None,
        messages=[Message(role="user", content="hi")],
        tools=[
            ToolDefinition(
                name="mcp__fs__read",
                description="Read a file",
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
            )
        ],
    )


async def test_tools_wrap_in_function_envelope() -> None:
    captured: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=CHAT_RESPONSE)

    client = _mock_client(capture)
    adapter = _adapter(client)
    await adapter.complete(_tools_request())
    assert json.loads(captured[0].content)["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "mcp__fs__read",
                "description": "Read a file",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
            },
        }
    ]
    await adapter.aclose()
    await client.aclose()


async def test_stream_sends_tools_envelope() -> None:
    captured: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            text=_sse(STREAM_CHUNKS),
            headers={"content-type": "text/event-stream"},
        )

    client = _mock_client(capture)
    adapter = _adapter(client)
    async for _ in adapter.stream(_tools_request()):
        pass
    assert json.loads(captured[0].content)["tools"][0]["type"] == "function"
    await adapter.aclose()
    await client.aclose()


async def test_tools_key_absent_when_none_or_empty() -> None:
    captured: list[httpx.Request] = []

    def capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=CHAT_RESPONSE)

    client = _mock_client(capture)
    adapter = _adapter(client)
    for tools in (None, []):
        await adapter.complete(
            CompletionRequest(
                model=None, messages=[Message(role="user", content="hi")], tools=tools
            )
        )
    assert all("tools" not in json.loads(r.content) for r in captured)
    await adapter.aclose()
    await client.aclose()


CHAT_RESPONSE_TOOL_CALLS = {
    "id": "chatcmpl-tc1",
    "object": "chat.completion",
    "created": 1725000000,
    "model": "fake-model",
    "choices": [
        {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "mcp__fs__read",
                            "arguments": '{"path": "/tmp/x"}',
                        },
                    },
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "mcp__fs__list", "arguments": "{}"},
                    },
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {"prompt_tokens": 9, "completion_tokens": 12, "total_tokens": 21},
}


async def test_complete_parses_tool_calls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CHAT_RESPONSE_TOOL_CALLS)

    client = _mock_client(handler)
    adapter = _adapter(client)
    result = await adapter.complete(
        CompletionRequest(model=None, messages=[Message(role="user", content="hi")])
    )
    assert result.finish_reason == "tool_calls"
    assert result.text == ""  # None content normalized to ""
    assert result.tool_calls == [
        ToolCall(id="call_1", name="mcp__fs__read", arguments='{"path": "/tmp/x"}'),
        ToolCall(id="call_2", name="mcp__fs__list", arguments="{}"),
    ]
    await adapter.aclose()
    await client.aclose()


async def test_complete_without_tool_calls_is_none() -> None:
    client = _mock_client()
    adapter = _adapter(client)
    result = await adapter.complete(
        CompletionRequest(model=None, messages=[Message(role="user", content="hi")])
    )
    assert result.tool_calls is None
    await adapter.aclose()
    await client.aclose()


async def _capture_chat_body(messages: list[Message]) -> dict:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=CHAT_RESPONSE)

    client = _mock_client(handler)
    adapter = _adapter(client)
    await adapter.complete(CompletionRequest(model=None, messages=messages))
    await adapter.aclose()
    await client.aclose()
    return json.loads(captured[0].content)


async def test_plain_messages_emit_no_null_tool_fields() -> None:
    body = await _capture_chat_body(
        [
            Message(role="system", content="sys"),
            Message(role="user", content="hi"),
            Message(role="assistant", content="yo"),
        ]
    )
    for message in body["messages"]:
        assert "tool_calls" not in message
        assert "tool_call_id" not in message
        assert "name" not in message


async def test_assistant_tool_calls_message_uses_provider_envelope() -> None:
    body = await _capture_chat_body(
        [
            Message(role="user", content="hi"),
            Message(
                role="assistant",
                content="",
                tool_calls=[
                    ToolCall(id="call_1", name="mcp__fs__read", arguments='{"p": 1}')
                ],
            ),
        ]
    )
    assert body["messages"][1] == {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "mcp__fs__read", "arguments": '{"p": 1}'},
            }
        ],
    }


async def test_tool_result_message_carries_tool_call_id_and_name() -> None:
    body = await _capture_chat_body(
        [
            Message(
                role="tool", content="42", tool_call_id="call_1", name="mcp__fs__read"
            )
        ]
    )
    assert body["messages"][0] == {
        "role": "tool",
        "content": "42",
        "tool_call_id": "call_1",
        "name": "mcp__fs__read",
    }


async def test_list_models_extracts_dialect_context_window() -> None:
    payload = {
        "object": "list",
        "data": [
            {
                "id": "llama-windowed",
                "object": "model",
                "created": 1700000000,
                "owned_by": "x",
                "context_window": 131072,
            },
            {
                "id": "no-window",
                "object": "model",
                "created": 1700000000,
                "owned_by": "x",
            },
            {
                "id": "bad-window",
                "object": "model",
                "created": 1700000000,
                "owned_by": "x",
                "context_length": -5,
            },
            {
                "id": "str-window",
                "object": "model",
                "created": 1700000000,
                "owned_by": "x",
                "max_context_window": "large",
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    adapter = _adapter(_mock_client(handler))
    models = await adapter.list_models()
    await adapter.aclose()
    by_id = {m.id: m.context_window for m in models}
    assert by_id == {
        "llama-windowed": 131072,
        "no-window": None,
        "bad-window": None,
        "str-window": None,
    }


async def test_list_models_passes_dialect_keys_into_extra() -> None:
    """Non-standard /v1/models keys land in ModelInfo.extra verbatim; the
    adapter interprets nothing (lossless translator, issue #189)."""
    payload = {
        "object": "list",
        "data": [
            {
                "id": "vision-model",
                "object": "model",
                "created": 1,
                "owned_by": "ollama",
                "architecture": {"modality": "image"},
                "supported_content_types": ["image"],
            },
            {"id": "plain", "object": "model", "created": 1, "owned_by": "x"},
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    adapter = _adapter(_mock_client(handler))
    models = await adapter.list_models()
    await adapter.aclose()
    by_id = {m.id: m.extra for m in models}
    assert by_id["vision-model"]["architecture"] == {"modality": "image"}
    assert by_id["vision-model"]["supported_content_types"] == ["image"]
    assert by_id["plain"] == {}


REASONING_STREAM_CHUNKS = [
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "r-model",
        "choices": [
            {
                "index": 0,
                "delta": {"role": "assistant", "reasoning_content": "Let me "},
                "finish_reason": None,
            }
        ],
    },
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "r-model",
        "choices": [
            {
                "index": 0,
                "delta": {"reasoning_content": "think."},
                "finish_reason": None,
            }
        ],
    },
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "r-model",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "function": {"name": "read", "arguments": ""},
                        }
                    ]
                },
                "finish_reason": None,
            }
        ],
    },
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "r-model",
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {"index": 0, "function": {"arguments": '{"path": "x"}'}}
                    ]
                },
                "finish_reason": None,
            }
        ],
    },
    {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "r-model",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
    },
]


async def test_stream_extracts_thinking_and_tool_call_deltas() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=_sse(REASONING_STREAM_CHUNKS),
            headers={"content-type": "text/event-stream"},
        )

    adapter = _adapter(_mock_client(handler))
    chunks = [
        chunk
        async for chunk in adapter.stream(
            CompletionRequest(messages=[Message(role="user", content="go")])
        )
    ]
    thinking = "".join(c.delta_thinking for c in chunks)
    assert thinking == "Let me think."
    fragments = [d for c in chunks for d in c.delta_tool_calls]
    assert fragments[0].id == "call_1" and fragments[0].name == "read"
    assert fragments[1].arguments == '{"path": "x"}'
    assert chunks[-1].finish_reason == "tool_calls"


async def test_complete_extracts_thinking_from_message_extra() -> None:
    response = {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": "r-model",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "answer",
                    "reasoning": "because",
                },
                "finish_reason": "stop",
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=response)

    adapter = _adapter(_mock_client(handler))
    result = await adapter.complete(
        CompletionRequest(messages=[Message(role="user", content="why")])
    )
    assert result.thinking == "because"
    assert result.text == "answer"
