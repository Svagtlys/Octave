# Design: User-Initiated MCP Tool Calls via `!command`

> Issue: [#113](https://github.com/Svagtlys/Octave/issues/113) — feat(ui): user-initiated MCP tool calls via !command with form fields
> Branch: `feature/user-initiated-mcp-tool-calls` · Draft PR: [#178](https://github.com/Svagtlys/Octave/pull/178)
> Date: 2026-12-01

## Problem

Users can only invoke MCP tools indirectly (the model decides). Power users want to run a tool
directly from a session composer — typing `!tool-name`, filling a form generated from the tool's
JSON Schema (no hand-written JSON), and seeing the result both in the transcript and in the
model's context on the following turn.

## Decisions (from brainstorming)

| # | Question | Decision |
|---|----------|----------|
| 1 | Tool addressing | Server-qualified `!server-name/tool-name` with an autocomplete dropdown |
| 2 | Execution surface | New REST endpoint; live updates ride the existing post-commit hub broadcast |
| 3 | Form generation | Pragmatic schema subset: typed inputs for string/number/integer/boolean/enum, required validation, raw-JSON textarea fallback for nested/complex types |
| 4 | Model context | Protocol fidelity: `call_id`/`server_id` on tool event payloads; `_transcript_messages` rebuilds `assistant(tool_calls)` + `role=tool` messages; legacy events skipped |
| 5 | Form placement | Modal dialog (reuses the `Modal` pattern from `McpServerForm`); composer text clears on selection |
| 6 | Card persistence | Yes — extend the transcript API and `MessageList` so tool cards survive reload (closes the known follow-up in `ToolCallCard`'s docstring) |
| 7 | Fleet tool discovery | New `GET /api/mcp/tools` fleet snapshot endpoint; frontend fetches lazily on first `!`, caches per session view |

## Architecture

```mermaid
sequenceDiagram
    participant U as User
    participant CI as ChatInput
    participant TM as ToolCallModal
    participant API as REST /api
    participant TR as ToolRegistry
    participant ES as EventStore
    participant Hub as SessionHub
    participant SC as SessionChatView

    U->>CI: types "!"
    CI->>API: GET /api/mcp/tools (lazy, cached)
    API-->>CI: fleet tool list
    U->>CI: picks server/tool from dropdown
    CI->>TM: open modal (composer clears)
    U->>TM: fills schema-generated form, Run
    TM->>API: POST /api/sessions/{id}/tool-calls
    API->>TR: call_tool(server_id, tool_name, arguments)
    API->>ES: append tool_call + tool_result events
    API->>Hub: broadcast merged tool_result event frame
    API-->>TM: 201 merged result (seq-keyed)
    Hub-->>SC: event frames (other tabs / dedupe by seq)
    SC->>SC: render ToolCallCard in transcript
    Note over ES: next turn: _transcript_messages rebuilds<br/>assistant tool_calls + role=tool messages
```

## Component Design

### 1. Fleet tool discovery — `GET /api/mcp/tools`

New route in `backend/src/octave/routes/mcp_servers.py` (under the same router/auth).

- Source: `ToolRegistry.inventory()` — one snapshot of every registered server
  (stale entries refresh synchronously; last-known-good on discovery failure).
- Response: `{ tools: [{ server_id, server_name, state, name, description, input_schema }] }`.
  Flat list; `state` is the server's lifecycle state.
- Auth: any authenticated user (mirrors `GET /servers/{id}/tools` — reading is visibility).
- Frontend (`frontend/src/lib/api/mcpTools.ts`): `fetchFleetTools()`; `SessionChatView` fetches
  lazily on first `!` and caches for the view's lifetime. The autocomplete lists only
  `state === 'connected'` servers; others are invisible until connected.

### 2. Composer autocomplete (`ChatInput`)

- Trigger: a `!` token at the start of the input, continuing while the token matches
  `!server/tool` (no whitespace inside the token). Any other text → normal `user_message` send.
- Dropdown: filtered case-insensitively against `server/tool` and tool description; keyboard
  navigation (arrows/Enter/Escape) per existing UI conventions; shows `server/tool` + description.
- Selection clears the composer and calls `onToolSelected(tool)`; `SessionChatView` opens the modal.
- Unknown/partial `!text` with no matching tool: the dropdown shows a "no matching tools" hint;
  pressing send falls through to sending it as a normal message (no silent swallowing).

### 3. Tool modal — `ToolCallModal` + schema form generator

New `frontend/src/components/chat/ToolCallModal.tsx` + `frontend/src/lib/schemaForm.ts`.

- Modal: reuses `components/ui/Modal` (same pattern as `McpServerForm`); header = tool name +
  description; footer = Cancel / Run.
- `schemaForm.ts` (pure, unit-testable): given `input_schema`, produce field descriptors:
  - `string` → `Input`
  - `number` / `integer` → number `Input` (integer rejects non-integers client-side)
  - `boolean` → `Checkbox`
  - `enum` (any type with `enum`) → `Select`
  - `object` / `array` / `anyOf` / `oneOf` / missing type → raw JSON `textarea` fallback
    (labeled with the property name; parsed with `JSON.parse` on submit, parse error → field error)
- Validation: `required` properties must be non-empty; number fields must parse; fallback
  textareas must parse as JSON. Client-side only — the server trusts the client on argument
  shape (the MCP server is the source of truth; failures come back as `is_error` results).
- Submit: build `arguments` object from fields (omitting empty optional fields). Run button
  shows "Running…", modal stays open until the response; then closes. HTTP-level failures
  (404/409/5xx) surface inline in the modal; MCP-level tool failure (`is_error=true`) closes
  the modal — the card in the transcript carries the error state.

### 4. Execution endpoint — `POST /api/sessions/{session_id}/tool-calls`

New route in `backend/src/octave/routes/sessions.py`.

- Request: `{ server_id: str, tool_name: str, arguments: dict }`.
- Access gate: owner or current participant (same verdict pattern as `summaries._access_gate`)
  — 404 unknown session, 403 non-member.
- Execution: `ToolRegistry.call_tool(server_id, tool_name, arguments)`.
  - Unknown server id → `McpConfigError` → **409** "server is not connected".
  - MCP-level tool failure → `ToolResult(is_error=True)` → **succeeds** (201) with an error
    result persisted; the tool ran and failed, which is transcript content, not an HTTP error.
  - Transport/JSON-RPC errors (`McpError` subclasses) → **502** with the error message.
- Persistence (one transaction, commit, then broadcast — mirrors `_handle_user_message`):
  1. `EventStore.append(kind=tool_call, author_participant_id=<requesting user's participant>, payload={call_id, server_id, tool, exposed_tool, arguments})`
  2. `EventStore.append(kind=tool_result, author_participant_id=<same>, payload={call_id, server_id, tool, exposed_tool, content, is_error})`
  3. `commit()`
  4. Broadcast one merged `tool_result` event frame to the hub (see §7).
- Response: **201** `{ call_id, seq, tool_call_seq, tool, server_id, arguments, content, is_error }`
  (`seq` = the `tool_result` event's seq — the frontend's dedupe key).
- `call_id`: generated server-side (`uuid4().hex`, prefixed `call_`); returned in the response
  and carried in the broadcast so all clients correlate the pair.
- `exposed_tool`: the provider-exposed name computed by a new public helper
  `octave.tools.exposed_tool_name(server_name, tool_name)` (extracts the existing
  `_exposed_name` logic in `translate.py`; `_exposed_name` becomes a thin call to it).
  Model history must reference names the provider knows; the UI displays `tool` (original).

### 5. Tool event payload shape (canonical, both writers)

`tool_call`:
```json
{"call_id": "call_ab12…", "server_id": "srv", "tool": "read", "exposed_tool": "mcp__fs__read", "arguments": "{\"path\": \"notes.md\"}"}
```
`tool_result`:
```json
{"call_id": "call_ab12…", "server_id": "srv", "tool": "read", "exposed_tool": "mcp__fs__read", "content": "…", "is_error": false}
```

- `arguments` is a JSON **string** (matches `inference.types.ToolCall.arguments`).
- `tool` = original MCP tool name (UI display); `exposed_tool` = provider name (model history).
- `EventStore` keeps pass-through dict validation for these kinds (no pydantic payload model
  added — the types-module docstring assigns payload validation to consumers; both writers
  build payloads explicitly).
- `_record_bracket` (`turn_runner.py`) updated to emit this shape for agent-initiated calls:
  it already holds the `ProviderToolset`; it reverse-resolves `call.name` (exposed) through
  `toolset.routes` to get `server_id` + original `tool`, and uses the loop-assigned
  `call.id` for the event pair.

### 6. Model context — `_transcript_messages` rebuild

`backend/src/octave/agent/router.py`:

- Consecutive `tool_call` events (same author, adjacent in seq) → one `Message(role="assistant",
  content="", tool_calls=[ToolCall(id=call_id, name=exposed_tool, arguments=arguments)])`.
- Each following `tool_result` → `Message(role="tool", tool_call_id=call_id, name=exposed_tool, content=content)`.
- Pairing discipline: only emit a `tool_call` if a `tool_result` with the same `call_id` exists
  in the window (crashed turns leave dangling calls — skipped with a debug log). A `tool_result`
  without a prior matching call is skipped with a debug log.
- Legacy events (payload without `call_id`) → skipped with a debug log (today's behavior).
- `SYSTEM` / `CONTEXT_INJECTION` keep their current skip behavior.
- Rationale: wire-valid OpenAI multi-turn history for both user-initiated and agent-initiated
  calls; token growth is bounded by the existing context budget logic.

### 7. Persistent tool cards (transcript API + UI)

Backend (`session_store.list_message_page` + `routes/sessions.py`):

- The transcript-page query widens to a new kinds tuple
  `(user_message, assistant_message, tool_call, tool_result)`.
  **`_MESSAGE_KINDS` stays as-is for session-list previews** (`last_message` remains chat-only).
- `TranscriptMessageResponse` gains optional fields: `tool`, `server_id`, `call_id`,
  `exposed_tool`, `arguments`, `is_error`. `_to_transcript_row` branches by kind:
  `tool_call` → `content: null`, `arguments` set; `tool_result` → `content` set, `is_error` set.
- Hub broadcast for user-initiated calls: a merged frame
  `{ type: "event", session_id, seq: <result seq>, kind: "tool_result", author, tool, server_id, call_id, arguments, content, is_error }`
  — `arguments` rides along from the call event so one frame renders a complete card.
  Agent-initiated turns keep streaming their existing `stream_tool_*` frames.

Frontend (`useSessionSocket`, `SessionChatView`, `MessageList`):

- `TranscriptMessage` type extended with the optional tool fields.
- `handleFrame`: `tool_call`/`tool_result` kinds now append (previously dropped by the
  `isChat` filter). Merged rendering pairs a `tool_call` row with its `tool_result` by
  `call_id` (adjacent in seq order); `MessageList` renders the pair as one `ToolCallCard`
  (status: `done` / `error` from `is_error`; a call with no paired result renders `error` —
  the turn died mid-flight). Dedupe by `seq` uses the existing guard.
- `ToolCallCard` gains a `server` prop shown as a `Badge` next to the friendly tool name.
- Live user-initiated flow: the POST response appends the merged row immediately (keyed by
  `seq`); hub echoes from other tabs dedupe against it.

## Error Handling Summary

| Failure | Surface |
|---|---|
| Unknown `server_id` | HTTP 409, inline modal error |
| Server connecting/crashed at call time | HTTP 409 (`McpConfigError`), inline modal error |
| Transport / JSON-RPC error | HTTP 502, inline modal error |
| MCP tool-level failure (`is_error=true`) | 201; transcript card renders error state |
| Non-member calling | HTTP 403 |
| Unknown session | HTTP 404 |
| Malformed JSON in fallback textarea | Client-side field error, no request sent |
| Legacy tool events in history | Skipped in `_transcript_messages` with debug log |

## Testing

Backend (pytest, existing `tests/routes/` + `tests/agent/` conventions):
- `test_mcp_tools_endpoint`: fleet snapshot shape, auth required, stale-refresh behavior.
- `test_sessions.py` additions: tool-call route success (events persisted with canonical
  payload, broadcast frame), unknown server 409, transport error 502, tool-level `is_error`
  201, access gate 403/404.
- `test_turn_runner.py`: `_record_bracket` emits `call_id`/`server_id`/`tool`/`exposed_tool`.
- `test_router.py`: `_transcript_messages` rebuild (assistant tool_calls + role=tool pairing,
  dangling-call skip, legacy skip, mixed transcript ordering).
- `test_session_store.py` / transcript route tests: widened kinds, optional fields, preview
  kinds unchanged.

Frontend (vitest + existing `tests/` layout):
- `schemaForm.ts` unit tests: each field type, enum select, required validation, nested/anyOf
  fallback, JSON parse errors.
- `ChatInput.test.tsx`: `!` trigger, filtering, keyboard select, non-`!` passthrough.
- `ToolCallModal` tests: render fields from schema, submit payload shape, running state,
  inline HTTP error.
- `MessageList.test.tsx`: tool_call+tool_result pair → single card; error state; unpaired call.
- `SessionChatView.test.tsx`: modal open on select, POST on submit, merged-row append + dedupe.

## Out of Scope

- Streaming partial results for user-initiated calls (single-shot execution).
- Non-text MCP content blocks (images/resources) — text-only, matching `McpClient.call_tool`.
- Result pagination / truncation limits (follow-up if transcripts grow unwieldy).
- Permission tiers — any session member may run any connected server's tools.

## Follow-ups

- Commit this design doc on the first implementation commit (architect mode cannot run git).
