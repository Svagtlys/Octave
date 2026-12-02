# User-Initiated MCP Tool Calls Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Users invoke MCP tools directly from a session composer via `!server/tool`, fill a schema-generated form, and the result enters both the transcript and model context on the next turn.

**Architecture:** New REST endpoints (`GET /api/mcp/tools` fleet snapshot, `POST /api/sessions/{id}/tool-calls` execution) sit on the existing `ToolRegistry`. Execution appends canonical `tool_call`/`tool_result` events through `EventStore` and broadcasts a merged frame via `SessionHub`. `_transcript_messages` rebuilds provider-valid tool messages from events; the transcript API widens to tool kinds so `ToolCallCard`s persist across reloads.

**Tech Stack:** Python 3.13 / FastAPI / SQLAlchemy async / pytest (uv); React 19 / TypeScript / vitest / CSS modules.

**Spec:** [`.agents/specs/2026-12-01-user-initiated-mcp-tool-calls-design.md`](./2026-12-01-user-initiated-mcp-tool-calls-design.md)

**Commands:** backend tests run from `backend/`: `uv run pytest <target> -q`. Frontend from `frontend/`: `npx vitest run <target>`. Commits from repo root.

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `backend/src/octave/tools/translate.py` | Modify | Public `exposed_tool_name()` helper (extracted from `_exposed_name`) |
| `backend/src/octave/tools/__init__.py` | Modify | Export `exposed_tool_name` |
| `backend/src/octave/routes/mcp_servers.py` | Modify | `GET /api/mcp/tools` fleet snapshot endpoint |
| `backend/src/octave/agent/turn_runner.py` | Modify | `_record_bracket` emits canonical payloads (`call_id`, `server_id`, `tool`, `exposed_tool`) |
| `backend/src/octave/agent/router.py` | Modify | `_transcript_messages` rebuilds assistant `tool_calls` + `role=tool` messages |
| `backend/src/octave/db/session_store.py` | Modify | Transcript-page queries include tool kinds; `TranscriptMessageRow` gains tool fields |
| `backend/src/octave/routes/sessions.py` | Modify | `POST /{session_id}/tool-calls`; `TranscriptMessageResponse` gains optional tool fields |
| `frontend/src/lib/api/mcpTools.ts` | Modify | `fetchFleetTools()` + `FleetTool` type |
| `frontend/src/lib/api/sessions.ts` | Modify | `callSessionTool()`; `TranscriptMessage` gains optional tool fields |
| `frontend/src/lib/schemaForm.ts` | Create | Pure JSON-Schema → field-descriptor + validation logic |
| `frontend/src/components/chat/ChatInput.tsx` | Modify | `!` autocomplete dropdown |
| `frontend/src/components/chat/ToolCallModal.tsx` + `.module.css` | Create | Schema-generated tool form modal |
| `frontend/src/components/chat/ToolCallCard.tsx` | Modify | Optional `server` badge prop |
| `frontend/src/components/chat/MessageList.tsx` | Modify | Render persisted tool rows as `ToolCallCard`s |
| `frontend/src/lib/api/useSessionSocket.ts` | Modify | Event frame type gains optional tool fields |
| `frontend/src/views/SessionChatView.tsx` | Modify | Wire autocomplete, modal, POST, tool event frames |

Backend tasks 1–7 first (each independently green), then frontend tasks 8–14.

---

## Task 1: Public `exposed_tool_name` helper

**Files:**
- Modify: `backend/src/octave/tools/translate.py:32-35`
- Modify: `backend/src/octave/tools/__init__.py`
- Test: `backend/tests/tools/test_translate.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/tools/test_translate.py`:

```python
def test_exposed_tool_name_matches_translator_output():
    from octave.tools import exposed_tool_name
    from octave.tools.translate import _exposed_name

    assert exposed_tool_name("fs", "read") == "mcp__fs__read"
    # Sanitization + truncation behave exactly like the translator.
    assert exposed_tool_name("my server!", "do it") == "mcp__my_server___do_it"
    long_name = exposed_tool_name("s" * 40, "t" * 40)
    assert len(long_name) <= 64
    assert long_name == _exposed_name("s" * 40, "t" * 40)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/tools/test_translate.py -q` (from `backend/`)
Expected: FAIL — `ImportError: cannot import name 'exposed_tool_name'`

- [ ] **Step 3: Implement** — in `translate.py`, replace `_exposed_name` (lines 32-35) with:

```python
def exposed_tool_name(server_name: str, tool_name: str) -> str:
    """``mcp__<server>__<tool>``, sanitized and truncated to 64 chars.

    Public surface (issue #113): writers of tool transcript events need the
    provider-exposed name without importing the private translator helper.
    """
    name = f"{_NAME_PREFIX}__{_sanitize(server_name)}__{_sanitize(tool_name)}"
    return name[:_MAX_NAME_LENGTH]


def _exposed_name(server_name: str, tool_name: str) -> str:
    return exposed_tool_name(server_name, tool_name)
```

In `backend/src/octave/tools/__init__.py`, add the import and export:

```python
from octave.tools.translate import exposed_tool_name, translate_tools
```

and add `"exposed_tool_name",` to `__all__` (alphabetical: after `"ToolTranslationError"`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/tools/ -q`
Expected: PASS (new test + existing translator tests unchanged)

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/tools/translate.py backend/src/octave/tools/__init__.py backend/tests/tools/test_translate.py
git commit -m "feat(tools): expose exposed_tool_name helper for transcript writers (#113)"
```

---

## Task 2: Fleet tool snapshot endpoint `GET /api/mcp/tools`

**Files:**
- Modify: `backend/src/octave/routes/mcp_servers.py` (append after `refresh_server_tools`, ~line 535)
- Test: `backend/tests/routes/test_mcp_servers_routes.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/routes/test_mcp_servers_routes.py`. This test file builds an app with a fake manager/registry; follow its existing app-fixture pattern (see `tests/routes/test_mcp_servers_routes.py` top). Add a test that wires a fake `ToolRegistry` exposing `inventory()`:

```python
async def test_fleet_tools_lists_all_servers(mcp_app_factory) -> None:
    """GET /api/mcp/tools returns one flat row per tool across servers."""
    app, _ = mcp_app_factory  # reuse the module's existing fixture
    # The fixture registers a fake registry on app.state.mcp_registry with
    # inventories: server "s1"/"Alpha" (connected) with tool read, and
    # "s2"/"Beta" (crashed) with tool write. If the fixture differs, adapt
    # the fake to two ServerToolInventory entries.
    async with await _client(app) as client:
        await _bootstrap(client)
        response = await client.get("/api/mcp/tools")
    assert response.status_code == 200
    tools = response.json()["tools"]
    assert {t["server_id"] for t in tools} == {"s1", "s2"}
    assert tools[0]["state"] in {
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    }
    assert {"name", "description", "input_schema"} <= set(tools[0])


async def test_fleet_tools_requires_auth(mcp_app_factory) -> None:
    app, _ = mcp_app_factory
    async with await _client(app) as client:
        assert (await client.get("/api/mcp/tools")).status_code == 401
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/routes/test_mcp_servers_routes.py -q -k fleet_tools`
Expected: FAIL — 404 (route missing). If the fixture names differ, read the test file and adapt to the actual fixture/fixture-factory names before proceeding.

- [ ] **Step 3: Implement** — append to `backend/src/octave/routes/mcp_servers.py`:

```python
class FleetToolView(BaseModel):
    """One tool with its server identity for composer autocomplete (#113)."""

    server_id: str
    server_name: str
    state: Literal[
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    ]
    name: str
    description: str | None
    input_schema: dict[str, Any]


class FleetToolsResponse(BaseModel):
    tools: list[FleetToolView]


@router.get("/tools")
async def list_fleet_tools(
    user: Annotated[User, Depends(get_current_user)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> FleetToolsResponse:
    """Fleet-wide tool snapshot for the composer's `!` autocomplete (issue
    #113). Any authenticated user — reading is visibility, mirroring
    GET /servers/{id}/tools. Stale inventories refresh synchronously."""
    inventories = await registry.inventory()
    return FleetToolsResponse(
        tools=[
            FleetToolView(
                server_id=inv.server_id,
                server_name=inv.server_name,
                state=inv.state,  # type: ignore[arg-type]
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
            )
            for inv in inventories
            for tool in inv.tools
        ]
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/routes/test_mcp_servers_routes.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/routes/mcp_servers.py backend/tests/routes/test_mcp_servers_routes.py
git commit -m "feat(api): fleet tool snapshot GET /api/mcp/tools (#113)"
```

---

## Task 3: Canonical tool event payloads in `_record_bracket`

**Files:**
- Modify: `backend/src/octave/agent/turn_runner.py:66-137`
- Test: `backend/tests/agent/test_turn_runner.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/agent/test_turn_runner.py` (follow the file's existing fake-adapter/registry setup; read the file first and reuse its helpers):

```python
async def test_record_bracket_emits_canonical_tool_payloads(turn_runner_env) -> None:
    """tool_call/tool_result events carry call_id, server_id, tool, exposed_tool."""
    # turn_runner_env: the module's existing fixture that runs a turn with a
    # fake adapter emitting one tool call (exposed name "mcp__alpha__echo",
    # arguments '{"x": 1}') then a final text reply, against a fake registry
    # whose routes map "mcp__alpha__echo" -> ToolRoute(server_id="s1",
    # tool_name="echo").
    events = await turn_runner_env.read_events()
    call = next(e for e in events if e.kind == "tool_call")
    result = next(e for e in events if e.kind == "tool_result")
    assert call.payload["call_id"]
    assert call.payload["server_id"] == "s1"
    assert call.payload["tool"] == "echo"
    assert call.payload["exposed_tool"] == "mcp__alpha__echo"
    assert call.payload["arguments"] == '{"x": 1}'
    assert result.payload["call_id"] == call.payload["call_id"]
    assert result.payload["tool"] == "echo"
    assert result.payload["is_error"] is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/agent/test_turn_runner.py -q -k canonical`
Expected: FAIL — payload missing `call_id` (KeyError or assertion).

- [ ] **Step 3: Implement** — in `turn_runner.py`:

1. In `run_turn`, pass the toolset into the bracket recorder:

```python
        turn = await loop.run(list(messages), toolset, model=model)
        await self._record_bracket(
            instance, turn.messages[len(messages) :], toolset.routes
        )
```

2. Add imports at the top: `from octave.tools.types import ToolRoute` and `import uuid`.

3. Replace `_record_bracket` (lines 105-136) with:

```python
    async def _record_bracket(
        self,
        instance: RunningAgent,
        appended: Sequence[Message],
        routes: dict[str, ToolRoute],
    ) -> None:
        """Record tool events in the turn bracket (canonical payloads per
        issue #113: call_id + server_id + original/exposed names). The final
        assistant message (no tool_calls) is skipped — the router records it."""
        author = await self._session.scalar(
            select(Participant.id).where(Participant.agent_id == instance.agent_id)
        )
        for message in appended:
            if message.tool_calls:
                for call in message.tool_calls:
                    route = routes.get(call.name)
                    await self._events.append(
                        instance.session_id,
                        EventKind.TOOL_CALL,
                        author_participant_id=author,
                        payload={
                            "call_id": call.id or f"call_{uuid.uuid4().hex}",
                            "server_id": route.server_id if route else "",
                            "tool": route.tool_name if route else call.name,
                            "exposed_tool": call.name,
                            "arguments": call.arguments or "{}",
                        },
                    )
            elif message.role == "tool":
                content = message.content or ""
                route = routes.get(message.name or "")
                await self._events.append(
                    instance.session_id,
                    EventKind.TOOL_RESULT,
                    author_participant_id=author,
                    payload={
                        "call_id": message.tool_call_id
                        or f"call_{uuid.uuid4().hex}",
                        "server_id": route.server_id if route else "",
                        "tool": route.tool_name if route else (message.name or ""),
                        "exposed_tool": message.name or "",
                        "content": content,
                        "is_error": content.startswith(_TOOL_ERROR_PREFIX),
                    },
                )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/agent/test_turn_runner.py -q`
Expected: PASS (update any existing bracket assertions that checked the old `{tool, content}` shape to the canonical shape).

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/agent/turn_runner.py backend/tests/agent/test_turn_runner.py
git commit -m "feat(agent): canonical tool event payloads with call_id/server_id (#113)"
```

---

## Task 4: `_transcript_messages` rebuilds tool messages

**Files:**
- Modify: `backend/src/octave/agent/router.py:282-297`
- Test: `backend/tests/agent/test_router.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/agent/test_router.py` (reuse the module's `_event` helper for building `Event` rows; create one if absent):

```python
def _event(seq: int, kind: EventKind, payload: dict) -> Event:
    event = Event(id=f"e{seq}", session_id="s1", seq=seq, kind=str(kind), payload=payload)
    return event


def test_transcript_messages_rebuilds_tool_pairing() -> None:
    events = [
        _event(1, EventKind.USER_MESSAGE, {"content": "run it"}),
        _event(2, EventKind.TOOL_CALL, {
            "call_id": "c1", "server_id": "s", "tool": "echo",
            "exposed_tool": "mcp__s__echo", "arguments": '{"x": 1}',
        }),
        _event(3, EventKind.TOOL_CALL, {
            "call_id": "c2", "server_id": "s", "tool": "echo",
            "exposed_tool": "mcp__s__echo", "arguments": '{"x": 2}',
        }),
        _event(4, EventKind.TOOL_RESULT, {
            "call_id": "c1", "server_id": "s", "tool": "echo",
            "exposed_tool": "mcp__s__echo", "content": "one", "is_error": False,
        }),
        _event(5, EventKind.TOOL_RESULT, {
            "call_id": "c2", "server_id": "s", "tool": "echo",
            "exposed_tool": "mcp__s__echo", "content": "two", "is_error": False,
        }),
        _event(6, EventKind.ASSISTANT_MESSAGE, {"content": "done"}),
    ]
    messages = _transcript_messages(events)
    assert messages[0] == Message(role="user", content="run it")
    assert messages[1].role == "assistant" and messages[1].tool_calls
    assert [c.id for c in messages[1].tool_calls] == ["c1", "c2"]
    assert messages[1].tool_calls[0].name == "mcp__s__echo"
    assert messages[2].role == "tool" and messages[2].tool_call_id == "c1"
    assert messages[3].role == "tool" and messages[3].tool_call_id == "c2"
    assert messages[4] == Message(role="assistant", content="done")


def test_transcript_messages_skips_dangling_and_legacy() -> None:
    events = [
        # Legacy call without call_id -> skipped.
        _event(1, EventKind.TOOL_CALL, {"tool": "echo", "arguments": "{}"}),
        # Call with no matching result anywhere -> skipped.
        _event(2, EventKind.TOOL_CALL, {
            "call_id": "gone", "server_id": "s", "tool": "x",
            "exposed_tool": "mcp__s__x", "arguments": "{}",
        }),
        # Result with no matching call -> skipped.
        _event(3, EventKind.TOOL_RESULT, {
            "call_id": "orphan", "content": "x", "is_error": False,
        }),
        _event(4, EventKind.USER_MESSAGE, {"content": "hi"}),
    ]
    assert all(m.role != "tool" for m in _transcript_messages(events))
    assert len(_transcript_messages(events)) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/agent/test_router.py -q -k transcript_messages`
Expected: FAIL — tool messages dropped (old skip-everything behavior).

- [ ] **Step 3: Implement** — replace `_transcript_messages` (lines 282-297) in `router.py`:

```python
def _transcript_messages(events: list[Event]) -> list[Message]:
    """Transcript → chat messages (issue #113): paired tool_call/tool_result
    events rebuild into provider-valid assistant(tool_calls) + role=tool
    history. A call is emitted only when a result with the same ``call_id``
    exists in the window; dangling calls, orphan results, and legacy events
    without ``call_id`` are skipped with a debug log."""
    results = {
        event.payload["call_id"]
        for event in events
        if event.kind == EventKind.TOOL_RESULT
        and isinstance(event.payload, dict)
        and event.payload.get("call_id")
    }
    messages: list[Message] = []
    pending: list[ToolCall] = []

    def drop_pending(reason: str) -> None:
        if pending:
            logger.debug("dropping %d tool_calls | %s", len(pending), reason)
            pending.clear()

    for event in events:
        if event.kind == EventKind.USER_MESSAGE:
            drop_pending("boundary before user message")
            messages.append(Message(role="user", content=event.payload["content"]))
        elif event.kind == EventKind.ASSISTANT_MESSAGE:
            drop_pending("boundary before assistant message")
            messages.append(
                Message(role="assistant", content=event.payload["content"])
            )
        elif event.kind == EventKind.TOOL_CALL:
            payload = event.payload if isinstance(event.payload, dict) else {}
            call_id = payload.get("call_id")
            if not call_id or call_id not in results:
                logger.debug(
                    "skipping unpaired/legacy tool_call | kind=%s seq=%s",
                    event.kind, event.seq,
                )
                continue
            pending.append(
                ToolCall(
                    id=call_id,
                    name=payload.get("exposed_tool") or payload.get("tool") or "",
                    arguments=payload.get("arguments") or "{}",
                )
            )
        elif event.kind == EventKind.TOOL_RESULT:
            payload = event.payload if isinstance(event.payload, dict) else {}
            call_id = payload.get("call_id")
            if not call_id:
                logger.debug("skipping legacy tool_result | seq=%s", event.seq)
                continue
            if pending:
                messages.append(
                    Message(role="assistant", content="", tool_calls=list(pending))
                )
                pending.clear()
            messages.append(
                Message(
                    role="tool",
                    content=payload.get("content") or "",
                    tool_call_id=call_id,
                    name=payload.get("exposed_tool") or payload.get("tool") or None,
                )
            )
        else:
            logger.debug(
                "skipping non-message event | kind=%s seq=%s", event.kind, event.seq
            )
    drop_pending("unfulfilled calls at transcript end")
    return messages
```

Add `ToolCall` to the `octave.inference.types` import at the top of `router.py` (it already imports `Message` from there).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/agent/test_router.py -q`
Expected: PASS (existing assertions that tool events are skipped still hold for legacy/unpaired events)

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/agent/router.py backend/tests/agent/test_router.py
git commit -m "feat(agent): rebuild tool-call history in _transcript_messages (#113)"
```

---

## Task 5: Transcript store queries include tool kinds

**Files:**
- Modify: `backend/src/octave/db/session_store.py:35,56-68,71-85,236-289`
- Test: `backend/tests/db/test_session_store.py`

- [ ] **Step 1: Write the failing test** — append to `backend/tests/db/test_session_store.py` (reuse the module's existing `store`/`session_id` fixtures):

```python
async def test_list_message_page_includes_tool_kinds(store, session_id) -> None:
    events = EventStore(store._session)  # module fixture provides the store's session
    await events.append(session_id, EventKind.USER_MESSAGE, payload={"content": "hi"})
    await events.append(session_id, EventKind.TOOL_CALL, payload={
        "call_id": "c1", "server_id": "s1", "tool": "echo",
        "exposed_tool": "mcp__s1__echo", "arguments": '{"x": 1}',
    })
    await events.append(session_id, EventKind.TOOL_RESULT, payload={
        "call_id": "c1", "server_id": "s1", "tool": "echo",
        "exposed_tool": "mcp__s1__echo", "content": "one", "is_error": True,
    })
    rows = await store.list_message_page(session_id, after_seq=0, limit=10)
    assert [row.kind for row in rows] == [
        "user_message", "tool_call", "tool_result",
    ]
    call_row, result_row = rows[1], rows[2]
    assert call_row.call_id == "c1"
    assert call_row.server_id == "s1"
    assert call_row.tool == "echo"
    assert call_row.exposed_tool == "mcp__s1__echo"
    assert call_row.arguments == '{"x": 1}'
    assert call_row.content is None
    assert result_row.content == "one"
    assert result_row.is_error is True
    assert result_row.arguments is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/db/test_session_store.py -q -k tool_kinds`
Expected: FAIL — tool rows missing / no `call_id` attribute.

- [ ] **Step 3: Implement** — in `session_store.py`:

1. After line 35 add:

```python
_TOOL_KINDS = (str(EventKind.TOOL_CALL), str(EventKind.TOOL_RESULT))
_TRANSCRIPT_PAGE_KINDS = _MESSAGE_KINDS + _TOOL_KINDS
"""Transcript-page filter (issue #113): chat rows plus tool cards. Session
preview subqueries keep _MESSAGE_KINDS — tool events never produce a preview."""
```

2. Extend `TranscriptMessageRow` (after the `thinking` field, lines 67-68):

```python
    call_id: str | None = None
    """Tool event pairing key (issue #113); None on non-tool rows."""
    server_id: str | None = None
    tool: str | None = None
    """Original (unprefixed) MCP tool name on tool rows."""
    exposed_tool: str | None = None
    """Provider-exposed name (mcp__server__tool) on tool rows."""
    arguments: str | None = None
    """Raw JSON arguments string on tool_call rows."""
    is_error: bool | None = None
    """MCP-level failure flag on tool_result rows."""
```

3. Extend `_to_transcript_row` (lines 71-85) — build the payload dict once, branch by kind:

```python
def _to_transcript_row(row: Any) -> TranscriptMessageRow:
    """Map a joined ``(seq, kind, label, payload, created_at)`` row; corrupt
    payloads degrade to ``content=None`` (preview-subquery tolerance). Tool
    kinds extract their canonical payload fields (issue #113)."""
    raw: Any = row.payload
    payload = raw if isinstance(raw, dict) else {}
    if row.kind in _TOOL_KINDS:
        return TranscriptMessageRow(
            seq=row.seq,
            kind=row.kind,
            author_label=row.label,
            content=payload.get("content"),
            created_at=row.created_at,
            call_id=payload.get("call_id"),
            server_id=payload.get("server_id"),
            tool=payload.get("tool"),
            exposed_tool=payload.get("exposed_tool"),
            arguments=payload.get("arguments"),
            is_error=payload.get("is_error"),
        )
    return TranscriptMessageRow(
        seq=row.seq,
        kind=row.kind,
        author_label=row.label,
        content=payload.get("content") if isinstance(raw, dict) else None,
        created_at=row.created_at,
        thinking=payload.get("thinking"),
    )
```

4. In BOTH `list_message_page` (line 253) and `list_message_page_before` (line 281), change `Event.kind.in_(_MESSAGE_KINDS)` to `Event.kind.in_(_TRANSCRIPT_PAGE_KINDS)`. Do NOT touch the preview subqueries inside `list_sessions` (~lines 139-141).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/db/test_session_store.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/db/session_store.py backend/tests/db/test_session_store.py
git commit -m "feat(db): transcript page queries include tool events (#113)"
```

---

## Task 6: `POST /api/sessions/{id}/tool-calls` + widened transcript response

**Files:**
- Modify: `backend/src/octave/routes/sessions.py`
- Test: `backend/tests/routes/test_sessions.py`

- [ ] **Step 1: Write the failing tests** — append to `backend/tests/routes/test_sessions.py`. The tool-calls route needs a fake registry on `app.state.mcp_registry`; add a tiny fake and an app variant:

```python
class _FakeRegistry:
    def __init__(self, result=None, error=None):
        self._result, self._error = result, error
        self.calls: list[tuple[str, str, dict]] = []

    async def call_tool(self, id, name, arguments=None):
        self.calls.append((id, name, arguments or {}))
        if self._error:
            raise self._error
        from octave.mcp.types import ToolContent, ToolResult
        return self._result or ToolResult(
            content=[ToolContent(kind="text", text="ok")], is_error=False
        )

    async def inventory(self):
        from octave.mcp.registry import ServerToolInventory
        from octave.mcp.types import ToolInfo
        return [ServerToolInventory(
            server_id="s1", server_name="Alpha", state="connected",
            tools=[ToolInfo(name="echo", description=None, input_schema={})],
        )]


def _tool_app(app_and_factory, registry):
    app, factory = app_and_factory
    app.state.mcp_registry = registry
    return app, factory


async def test_tool_call_persists_pair_and_responds(app_and_factory) -> None:
    app, factory = _tool_app(app_and_factory, _FakeRegistry())
    async with await _client(app) as client:
        await _bootstrap(client)
        session_id = (await client.post("/api/sessions", json={})).json()["id"]
        response = await client.post(
            f"/api/sessions/{session_id}/tool-calls",
            json={"server_id": "s1", "tool_name": "echo", "arguments": {"x": 1}},
        )
    assert response.status_code == 201
    body = response.json()
    assert body["tool"] == "echo" and body["is_error"] is False
    assert body["arguments"] == '{"x": 1}'
    assert body["seq"] > body["tool_call_seq"]
    async with factory() as db:
        kinds = (await db.execute(
            select(Event.kind).where(Event.session_id == session_id).order_by(Event.seq)
        )).scalars().all()
    assert kinds == ["tool_call", "tool_result"]


async def test_tool_call_maps_errors(app_and_factory) -> None:
    from octave.mcp.errors import McpConfigError, McpNotConnectedError, McpTimeoutError
    for error, status in [
        (McpConfigError("nope"), 409),
        (McpNotConnectedError("down"), 409),
        (McpTimeoutError("slow"), 502),
    ]:
        app, _ = _tool_app(app_and_factory, _FakeRegistry(error=error))
        async with await _client(app) as client:
            await _bootstrap(client)
            session_id = (await client.post("/api/sessions", json={})).json()["id"]
            response = await client.post(
                f"/api/sessions/{session_id}/tool-calls",
                json={"server_id": "s1", "tool_name": "x", "arguments": {}},
            )
        assert response.status_code == status, error


async def test_tool_call_tool_level_error_persists_as_result(app_and_factory) -> None:
    from octave.mcp.types import ToolContent, ToolResult
    registry = _FakeRegistry(
        result=ToolResult(content=[ToolContent(kind="text", text="boom")], is_error=True)
    )
    app, _ = _tool_app(app_and_factory, registry)
    async with await _client(app) as client:
        await _bootstrap(client)
        session_id = (await client.post("/api/sessions", json={})).json()["id"]
        response = await client.post(
            f"/api/sessions/{session_id}/tool-calls",
            json={"server_id": "s1", "tool_name": "echo", "arguments": {}},
        )
    assert response.status_code == 201
    assert response.json()["is_error"] is True


async def test_tool_call_access_gate(app_and_factory) -> None:
    app, _ = _tool_app(app_and_factory, _FakeRegistry())
    async with await _client(app) as client:
        await _bootstrap(client)
        assert (await client.post(
            "/api/sessions/nope/tool-calls",
            json={"server_id": "s1", "tool_name": "x", "arguments": {}},
        )).status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/routes/test_sessions.py -q -k tool_call`
Expected: FAIL — 404 (route missing).

- [ ] **Step 3: Implement** — in `backend/src/octave/routes/sessions.py`:

1. Add imports:

```python
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from octave.mcp.deps import get_tool_registry
from octave.mcp.errors import McpConfigError, McpError, McpNotConnectedError
from octave.mcp.registry import ToolRegistry
from octave.db.event_store import EventStore
from octave.db.types import EventKind
from octave.tools import exposed_tool_name
from octave.websocket.hub import get_hub
```

2. Add models after `TranscriptListResponse` (line ~72):

```python
class ToolCallRequest(BaseModel):
    server_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallResponse(BaseModel):
    call_id: str
    seq: int
    """The tool_result event's seq — the frontend's dedupe key."""
    tool_call_seq: int
    tool: str
    server_id: str
    arguments: str
    content: str
    is_error: bool
```

3. Extend `TranscriptMessageResponse` (after `thinking`, line ~62):

```python
    call_id: str | None = None
    server_id: str | None = None
    tool: str | None = None
    exposed_tool: str | None = None
    arguments: str | None = None
    is_error: bool | None = None
    """Tool card fields (issue #113); set on tool_call/tool_result rows only."""
```

and in `_to_message_response` pass them through:

```python
        call_id=row.call_id,
        server_id=row.server_id,
        tool=row.tool,
        exposed_tool=row.exposed_tool,
        arguments=row.arguments,
        is_error=row.is_error,
```

4. Add the route (after `list_session_messages`):

```python
@router.post("/{session_id}/tool-calls", status_code=201)
async def call_session_tool(
    session_id: str,
    body: ToolCallRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: AsyncSession = Depends(get_db_session),
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> ToolCallResponse:
    """User-initiated tool call (issue #113): execute one tool, persist the
    tool_call/tool_result event pair, broadcast the merged card to joined
    sockets. Access mirrors the transcript gate (owner or live participant).
    MCP-level tool failure is transcript content (201 + is_error), never an
    HTTP error; connectivity/config failures are 409, transport 502."""
    store = SessionStore(session)
    verdict = await store.resolve_access(session_id, user.id)
    if verdict == "missing":
        raise HTTPException(status_code=404, detail="Session not found")
    if verdict == "denied":
        raise HTTPException(status_code=403, detail="Not a member of this session")
    participant_id = await _require_participant_id(store, user)

    inventories = await registry.inventory()
    server_name = next(
        (inv.server_name for inv in inventories if inv.server_id == body.server_id),
        body.server_id,
    )
    try:
        result = await registry.call_tool(body.server_id, body.tool_name, body.arguments)
    except (McpConfigError, McpNotConnectedError) as exc:
        raise HTTPException(status_code=409, detail="server is not connected") from exc
    except McpError as exc:
        raise HTTPException(status_code=502, detail=f"tool execution failed: {exc}") from exc

    content = "\n".join(block.text for block in result.content)
    call_id = f"call_{uuid.uuid4().hex}"
    exposed = exposed_tool_name(server_name, body.tool_name)
    events = EventStore(session)
    call_event = await events.append(
        session_id,
        EventKind.TOOL_CALL,
        author_participant_id=participant_id,
        payload={
            "call_id": call_id,
            "server_id": body.server_id,
            "tool": body.tool_name,
            "exposed_tool": exposed,
            "arguments": json.dumps(body.arguments),
        },
    )
    result_event = await events.append(
        session_id,
        EventKind.TOOL_RESULT,
        author_participant_id=participant_id,
        payload={
            "call_id": call_id,
            "server_id": body.server_id,
            "tool": body.tool_name,
            "exposed_tool": exposed,
            "content": content,
            "is_error": result.is_error,
        },
    )
    await session.commit()
    await get_hub(request.app).broadcast(
        session_id,
        {
            "type": "event",
            "session_id": session_id,
            "seq": result_event.seq,
            "kind": str(EventKind.TOOL_RESULT),
            "author": user.display_name,
            "tool": body.tool_name,
            "server_id": body.server_id,
            "call_id": call_id,
            "arguments": call_event.payload["arguments"],
            "content": content,
            "is_error": result.is_error,
        },
    )
    return ToolCallResponse(
        call_id=call_id,
        seq=result_event.seq,
        tool_call_seq=call_event.seq,
        tool=body.tool_name,
        server_id=body.server_id,
        arguments=call_event.payload["arguments"],
        content=content,
        is_error=result.is_error,
    )
```

Add `import json` at the top.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/routes/test_sessions.py -q`
Expected: PASS. If an existing transcript test asserts tool events are excluded, update its expectation (tool rows now appear) — check tests that seed tool kinds.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/routes/sessions.py backend/tests/routes/test_sessions.py
git commit -m "feat(api): user-initiated tool calls POST /sessions/{id}/tool-calls (#113)"
```

---

## Task 7: Backend integration check

- [ ] **Step 1: Run the full backend suite**

Run: `uv run pytest -q` (from `backend/`)
Expected: all green. Fix any fallout (the widened transcript may surface tool rows in older route tests — update assertions to the canonical shape, not the old skip behavior).

- [ ] **Step 2: Commit** any remaining fixes:

```bash
git commit -am "test: align transcript expectations with tool event inclusion (#113)"
```

---

## Task 8: Schema form generator (`schemaForm.ts`)

**Files:**
- Create: `frontend/src/lib/schemaForm.ts`
- Test: `frontend/src/lib/schemaForm.test.ts`

- [ ] **Step 1: Write the failing test** — create `frontend/src/lib/schemaForm.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import { buildArguments, fieldsFromSchema } from './schemaForm';

const schema = {
  type: 'object',
  properties: {
    query: { type: 'string', description: 'Search text' },
    limit: { type: 'integer' },
    ratio: { type: 'number' },
    verbose: { type: 'boolean' },
    mode: { type: 'string', enum: ['fast', 'deep'] },
    filter: { type: 'object', properties: { tag: { type: 'string' } } },
    tags: { type: 'array', items: { type: 'string' } },
    weird: { anyOf: [{ type: 'string' }, { type: 'null' }] },
    untyped: {},
  },
  required: ['query'],
};

describe('fieldsFromSchema', () => {
  it('maps primitive kinds and marks required', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    expect(fields.map((f) => f.name)).toEqual([
      'query', 'limit', 'ratio', 'verbose', 'mode', 'filter', 'tags', 'weird', 'untyped',
    ]);
    expect(fields.find((f) => f.name === 'query')).toMatchObject({
      kind: 'string', required: true, description: 'Search text',
    });
    expect(fields.find((f) => f.name === 'mode')?.kind).toBe('enum');
    expect(fields.find((f) => f.name === 'mode')?.enumValues).toEqual(['fast', 'deep']);
    for (const complex of ['filter', 'tags', 'weird', 'untyped']) {
      expect(fields.find((f) => f.name === complex)?.kind).toBe('json');
    }
  });

  it('degrades gracefully on junk schemas', () => {
    expect(fieldsFromSchema({})).toEqual([]);
    expect(fieldsFromSchema({ properties: 'nope' } as never)).toEqual([]);
  });
});

describe('buildArguments', () => {
  it('coerces primitives, parses json fields, omits empty optionals', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    const result = buildArguments(fields, {
      query: 'hello', limit: '5', ratio: '', verbose: true, mode: 'fast',
      filter: '{"tag":"x"}', tags: '', weird: '', untyped: '',
    });
    expect(result.errors).toEqual({});
    expect(result.arguments).toEqual({ query: 'hello', limit: 5, verbose: true, mode: 'fast', filter: { tag: 'x' } });
  });

  it('reports required, numeric, integer, and JSON parse errors', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    const missing = buildArguments(fields, { query: '' });
    expect(missing.errors.query).toMatch(/required/i);
    const badNumber = buildArguments(fields, { query: 'q', limit: 'abc' });
    expect(badNumber.errors.limit).toBeDefined();
    const notInteger = buildArguments(fields, { query: 'q', limit: '1.5' });
    expect(notInteger.errors.limit).toMatch(/integer/i);
    const badJson = buildArguments(fields, { query: 'q', filter: '{' });
    expect(badJson.errors.filter).toMatch(/JSON/i);
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/lib/schemaForm.test.ts` (from `frontend/`)
Expected: FAIL — module not found.

- [ ] **Step 3: Implement** — create `frontend/src/lib/schemaForm.ts`:

```ts
// JSON Schema -> form field descriptors for the user-initiated tool modal
// (issue #113). Pragmatic subset: top-level object properties get typed
// inputs; nested/complex shapes degrade to a raw-JSON textarea. Pure module
// — no React, no I/O, unit-tested.

export type FieldKind = 'string' | 'number' | 'integer' | 'boolean' | 'enum' | 'json';

export interface SchemaField {
  name: string;
  kind: FieldKind;
  required: boolean;
  description?: string;
  enumValues?: string[];
}

export interface BuildResult {
  arguments: Record<string, unknown>;
  errors: Record<string, string>;
}

/** Raw JSON placeholder shown in fallback textareas. */
export const JSON_PLACEHOLDER = '{ }';

function kindOf(prop: Record<string, unknown>): FieldKind {
  if (Array.isArray(prop.enum)) return 'enum';
  switch (prop.type) {
    case 'string':
      return 'string';
    case 'number':
      return 'number';
    case 'integer':
      return 'integer';
    case 'boolean':
      return 'boolean';
    default:
      return 'json'; // object / array / anyOf / oneOf / missing
  }
}

export function fieldsFromSchema(schema: Record<string, unknown>): SchemaField[] {
  const properties = schema?.properties;
  if (typeof properties !== 'object' || properties === null) return [];
  const required = Array.isArray(schema.required) ? (schema.required as unknown[]) : [];
  return Object.entries(properties as Record<string, unknown>).map(([name, raw]) => {
    const prop = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {};
    const kind = kindOf(prop);
    return {
      name,
      kind,
      required: required.includes(name),
      description: typeof prop.description === 'string' ? prop.description : undefined,
      enumValues:
        kind === 'enum' ? (prop.enum as unknown[]).map(String) : undefined,
    };
  });
}

export function buildArguments(
  fields: SchemaField[],
  values: Record<string, string | boolean>
): BuildResult {
  const args: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const value = values[field.name];
    const isEmpty = value === undefined || value === '' || value === null;
    if (isEmpty) {
      if (field.required) errors[field.name] = `"${field.name}" is required`;
      continue; // omit empty optional fields
    }
    switch (field.kind) {
      case 'string':
      case 'enum':
        args[field.name] = String(value);
        break;
      case 'boolean':
        args[field.name] = Boolean(value);
        break;
      case 'number': {
        const n = Number(value);
        if (!Number.isFinite(n)) errors[field.name] = `Must be a number`;
        else args[field.name] = n;
        break;
      }
      case 'integer': {
        const n = Number(value);
        if (!Number.isInteger(n)) errors[field.name] = `Must be an integer`;
        else args[field.name] = n;
        break;
      }
      case 'json':
        try {
          args[field.name] = JSON.parse(String(value));
        } catch {
          errors[field.name] = `Invalid JSON`;
        }
        break;
    }
  }
  return { arguments: args, errors };
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/lib/schemaForm.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/schemaForm.ts frontend/src/lib/schemaForm.test.ts
git commit -m "feat(ui): schema-driven form field generator (#113)"
```

---

## Task 9: Frontend API surface (fleet tools, tool calls, transcript types)

**Files:**
- Modify: `frontend/src/lib/api/mcpTools.ts`
- Modify: `frontend/src/lib/api/sessions.ts`
- Test: `frontend/src/lib/api/mcpTools.test.ts`, `frontend/src/lib/api/sessions.test.ts`

- [ ] **Step 1: Write the failing tests** — append to `frontend/src/lib/api/mcpTools.test.ts` (reuse its `clientMocks` pattern):

```ts
it('fetchFleetTools GETs the fleet path and unwraps the envelope', async () => {
  clientMocks.get.mockResolvedValue({
    tools: [
      { server_id: 's1', server_name: 'Alpha', state: 'connected', name: 'echo', description: null, input_schema: { type: 'object' } },
    ],
  });
  const tools = await fetchFleetTools();
  expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/tools');
  expect(tools[0].server_name).toBe('Alpha');
});
```

Append to `frontend/src/lib/api/sessions.test.ts` (reuse its `mockFetch` pattern):

```ts
it('callSessionTool POSTs the tool-calls path', async () => {
  mockFetch.mockResolvedValue(async () =>
    JSON.stringify({
      call_id: 'c1', seq: 9, tool_call_seq: 8, tool: 'echo',
      server_id: 's1', arguments: '{}', content: 'ok', is_error: false,
    })
  );
  const res = await callSessionTool('a b', { server_id: 's1', tool_name: 'echo', arguments: {} });
  expect(mockFetch.mock.calls[0][0]).toContain('/api/sessions/a%20b/tool-calls');
  expect(res.call_id).toBe('c1');
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run src/lib/api/mcpTools.test.ts src/lib/api/sessions.test.ts`
Expected: FAIL — `fetchFleetTools` / `callSessionTool` not exported.

- [ ] **Step 3: Implement** — append to `frontend/src/lib/api/mcpTools.ts`:

```ts
export interface FleetTool {
  server_id: string;
  server_name: string;
  state: McpServerState;
  name: string;
  description: string | null;
  input_schema: Record<string, unknown>;
}

/** Fleet-wide tool snapshot for the composer's `!` autocomplete (issue #113). */
export async function fetchFleetTools(): Promise<FleetTool[]> {
  const res = await get<{ tools: FleetTool[] }>('/api/mcp/tools');
  return res.tools;
}
```

In `frontend/src/lib/api/sessions.ts`, extend `TranscriptMessage` (after `thinking`):

```ts
  /** Tool card fields (issue #113); set on tool_call/tool_result rows only. */
  call_id?: string | null;
  server_id?: string | null;
  tool?: string | null;
  exposed_tool?: string | null;
  arguments?: string | null;
  is_error?: boolean | null;
```

and append:

```ts
export interface ToolCallResult {
  call_id: string;
  seq: number;
  tool_call_seq: number;
  tool: string;
  server_id: string;
  arguments: string;
  content: string;
  is_error: boolean;
}

export interface ToolCallInput {
  server_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
}

/** Run one MCP tool in this session (issue #113). 201 -> the merged result. */
export async function callSessionTool(
  sessionId: string,
  input: ToolCallInput
): Promise<ToolCallResult> {
  return post<ToolCallResult>(
    `/api/sessions/${encodeURIComponent(sessionId)}/tool-calls`,
    input
  );
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run src/lib/api/mcpTools.test.ts src/lib/api/sessions.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api/mcpTools.ts frontend/src/lib/api/sessions.ts frontend/src/lib/api/mcpTools.test.ts frontend/src/lib/api/sessions.test.ts
git commit -m "feat(api): fleet tools + session tool-call client (#113)"
```

---

## Task 10: `ChatInput` `!` autocomplete

**Files:**
- Modify: `frontend/src/components/chat/ChatInput.tsx`
- Modify: `frontend/src/components/chat/ChatInput.module.css`
- Test: `frontend/tests/components/ChatInput.test.tsx`

- [ ] **Step 1: Write the failing tests** — append to `frontend/tests/components/ChatInput.test.tsx`:

```tsx
import type { FleetTool } from '../../src/lib/api/mcpTools';

const TOOLS: FleetTool[] = [
  { server_id: 's1', server_name: 'filesystem', state: 'connected', name: 'read', description: 'Read a file', input_schema: {} },
  { server_id: 's2', server_name: 'web', state: 'connected', name: 'search', description: 'Search the web', input_schema: {} },
  { server_id: 's3', server_name: 'dead', state: 'crashed', name: 'ping', description: null, input_schema: {} },
];

function renderInput(props: Partial<Parameters<typeof ChatInput>[0]> = {}) {
  const onSend = vi.fn();
  const onToolSelected = vi.fn();
  render(
    <ChatInput
      onSend={onSend}
      onToolSelected={onToolSelected}
      tools={TOOLS}
      disabled={false}
      {...props}
    />
  );
  return { onSend, onToolSelected };
}

it('shows matching tools once ! is typed', async () => {
  renderInput();
  await userEvent.type(screen.getByRole('textbox'), '!read');
  const options = await screen.findAllByRole('option');
  expect(options.map((o) => o.textContent)).toContain('filesystem/read');
  expect(options.find((o) => o.textContent?.includes('dead/ping'))).toBeUndefined();
});

it('Enter on a highlighted option selects the tool, not sends', async () => {
  const { onSend, onToolSelected } = renderInput();
  const box = screen.getByRole('textbox');
  await userEvent.type(box, '!filesystem/re{enter}');
  expect(onToolSelected).toHaveBeenCalledWith(
    expect.objectContaining({ name: 'read', server_name: 'filesystem' })
  );
  expect(onSend).not.toHaveBeenCalled();
  expect((box as HTMLTextAreaElement).value).toBe('');
});

it('Escape dismisses the dropdown; plain send still works', async () => {
  const { onSend } = renderInput();
  const box = screen.getByRole('textbox');
  await userEvent.type(box, '!');
  await userEvent.keyboard('{escape}');
  expect(screen.queryByRole('listbox')).toBeNull();
  await userEvent.clear(box);
  await userEvent.type(box, 'just talking{enter}');
  expect(onSend).toHaveBeenCalledWith('just talking');
});

it('no-match hint shows and send falls through as a message', async () => {
  const { onSend } = renderInput();
  await userEvent.type(screen.getByRole('textbox'), '!zzz{enter}');
  expect(screen.getByText(/no matching tools/i)).toBeDefined();
  expect(onSend).toHaveBeenCalledWith('!zzz');
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run tests/components/ChatInput.test.tsx`
Expected: FAIL — `onToolSelected`/`tools` props unknown, no listbox.

- [ ] **Step 3: Implement** — rewrite `ChatInput.tsx`:

```tsx
import { useCallback, useMemo, useRef, useState } from 'react';
import type { ChangeEvent, KeyboardEvent } from 'react';
import { Button, Textarea } from '../ui';
import type { FleetTool } from '../../lib/api/mcpTools';
import styles from './ChatInput.module.css';

/** ~6 visible rows before the textarea stops growing and scrolls. */
const MAX_GROW_PX = 132;

export interface ChatInputProps {
  /** Called with the trimmed text on send; the input clears. */
  onSend: (text: string) => void;
  /** Disables the textarea and Send button (socket not open). */
  disabled: boolean;
  /** Fleet tools for `!server/tool` autocomplete (issue #113). */
  tools?: FleetTool[];
  /** Called when the user picks a tool from the dropdown. */
  onToolSelected?: (tool: FleetTool) => void;
}

export interface SlashToken {
  server: string;
  tool: string;
}

/** Parse the leading `!server/tool` token, or null when the text is not an
 * autocomplete token (no `!` prefix, or whitespace inside the token). */
export function parseToolToken(text: string): SlashToken | null {
  const token = text.split(/\s/)[0];
  if (!token.startsWith('!')) return null;
  const body = token.slice(1);
  if (!body) return { server: '', tool: '' };
  const slash = body.indexOf('/');
  if (slash === -1) return { server: body, tool: '' };
  return { server: body.slice(0, slash), tool: body.slice(slash + 1) };
}

/** Case-insensitive filter over `server/tool` + description; connected only. */
export function filterTools(tools: FleetTool[], token: SlashToken): FleetTool[] {
  const query = `${token.server}/${token.tool}`.toLowerCase();
  return tools
    .filter((t) => t.state === 'connected')
    .filter((t) => {
      const id = `${t.server_name}/${t.name}`.toLowerCase();
      return id.includes(query) || (t.description ?? '').toLowerCase().includes(query);
    })
    .slice(0, 10);
}

/**
 * Chat composer (issue #44): auto-growing textarea + Send button, with the
 * `!server/tool` autocomplete dropdown (issue #113). Enter selects a
 * highlighted tool; with no dropdown (or no match) Enter sends normally.
 * Purely presentational — the fleet list and modal live in SessionChatView.
 */
export function ChatInput({ onSend, disabled, tools = [], onToolSelected }: ChatInputProps) {
  const [text, setText] = useState('');
  const [dismissed, setDismissed] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const token = parseToolToken(text);
  const matches = useMemo(
    () => (token ? filterTools(tools, token) : []),
    [tools, token]
  );
  const showDropdown = Boolean(token) && !dismissed && Boolean(onToolSelected);

  const clearText = useCallback(() => {
    setText('');
    setDismissed(false);
    const el = textareaRef.current;
    if (el) el.style.height = 'auto';
  }, []);

  const send = useCallback(() => {
    const trimmed = text.trim();
    if (!trimmed || disabled) return;
    clearText();
    onSend(trimmed);
  }, [text, disabled, onSend, clearText]);

  const select = useCallback(
    (tool: FleetTool) => {
      clearText();
      onToolSelected?.(tool);
    },
    [clearText, onToolSelected]
  );

  const handleChange = useCallback((event: ChangeEvent<HTMLTextAreaElement>) => {
    setText(event.target.value);
    setDismissed(false);
    setActiveIndex(0);
    // Auto-grow: reflow to content height, capped so the composer never
    // outgrows the transcript (scrolls beyond the cap).
    const el = event.currentTarget;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_GROW_PX)}px`;
  }, []);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (showDropdown && matches.length > 0) {
        if (event.key === 'ArrowDown') {
          event.preventDefault();
          setActiveIndex((i) => (i + 1) % matches.length);
          return;
        }
        if (event.key === 'ArrowUp') {
          event.preventDefault();
          setActiveIndex((i) => (i - 1 + matches.length) % matches.length);
          return;
        }
        if (event.key === 'Enter' && !event.shiftKey) {
          event.preventDefault();
          select(matches[activeIndex]);
          return;
        }
        if (event.key === 'Escape') {
          event.preventDefault();
          setDismissed(true);
          return;
        }
      } else if (showDropdown && token && matches.length === 0) {
        if (event.key === 'Escape') {
          event.preventDefault();
          setDismissed(true);
          return;
        }
      }
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    },
    [showDropdown, matches, activeIndex, select, send, token]
  );

  return (
    <div className={styles.wrapper}>
      {showDropdown && (
        <ul className={styles.dropdown} role="listbox" aria-label="MCP tools">
          {matches.length === 0 ? (
            <li className={styles.noMatch}>No matching tools</li>
          ) : (
            matches.map((tool, index) => (
              <li
                key={`${tool.server_id}/${tool.name}`}
                role="option"
                aria-selected={index === activeIndex}
                className={[styles.option, index === activeIndex ? styles.optionActive : '']
                  .join(' ')}
                onMouseDown={(event) => {
                  event.preventDefault(); // keep textarea focus
                  select(tool);
                }}
              >
                <span className={styles.optionName}>
                  {tool.server_name}/{tool.name}
                </span>
                {tool.description && (
                  <span className={styles.optionDescription}>{tool.description}</span>
                )}
              </li>
            ))
          )}
        </ul>
      )}
      <form
        className={styles.composer}
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <Textarea
          ref={textareaRef}
          className={styles.textarea}
          rows={1}
          value={text}
          aria-label="Message input"
          placeholder="Write a message… (! lists tools)"
          disabled={disabled}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
        />
        <Button type="submit" disabled={disabled || text.trim().length === 0}>
          Send
        </Button>
      </form>
    </div>
  );
}
```

Append to `ChatInput.module.css`:

```css
/* !tool autocomplete dropdown (issue #113) */
.wrapper { position: relative; }
.dropdown {
  position: absolute;
  bottom: 100%;
  left: 0;
  right: 0;
  margin: 0 0 4px;
  padding: 4px;
  list-style: none;
  background: var(--panel, #1c1c26);
  border: 1px solid var(--border, #33333f);
  border-radius: 8px;
  max-height: 260px;
  overflow-y: auto;
  z-index: 20;
}
.option {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
}
.optionActive { background: var(--panel-hover, #26262f); }
.optionName { font-family: var(--font-mono, monospace); font-size: 0.85rem; }
.optionDescription { font-size: 0.75rem; color: var(--text-muted, #8a8a9a); }
.noMatch { padding: 6px 8px; font-size: 0.8rem; color: var(--text-muted, #8a8a9a); }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run tests/components/ChatInput.test.tsx`
Expected: PASS. Note: `SessionChatView.tsx` passes no `tools` prop yet — its existing tests keep the old `onSend`/`disabled` behavior via the optional defaults.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/ChatInput.tsx frontend/src/components/chat/ChatInput.module.css frontend/tests/components/ChatInput.test.tsx
git commit -m "feat(ui): !server/tool autocomplete in composer (#113)"
```

---

## Task 11: `ToolCallModal` component

**Files:**
- Create: `frontend/src/components/chat/ToolCallModal.tsx` + `ToolCallModal.module.css`
- Test: `frontend/tests/components/ToolCallModal.test.tsx`

- [ ] **Step 1: Write the failing test** — create `frontend/tests/components/ToolCallModal.test.tsx`:

```tsx
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ToolCallModal } from '../../src/components/chat/ToolCallModal';
import * as sessionsApi from '../../src/lib/api/sessions';
import { ApiError } from '../../src/lib/api/client';

vi.mock('../../src/lib/api/sessions');

const TOOL = {
  server_id: 's1', server_name: 'filesystem', state: 'connected' as const,
  name: 'read', description: 'Read a file',
  input_schema: {
    type: 'object',
    properties: {
      path: { type: 'string', description: 'File path' },
      lines: { type: 'integer' },
      raw: { type: 'boolean' },
      mode: { type: 'string', enum: ['plain', 'html'] },
      filter: { type: 'object' },
    },
    required: ['path'],
  },
};

describe('ToolCallModal', () => {
  beforeEach(() => vi.mocked(sessionsApi.callSessionTool).mockReset());

  it('renders typed fields for each schema property', () => {
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    expect(screen.getByText('filesystem/read')).toBeDefined();
    expect(screen.getByLabelText(/path/i)).toBeDefined();
    expect(screen.getByLabelText(/lines/i)).toBeDefined();
    expect(screen.getByLabelText(/mode/i)).toBeDefined();
    expect(screen.getByLabelText(/filter/i)).toBeDefined();
  });

  it('blocks submit and shows errors until required fields are valid', async () => {
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(screen.getByText(/required/i)).toBeDefined();
    expect(sessionsApi.callSessionTool).not.toHaveBeenCalled();
  });

  it('submits built arguments and reports the result', async () => {
    vi.mocked(sessionsApi.callSessionTool).mockResolvedValue({
      call_id: 'c1', seq: 5, tool_call_seq: 4, tool: 'read', server_id: 's1',
      arguments: '{"path":"a.md"}', content: 'body', is_error: false,
    });
    const onResult = vi.fn();
    const onClose = vi.fn();
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={onClose} onResult={onResult} />);
    await userEvent.type(screen.getByLabelText(/path/i), 'a.md');
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(sessionsApi.callSessionTool).toHaveBeenCalledWith('sess-1', {
      server_id: 's1', tool_name: 'read', arguments: { path: 'a.md' },
    });
    expect(onResult).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('surfaces HTTP failures inline and stays open', async () => {
    vi.mocked(sessionsApi.callSessionTool).mockRejectedValue(new ApiError(409, 'server is not connected'));
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    await userEvent.type(screen.getByLabelText(/path/i), 'a.md');
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(await screen.findByText(/server is not connected/i)).toBeDefined();
  });
});
```

- [ ] **Step 2: Run tests to verify it fails**

Run: `npx vitest run tests/components/ToolCallModal.test.tsx`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement** — create `frontend/src/components/chat/ToolCallModal.tsx`:

```tsx
import { useMemo, useState } from 'react';
import { Button, Checkbox, Field, Input, Modal, Select, Textarea } from '../ui';
import type { FleetTool } from '../../lib/api/mcpTools';
import { callSessionTool } from '../../lib/api/sessions';
import type { ToolCallResult } from '../../lib/api/sessions';
import { ApiError } from '../../lib/api/client';
import { buildArguments, fieldsFromSchema } from '../../lib/schemaForm';
import styles from './ToolCallModal.module.css';

export interface ToolCallModalProps {
  open: boolean;
  sessionId: string;
  tool: FleetTool | null;
  onClose: () => void;
  /** Called with the POST response; the transcript card arrives via echo. */
  onResult: (result: ToolCallResult) => void;
}

type FieldValues = Record<string, string | boolean>;

/**
 * Schema-generated tool invocation form (issue #113). One field per
 * top-level input_schema property; complex shapes get a raw-JSON textarea.
 * Submit runs the tool and reports the result; HTTP failures stay inline.
 */
export function ToolCallModal({ open, sessionId, tool, onClose, onResult }: ToolCallModalProps) {
  const fields = useMemo(
    () => (tool ? fieldsFromSchema(tool.input_schema) : []),
    [tool]
  );
  const [values, setValues] = useState<FieldValues>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  if (!tool) return null;

  const update = (name: string, value: string | boolean) =>
    setValues((prev) => ({ ...prev, [name]: value }));

  const run = async () => {
    const built = buildArguments(fields, values);
    setErrors(built.errors);
    if (Object.keys(built.errors).length > 0) return;
    setRunning(true);
    setRunError(null);
    try {
      const result = await callSessionTool(sessionId, {
        server_id: tool.server_id,
        tool_name: tool.name,
        arguments: built.arguments,
      });
      onResult(result);
      setValues({});
      onClose();
    } catch (error) {
      setRunError(
        error instanceof ApiError ? error.message || `Request failed (${error.status})`
        : 'Could not reach the server.'
      );
    } finally {
      setRunning(false);
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={(next) => (next ? undefined : onClose())}
      title={`${tool.server_name}/${tool.name}`}
      description={tool.description ?? 'Run this MCP tool in the current session.'}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={() => void run()} disabled={running}>
            {running ? 'Running…' : 'Run'}
          </Button>
        </>
      }
    >
      <div className={styles.form}>
        {fields.length === 0 && <p className={styles.hint}>This tool takes no arguments.</p>}
        {fields.map((field) => {
          const id = `tool-field-${field.name}`;
          const error = errors[field.name];
          return (
            <Field key={field.name} htmlFor={id} label={field.name}
              description={field.description} error={error}>
              {field.kind === 'boolean' ? (
                <Checkbox id={id} label={field.name}
                  checked={values[field.name] === true}
                  onCheckedChange={(checked) => update(field.name, checked === true)} />
              ) : field.kind === 'enum' ? (
                <Select id={id} value={String(values[field.name] ?? '')}
                  onValueChange={(value) => update(field.name, value)}
                  options={(field.enumValues ?? []).map((v) => ({ value: v, label: v }))} />
              ) : field.kind === 'json' ? (
                <Textarea id={id} rows={3} placeholder="{ }"
                  value={String(values[field.name] ?? '')}
                  onChange={(event) => update(field.name, event.target.value)} />
              ) : (
                <Input id={id}
                  type={field.kind === 'number' || field.kind === 'integer' ? 'number' : 'text'}
                  value={String(values[field.name] ?? '')}
                  onChange={(event) => update(field.name, event.target.value)} />
              )}
            </Field>
          );
        })}
        {runError && <p role="alert" className={styles.runError}>{runError}</p>}
      </div>
    </Modal>
  );
}
```

Create `frontend/src/components/chat/ToolCallModal.module.css`:

```css
.form { display: flex; flex-direction: column; gap: 12px; }
.hint { color: var(--text-muted, #8a8a9a); font-size: 0.85rem; margin: 0; }
.runError { color: var(--err, #e5646c); font-size: 0.85rem; margin: 0; }
```

**API note:** verify `Checkbox`/`Select`/`Textarea`/`Field` prop names against `frontend/src/components/ui/` (`onCheckedChange`, `onValueChange`, `error`) before finishing; adapt the component to the actual signatures.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run tests/components/ToolCallModal.test.tsx`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/ToolCallModal.tsx frontend/src/components/chat/ToolCallModal.module.css frontend/tests/components/ToolCallModal.test.tsx
git commit -m "feat(ui): schema-generated tool invocation modal (#113)"
```

---

## Task 12: `ToolCallCard` server badge

**Files:**
- Modify: `frontend/src/components/chat/ToolCallCard.tsx`
- Test: `frontend/tests/components/ToolCallCard.test.tsx`

- [ ] **Step 1: Write the failing test** — append to `frontend/tests/components/ToolCallCard.test.tsx`:

```tsx
it('renders the server badge when provided', () => {
  render(<ToolCallCard name="read" server="filesystem" status="done" arguments="{}" output="ok" />);
  expect(screen.getByText('filesystem')).toBeDefined();
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run tests/components/ToolCallCard.test.tsx -q`
Expected: FAIL — `server` prop unknown.

- [ ] **Step 3: Implement** — in `ToolCallCard.tsx`, extend the props interface and header:

```tsx
export interface ToolCallCardProps {
  name: string;
  /** Originating server name badge (issue #113, user-initiated calls). */
  server?: string;
  status: ToolCallStatus;
  /** Raw (possibly partial) JSON arguments string. */
  arguments: string;
  output?: string | null;
}
```

and in the header JSX:

```tsx
        <span className={styles.name}>{name}</span>
        {server && <Badge tone="neutral">{server}</Badge>}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run tests/components/ToolCallCard.test.tsx -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/ToolCallCard.tsx frontend/tests/components/ToolCallCard.test.tsx
git commit -m "feat(ui): server badge on ToolCallCard (#113)"
```

---

## Task 13: `MessageList` renders persisted tool rows

**Files:**
- Modify: `frontend/src/components/chat/MessageList.tsx`
- Test: `frontend/tests/components/MessageList.test.tsx`

- [ ] **Step 1: Write the failing tests** — append to `frontend/tests/components/MessageList.test.tsx` (reuse its message factory):

```tsx
const toolCall = (seq: number, callId: string) => ({
  seq, kind: 'tool_call', author: 'You', content: null,
  timestamp: '2026-12-01T10:00:00Z', call_id: callId, server_id: 's1',
  tool: 'read', exposed_tool: 'mcp__s1__read', arguments: '{"path":"a"}',
});
const toolResult = (seq: number, callId: string, isError = false) => ({
  seq, kind: 'tool_result', author: 'You', content: 'body',
  timestamp: '2026-12-01T10:00:01Z', call_id: callId, server_id: 's1',
  tool: 'read', exposed_tool: 'mcp__s1__read', is_error: isError,
});

it('pairs tool_call + tool_result into one card', () => {
  render(<MessageList messages={[toolCall(1, 'c1'), toolResult(2, 'c1')]} />);
  expect(screen.getAllByText('read')).toHaveLength(1);
  expect(screen.getByText('body')).toBeDefined();
  expect(screen.getByText('{"path":"a"}')).toBeDefined();
});

it('renders an error card for a tool_result with is_error', () => {
  render(<MessageList messages={[toolCall(1, 'c1'), toolResult(2, 'c1', true)]} />);
  expect(screen.getByText('error')).toBeDefined();
});

it('renders an error card for an unpaired tool_call', () => {
  render(<MessageList messages={[toolCall(1, 'c1')]} />);
  expect(screen.getByText('error')).toBeDefined();
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run tests/components/MessageList.test.tsx -q`
Expected: FAIL — tool rows render as message rows or crash.

- [ ] **Step 3: Implement** — in `MessageList.tsx`:

1. Import: `import { ToolCallCard } from './ToolCallCard';`

2. Before the return, group rows:

```tsx
  // Pair tool rows by call_id (issue #113): the tool_result row owns the
  // card (arguments borrowed from its call); an unpaired call renders an
  // error card (the turn died before the result). Paired tool_call rows are
  // skipped — the result row renders them.
  const pairedCallSeqs = new Set<number>();
  const callByCallId = new Map<string, TranscriptMessage>();
  for (const message of sorted) {
    if (message.kind === 'tool_call' && message.call_id) {
      callByCallId.set(message.call_id, message);
    }
  }
```

where `sorted = sortBySeq(messages)` is computed once and reused in the map. Inside the map callback, before the existing `isAgent` branch:

```tsx
        if (message.kind === 'tool_result') {
          const call = message.call_id ? callByCallId.get(message.call_id) : undefined;
          if (call) pairedCallSeqs.add(call.seq);
          return (
            <li key={message.seq} className={[styles.row, styles.userRow].join(' ')}>
              <div className={styles.body}>
                <ToolCallCard
                  name={message.tool ?? message.exposed_tool ?? 'tool'}
                  server={message.server_id ?? undefined}
                  status={message.is_error ? 'error' : 'done'}
                  arguments={call?.arguments ?? ''}
                  output={message.content}
                />
              </div>
            </li>
          );
        }
        if (message.kind === 'tool_call') {
          if (pairedCallSeqs.has(message.seq)) return null;
          return (
            <li key={message.seq} className={[styles.row, styles.userRow].join(' ')}>
              <div className={styles.body}>
                <ToolCallCard
                  name={message.tool ?? message.exposed_tool ?? 'tool'}
                  server={message.server_id ?? undefined}
                  status="error"
                  arguments={message.arguments ?? ''}
                />
              </div>
            </li>
          );
        }
```

**Ordering note:** `pairedCallSeqs` must be complete before rendering, so compute it in a first pass (as above) and skip paired call rows during the render map — the call row precedes its result in seq order, so the skip check requires the pre-pass.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run tests/components/MessageList.test.tsx -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/MessageList.tsx frontend/tests/components/MessageList.test.tsx
git commit -m "feat(ui): persist tool cards in transcript rendering (#113)"
```

---

## Task 14: `SessionChatView` wiring + socket frame types

**Files:**
- Modify: `frontend/src/lib/api/useSessionSocket.ts:22-29`
- Modify: `frontend/src/views/SessionChatView.tsx`
- Test: `frontend/tests/views/SessionChatView.test.tsx`, `frontend/src/lib/api/useSessionSocket.test.ts`

- [ ] **Step 1: Write the failing tests** — append to `frontend/tests/views/SessionChatView.test.tsx` (reuse its fetch/ws mock setup):

```tsx
it('fetches fleet tools and opens the modal on selection', async () => {
  // The view's existing test harness mocks fetch; extend the mock so
  // /api/mcp/tools resolves a fleet list. Type "!re" in the composer and
  // press Enter on the highlighted filesystem/read option.
  // Assert the modal title appears.
  const { container } = renderView('s_1'); // existing harness helper
  await screen.findByRole('status'); // transcript ready
  const box = await screen.findByRole('textbox');
  await userEvent.type(box, '!read');
  await screen.findByRole('listbox');
  await userEvent.keyboard('{enter}');
  expect(await screen.findByText('filesystem/read')).toBeDefined();
  expect(container).toBeTruthy();
});

it('appends a merged tool card row after a successful run', async () => {
  // Mock POST /api/sessions/s_1/tool-calls -> 201 result row.
  // Open the modal (as above), type into the path field, click Run.
  // Assert the tool card appears in the transcript region with the output.
});

it('renders a tool_result hub frame as a card', async () => {
  const { ws } = renderView('s_1');
  ws.open();
  act(() =>
    ws.receive({
      type: 'event', session_id: 's_1', seq: 42, kind: 'tool_result',
      author: 'You', tool: 'read', server_id: 's1', call_id: 'c1',
      arguments: '{"path":"a"}', content: 'body', is_error: false,
    })
  );
  expect(await screen.findByText('body')).toBeDefined();
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run tests/views/SessionChatView.test.tsx -q`
Expected: FAIL — no listbox/modal; tool event frames dropped.

- [ ] **Step 3: Implement** —

1. `useSessionSocket.ts` — extend `SocketEvent` (lines 22-29):

```ts
interface SocketEvent {
  type: 'event';
  session_id: string;
  seq: number;
  kind: string;
  author: string | null;
  content: string | null;
  /** Tool card fields (issue #113); merged tool_result frames. */
  tool?: string | null;
  server_id?: string | null;
  call_id?: string | null;
  arguments?: string | null;
  is_error?: boolean | null;
}
```

2. `SessionChatView.tsx` — imports: `fetchFleetTools` from `../lib/api/mcpTools` (type `FleetTool`), `callSessionTool` not needed here (the modal posts), `ToolCallModal`.

3. State + fleet fetch on mount (the autocomplete needs the list before the first `!`, so a mount-time fetch is the simplest correct hook; one request per chat open):

```tsx
  const [fleetTools, setFleetTools] = useState<FleetTool[]>([]);
  const [modalTool, setModalTool] = useState<FleetTool | null>(null);

  useEffect(() => {
    fetchFleetTools().then(setFleetTools).catch(() => setFleetTools([]));
  }, []);
```

4. `handleFrame` — accept tool frames. Extend the `isChat` filter (line 187):

```tsx
      const isChat =
        frame.kind === 'user_message' ||
        frame.kind === 'assistant_message' ||
        frame.kind === 'tool_call' ||
        frame.kind === 'tool_result';
      if (!isChat) return;
```

and in the appended row include the tool fields:

```tsx
          {
            seq: frame.seq,
            kind: frame.kind,
            author: frame.author,
            content: frame.content,
            ...(frame.kind === 'tool_result'
              ? {
                  call_id: frame.call_id,
                  server_id: frame.server_id,
                  tool: frame.tool,
                  arguments: frame.arguments,
                  is_error: frame.is_error,
                }
              : {}),
            timestamp: new Date().toISOString(),
          },
```

5. Modal result handler (POST response appends immediately; hub echo dedupes by seq):

```tsx
  const handleToolResult = useCallback(
    (result: ToolCallResult) => {
      if (messagesRef.current.some((m) => m.seq === result.seq)) return;
      applyMessages((prev) =>
        [
          ...prev,
          {
            seq: result.seq,
            kind: 'tool_result',
            author: 'You',
            content: result.content,
            call_id: result.call_id,
            server_id: result.server_id,
            tool: result.tool,
            arguments: result.arguments,
            is_error: result.is_error,
            timestamp: new Date().toISOString(),
          },
        ].sort((a, b) => a.seq - b.seq)
      );
    },
    [applyMessages]
  );
```

6. Render: pass autocomplete props and mount the modal:

```tsx
            <ChatInput
              onSend={handleSend}
              disabled={status !== 'open'}
              tools={fleetTools}
              onToolSelected={setModalTool}
            />
```

and after `ChatInput`:

```tsx
            <ToolCallModal
              open={modalTool !== null}
              sessionId={sessionId}
              tool={modalTool}
              onClose={() => setModalTool(null)}
              onResult={handleToolResult}
            />
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run tests/views/SessionChatView.test.tsx src/lib/api/useSessionSocket.test.ts -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api/useSessionSocket.ts frontend/src/views/SessionChatView.tsx frontend/tests/views/SessionChatView.test.tsx frontend/src/lib/api/useSessionSocket.test.ts
git commit -m "feat(ui): wire !command tool calls into SessionChatView (#113)"
```

---

## Task 15: Full verification + PR body

- [ ] **Step 1: Frontend suite + lint + typecheck**

Run from `frontend/`: `npx vitest run && npm run lint && npm run build`
Expected: all green

- [ ] **Step 2: Backend suite**

Run from `backend/`: `uv run pytest -q`
Expected: all green

- [ ] **Step 3: Manual smoke** (dev servers already running: `VITE_PROXY_TARGET=http://localhost:8000 npm run dev`, backend on :8000): open a session, type `!`, pick a connected tool, run it, confirm the card renders, refresh the page (card persists), send a follow-up message (model sees tool history).

- [ ] **Step 4: Push and update PR #178**

```bash
git push
gh pr edit 178 --body-file <(printf '## User-initiated MCP tool calls (#113)\n\n!server/tool autocomplete, schema-generated form modal, POST /sessions/:id/tool-calls, canonical tool event payloads, transcript-persistent ToolCallCards, model context rebuild.\n\nSpec: .agents/specs/2026-12-01-user-initiated-mcp-tool-calls-design.md\nPlan: .agents/specs/2026-12-01-user-initiated-mcp-tool-calls.md\n')
```

- [ ] **Step 5: Mark PR ready** once the team's review conventions allow: `gh pr ready 178` (leave draft until reviewed).
