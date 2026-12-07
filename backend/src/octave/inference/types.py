"""Octave inference domain types.

These models are the entire vocabulary callers of ``InferenceAdapter`` see.
They deliberately mirror only the subset of the OpenAI dialect shared by local
servers; backend-specific parameters flow through ``extra``.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

__all__ = [
    "CompletionChunk",
    "CompletionRequest",
    "CompletionResult",
    "EmbeddingRequest",
    "EmbeddingResult",
    "Message",
    "ModelInfo",
    "ToolCall",
    "ToolCallDelta",
    "ToolDefinition",
    "Usage",
]

Role = Literal["system", "user", "assistant", "tool"]


class ToolCall(BaseModel):
    """One tool call as the model requested it.

    ``arguments`` is the raw JSON string from the wire; Octave never
    interprets it (the adapter stays a lossless translator, the loop parses).
    """

    id: str
    name: str
    arguments: str


class ToolCallDelta(BaseModel):
    """One streamed tool-call fragment. OpenAI streams calls by ``index``:
    the first fragment carries ``id``+``name``, later ones append
    ``arguments``. Nothing is interpreted here — the loop assembles."""

    index: int = 0
    id: str | None = None
    name: str | None = None
    arguments: str = ""


class Message(BaseModel):
    """A single chat message.

    ``tool_calls`` populates assistant messages; ``tool_call_id`` and ``name``
    populate ``role="tool"`` result messages (keyed to the call they answer).
    """

    role: Role
    content: str
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ToolDefinition(BaseModel):
    """One tool in Octave's provider-neutral shape.

    ``parameters`` is a JSON Schema object; the adapter wraps this model
    into the provider envelope. SDK types never appear here.
    """

    name: str
    description: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


class Usage(BaseModel):
    """Token accounting for a completion or embedding call."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class CompletionRequest(BaseModel):
    """Request for a chat completion.

    ``model=None`` resolves to the configured default.
    """

    model: str | None = None
    messages: list[Message]
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    stop: list[str] | None = None
    tools: list[ToolDefinition] | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class CompletionResult(BaseModel):
    """A full (non-streamed) chat completion."""

    text: str
    model: str
    finish_reason: str | None = None
    usage: Usage | None = None
    tool_calls: list[ToolCall] | None = None
    thinking: str | None = None
    """Dialect reasoning content (issue #45), None when the model doesn't emit it."""


class CompletionChunk(BaseModel):
    """One streamed delta; the final chunk carries ``finish_reason``.

    ``delta_thinking`` carries dialect reasoning content (issue #45);
    ``delta_tool_calls`` carries tool-call fragments by index. ``model``
    is echoed per chunk by the OpenAI adapter so assembled results keep
    the provider's model name.
    """

    delta_text: str = ""
    delta_thinking: str = ""
    delta_tool_calls: list[ToolCallDelta] = Field(default_factory=list)
    finish_reason: str | None = None
    model: str | None = None


class EmbeddingRequest(BaseModel):
    """Request for embeddings of one or more inputs."""

    model: str | None = None
    inputs: list[str]
    dimensions: int | None = None


class EmbeddingResult(BaseModel):
    """Embeddings in the same order as the request inputs."""

    embeddings: list[list[float]]
    model: str
    usage: Usage | None = None


class ModelInfo(BaseModel):
    """Minimal model metadata as reported by OpenAI-dialect servers.

    Capability tagging is NOT done here: raw dialect keys ride ``extra``
    and are interpreted by ``octave.inference.capabilities`` (issue #189).
    """

    id: str
    created: int | None = None
    owned_by: str | None = None
    context_window: int | None = None
    """Max context tokens, when the server reports it. Not part of the
    OpenAI spec: extracted from dialect extension keys (llama.cpp /
    Ollama spellings) by the OpenAI adapter (issue #36)."""

    extra: dict[str, Any] = Field(default_factory=dict)
    """Non-standard keys the server reported (the SDK retains them in
    ``model_extra``). Verbatim passthrough — interpretation belongs to
    ``capabilities.derive_model_tags`` (issue #189)."""
