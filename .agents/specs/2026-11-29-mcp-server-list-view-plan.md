# MCP Server List View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the `/mcp` list view — a `GET /api/mcp/servers` endpoint merging persisted config rows with live fleet status, and a React view with status pills, manual Refresh, and an owner-only "Apply changes" (sync) button.

**Architecture:** Route-level composition in `octave/routes/mcp_servers.py` (spec decision 5): the route reads `McpConfigStore.list_rows()` + `manager.status()` and merges via a pure module function; the explicit Pydantic view model is the secret-redaction boundary. The frontend gets a `mcpServers.ts` API module mirroring the contract and a `McpServersView` replacing the `/mcp` placeholder, state inline (spec decision 6).

**Tech Stack:** FastAPI + SQLAlchemy async + Pydantic (backend, `uv run pytest` from `backend/`); React 19 + TanStack Router + CSS Modules + Vitest/Testing Library (frontend, `npm test` from `frontend/`).

**Spec:** `.agents/specs/2026-11-29-mcp-server-list-view-design.md` (approved 2026-11-29). Branch `feature/mcp-server-list-view`, draft PR #171.

**Key context for an engineer with zero context:**

- Backend route file `backend/src/octave/routes/mcp_servers.py` already hosts `POST /servers/sync` (issue #172); its router has `prefix="/mcp"` and is mounted under `/api` in `app.py` — the new GET lands at `/api/mcp/servers`.
- `McpConfigStore.list_rows()` (`backend/src/octave/mcp/config_store.py:184`) returns raw ORM rows, oldest first, tolerant (never raises on corrupt shape — we never call `to_server_config`).
- `McpServerManager.status()` (`backend/src/octave/mcp/manager.py:176`) returns `list[ServerStatus]`; `ServerStatus` is a frozen dataclass (`manager.py:37`) with fields `id, name, state, transport, restart_count, consecutive_failures, last_error, last_state_change`; `ServerState = Literal["stopped", "starting", "connected", "restarting", "crashed"]`.
- `get_mcp_manager` dep (`backend/src/octave/mcp/deps.py:18`) raises 503 when `app.state.mcp_manager` is absent. `get_current_user` / `require_owner` live in `octave.auth.deps`.
- The frontend `Badge` primitive takes `tone: 'neutral' | 'accent' | 'ok' | 'warn' | 'err'`; `Button` takes `variant`/`size`; both are exported from `src/components/ui/index.ts`. CSS tokens (`--color-ok`, `--color-err`, `--color-border`, `--radius-md`, `--font-sm`…) are defined in `src/index.css`.
- The TopBar renders the `h1` from the route's `staticData.title` — the view must NOT render its own `h1` (the `frontend/tests/e2e/shell.spec.ts` e2e asserts exactly one heading "MCP Servers" from the TopBar).
- Never serialize `env`/`headers`/`command`/`url` (ADR 0002). The explicit `McpServerView` model enforces this by construction.

---

### Task 1: Commit the design doc

The architect session wrote the spec but could not run git. Commit it first so the PR carries the design.

- [ ] **Step 1: Commit the spec**

```bash
git add .agents/specs/2026-11-29-mcp-server-list-view-design.md
git commit -m "docs: add MCP server list view design (issue #47)"
```

---

### Task 2: Backend — pure merge function `_merge_server_views`

**Files:**
- Modify: `backend/src/octave/routes/mcp_servers.py` (append models + merge fn below the existing `SyncResponse`)
- Test: `backend/tests/routes/test_mcp_servers_routes.py` (append a new section)

- [ ] **Step 1: Write the failing unit tests**

Append to `backend/tests/routes/test_mcp_servers_routes.py`. The file already imports `StdioConfig`, `McpConfigStore`, and defines the harness — add the needed imports at the top of the file (merge with existing import block):

```python
from datetime import UTC, datetime

from octave.db.models import McpServer
from octave.mcp.manager import ServerStatus
from octave.routes.mcp_servers import McpServerView, _merge_server_views
```

Then append:

```python
# --- GET /api/mcp/servers: merge derivation (issue #47) ---


def _row(id_: str, *, enabled: bool = True, transport: str = "stdio") -> McpServer:
    """Detached ORM row — merge only reads attributes, no session needed."""
    return McpServer(
        id=id_,
        name=id_.title(),
        enabled=enabled,
        transport=transport,
        command="cmd" if transport == "stdio" else None,
        url="http://x" if transport == "http" else None,
    )


def _status(
    id_: str, state: str = "connected", last_error: str | None = None
) -> ServerStatus:
    return ServerStatus(
        id=id_,
        name=id_.title(),
        state=state,  # type: ignore[arg-type]
        transport="stdio",
        restart_count=0,
        consecutive_failures=0,
        last_error=last_error,
        last_state_change=datetime.now(UTC),
    )


def test_merge_disabled_row_wins_over_fleet_state() -> None:
    views = _merge_server_views(
        [_row("a", enabled=False)], [_status("a", "connected")]
    )
    assert views == [
        McpServerView(
            id="a", name="A", transport="stdio", enabled=False,
            state="disabled", last_error=None,
        )
    ]


def test_merge_enabled_without_fleet_entry_is_stopped() -> None:
    views = _merge_server_views([_row("a")], [])
    assert views[0].state == "stopped"
    assert views[0].last_error is None


def test_merge_enabled_with_fleet_entry_passes_state_and_error() -> None:
    views = _merge_server_views(
        [_row("a")], [_status("a", "crashed", last_error="boom")]
    )
    assert views[0].state == "crashed"
    assert views[0].last_error == "boom"


def test_merge_disabled_row_keeps_fleet_last_error_when_present() -> None:
    views = _merge_server_views(
        [_row("a", enabled=False)], [_status("a", "crashed", last_error="boom")]
    )
    assert views[0].state == "disabled"
    assert views[0].last_error == "boom"


def test_merge_preserves_row_order_and_skips_fleet_only_ids() -> None:
    """Rows drive the list; fleet-only ids (no DB row) are not listed."""
    views = _merge_server_views(
        [_row("b"), _row("a", transport="http")],
        [_status("ghost"), _status("b", "restarting")],
    )
    assert [v.id for v in views] == ["b", "a"]
    assert views[0].state == "restarting"
    assert views[1].transport == "http"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run from `backend/`: `uv run pytest tests/routes/test_mcp_servers_routes.py -v`
Expected: collection error — `ImportError: cannot import name 'McpServerView'`.

- [ ] **Step 3: Implement models + merge function**

In `backend/src/octave/routes/mcp_servers.py`, extend the import block (add `get_current_user` to the auth import, and the manager/deps imports):

```python
from octave.auth.deps import get_current_user, require_owner
from octave.db.deps import get_db_session
from octave.db.models import User
from octave.mcp.config_store import McpConfigStore
from octave.mcp.deps import get_mcp_manager, get_mcp_sync
from octave.mcp.manager import McpServerManager, ServerStatus
```

Update `__all__` to `["router"]` (unchanged — the new names are module-internal except the models used by tests via direct import).

Append below `SyncResponse`:

```python
class McpServerView(BaseModel):
    """One row of the list view. Explicit model = secret-redaction boundary:
    env/headers/command/url are structurally incapable of leaking (ADR 0002).
    ``last_error`` is already redacted (Octave exception messages)."""

    id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool
    state: Literal[
        "disabled", "stopped", "starting", "connected", "restarting", "crashed"
    ]
    last_error: str | None


class McpServerListResponse(BaseModel):
    servers: list[McpServerView]


def _merge_server_views(
    rows: Sequence[McpServer], statuses: Sequence[ServerStatus]
) -> list[McpServerView]:
    """Config rows drive the list; the fleet supplies live state.

    Derivation (spec §1, first match wins): disabled → "disabled"; enabled
    with no fleet entry → "stopped" (not yet synced); otherwise the
    manager's state passes through. Fleet-only ids (explicit ``configs=``
    boots without a row) are not listed — the DB is the source of truth.
    """
    by_id = {s.id: s for s in statuses}
    views: list[McpServerView] = []
    for row in rows:
        status = by_id.get(row.id)
        if not row.enabled:
            state = "disabled"
        elif status is None:
            state = "stopped"
        else:
            state = status.state
        views.append(
            McpServerView(
                id=row.id,
                name=row.name,
                transport=row.transport,  # type: ignore[arg-type]
                enabled=row.enabled,
                state=state,
                last_error=status.last_error if status else None,
            )
        )
    return views
```

Add to the existing imports: `from collections.abc import Sequence`, `from typing import Annotated, Literal`, and `from octave.db.models import McpServer, User`.

- [ ] **Step 4: Run the unit tests to verify they pass**

Run from `backend/`: `uv run pytest tests/routes/test_mcp_servers_routes.py -v -k merge`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add backend/src/octave/routes/mcp_servers.py backend/tests/routes/test_mcp_servers_routes.py
git commit -m "feat(mcp): add row+status merge for the server list view"
```

---

### Task 3: Backend — `GET /api/mcp/servers` route

**Files:**
- Modify: `backend/src/octave/routes/mcp_servers.py`
- Test: `backend/tests/routes/test_mcp_servers_routes.py`

- [ ] **Step 1: Write the failing HTTP tests**

Append to the test file (the harness fixtures `app_and_factory`, `_client`, `_bootstrap_owner`, `_make_member`, `_login` already exist):

```python
class StubManager:
    def __init__(self, statuses: list[ServerStatus]) -> None:
        self._statuses = statuses

    def status(self) -> list[ServerStatus]:
        return list(self._statuses)


async def test_list_servers_requires_auth(app_and_factory) -> None:
    app, _ = app_and_factory
    app.state.mcp_manager = StubManager([])
    async with await _client(app) as client:
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 401


async def test_list_servers_member_readable(app_and_factory) -> None:
    """Visibility for members (inference-settings GET precedent); only
    sync (mutation) stays owner-gated."""
    app, factory = app_and_factory
    app.state.mcp_manager = StubManager([])
    await _make_member(factory)
    async with await _client(app) as client:
        await _login(client, "bob")
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 200


async def test_list_servers_without_manager_503(app_and_factory) -> None:
    app, _ = app_and_factory
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 503


async def test_list_servers_derivation_over_http(app_and_factory) -> None:
    app, factory = app_and_factory
    app.state.mcp_manager = StubManager(
        [
            _status("alpha", "connected"),
            _status("delta", "crashed", last_error="connection refused"),
        ]
    )
    async with factory() as session:
        store = McpConfigStore(session)
        await store.create(name="alpha", config=StdioConfig(command="a"))
        await store.create(name="beta", config=StdioConfig(command="b"))
        await store.create(
            name="gamma", config=StdioConfig(command="g"), enabled=False
        )
        await store.create(
            name="delta", config=StdioConfig(command="d"), enabled=False
        )
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    assert response.status_code == 200
    by_name = {s["name"]: s for s in response.json()["servers"]}
    assert by_name["alpha"]["state"] == "connected"
    assert by_name["beta"]["state"] == "stopped"
    assert by_name["gamma"]["state"] == "disabled"
    assert by_name["delta"]["state"] == "disabled"
    assert by_name["delta"]["last_error"] == "connection refused"


async def test_list_servers_never_serializes_secrets(app_and_factory) -> None:
    app, factory = app_and_factory
    app.state.mcp_manager = StubManager([])
    async with factory() as session:
        await McpConfigStore(session).create(
            name="httpd",
            config=HttpConfig(
                url="http://internal:9000", headers={"Authorization": "Bearer topsecret"}
            ),
        )
        await McpConfigStore(session).create(
            name="stdiod", config=StdioConfig(command="srv", env={"TOKEN": "shhh"})
        )
        await session.commit()
    async with await _client(app) as client:
        await _bootstrap_owner(client)
        response = await client.get("/api/mcp/servers")
    body = response.text
    assert "topsecret" not in body and "shhh" not in body
    for server in response.json()["servers"]:
        assert set(server) == {"id", "name", "transport", "enabled", "state", "last_error"}
```

Add `HttpConfig` to the existing `from octave.mcp.config import StdioConfig` line → `from octave.mcp.config import HttpConfig, StdioConfig`.

- [ ] **Step 2: Run the tests to verify they fail**

Run from `backend/`: `uv run pytest tests/routes/test_mcp_servers_routes.py -v -k "list_servers"`
Expected: FAIL — 404 (route not mounted) / 503 for the derivation tests.

- [ ] **Step 3: Implement the route**

Append to `backend/src/octave/routes/mcp_servers.py`:

```python
@router.get("/servers")
async def list_servers(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    manager: Annotated[McpServerManager, Depends(get_mcp_manager)],
) -> McpServerListResponse:
    """Persisted rows merged with live fleet state (issue #47). Any
    authenticated user: reading is visibility, mutation (sync) is
    owner-only. Read-only — no commit."""
    rows = await McpConfigStore(session).list_rows()
    return McpServerListResponse(servers=_merge_server_views(rows, manager.status()))
```

- [ ] **Step 4: Run the full route test file**

Run from `backend/`: `uv run pytest tests/routes/test_mcp_servers_routes.py -v`
Expected: all passed (existing #172 sync tests + new list tests).

- [ ] **Step 5: Lint and type-check**

Run from `backend/`: `uv run ruff check src/ tests/ && uv run mypy src/`
Expected: `All checks passed!` / no issues.

- [ ] **Step 6: Commit**

```bash
git add backend/src/octave/routes/mcp_servers.py backend/tests/routes/test_mcp_servers_routes.py
git commit -m "feat(mcp): GET /api/mcp/servers — merged config + fleet status"
```

---

### Task 4: Frontend — `src/lib/api/mcpServers.ts` client module

**Files:**
- Create: `frontend/src/lib/api/mcpServers.ts`
- Test: `frontend/src/lib/api/mcpServers.test.ts`

- [ ] **Step 1: Write the failing contract tests**

Create `frontend/src/lib/api/mcpServers.test.ts` (mirrors `tests/inferenceSettings.test.ts`: mock the client, pin paths/shape):

```ts
// MCP servers client (issue #47): URL/shape contract against the backend
// routes. Responses carry no secret material by construction (the backend
// view model omits env/headers/command/url).
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock('./client', () => clientMocks);

import { fetchMcpServers, syncMcpServers } from './mcpServers';

beforeEach(() => vi.clearAllMocks());

describe('fetchMcpServers', () => {
  it('GETs the servers path and unwraps the envelope', async () => {
    clientMocks.get.mockResolvedValue({
      servers: [
        {
          id: 's1',
          name: 'Alpha',
          transport: 'stdio',
          enabled: true,
          state: 'connected',
          last_error: null,
        },
      ],
    });
    const servers = await fetchMcpServers();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/servers');
    expect(servers).toHaveLength(1);
    expect(servers[0].state).toBe('connected');
  });
});

describe('syncMcpServers', () => {
  it('POSTs the sync path and returns the report', async () => {
    const report = {
      started: ['a'],
      stopped: [],
      replaced: [],
      renamed: [],
      unchanged: ['b'],
      skipped: [],
      failed: [],
    };
    clientMocks.post.mockResolvedValue(report);
    const res = await syncMcpServers();
    expect(clientMocks.post).toHaveBeenCalledWith('/api/mcp/servers/sync');
    expect(res.started).toEqual(['a']);
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run from `frontend/`: `npx vitest run src/lib/api/mcpServers.test.ts`
Expected: FAIL — cannot resolve `./mcpServers`.

- [ ] **Step 3: Implement the module**

Create `frontend/src/lib/api/mcpServers.ts`:

```ts
// MCP server list API surface (issue #47). Mirrors the backend contract in
// backend/src/octave/routes/mcp_servers.py. Responses never carry config
// material (env/headers/command/url) — the backend view model is the
// redaction boundary. Sync is owner-only server-side; the view gates the
// button by role as a courtesy.
import { get, post } from './client';

export type McpServerState =
  | 'disabled'
  | 'stopped'
  | 'starting'
  | 'connected'
  | 'restarting'
  | 'crashed';

export interface McpServerView {
  id: string;
  name: string;
  transport: 'stdio' | 'http';
  enabled: boolean;
  state: McpServerState;
  last_error: string | null;
}

export interface McpSyncReport {
  started: string[];
  stopped: string[];
  replaced: string[];
  renamed: string[];
  unchanged: string[];
  skipped: string[];
  failed: string[];
}

export async function fetchMcpServers(): Promise<McpServerView[]> {
  const res = await get<{ servers: McpServerView[] }>('/api/mcp/servers');
  return res.servers;
}

export async function syncMcpServers(): Promise<McpSyncReport> {
  return post<McpSyncReport>('/api/mcp/servers/sync');
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run from `frontend/`: `npx vitest run src/lib/api/mcpServers.test.ts`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api/mcpServers.ts frontend/src/lib/api/mcpServers.test.ts
git commit -m "feat(ui): mcpServers API client module"
```

---

### Task 5: Frontend — `McpServersView` component

**Files:**
- Create: `frontend/src/views/McpServersView.tsx`
- Create: `frontend/src/views/McpServersView.module.css`
- Test: `frontend/tests/views/McpServersView.test.tsx`

- [ ] **Step 1: Write the failing component tests**

Create `frontend/tests/views/McpServersView.test.tsx` (mirrors `tests/SettingsView.test.tsx`: hoisted api + auth mocks, direct render — the view uses no router hooks):

```tsx
// McpServersView (issue #47): list + status pills, empty/error states,
// owner-gated Apply changes (sync) with a summary strip and refetch.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServersView from '../../src/views/McpServersView';

const api = vi.hoisted(() => ({
  fetchMcpServers: vi.fn(),
  syncMcpServers: vi.fn(),
}));
vi.mock('../../src/lib/api/mcpServers', () => api);

const authMocks = vi.hoisted(() => ({ role: 'owner' as 'owner' | 'member' }));
vi.mock('../../src/lib/auth/useAuth', () => ({
  useAuth: () => ({
    user: { id: 'u1', username: 'u', display_name: 'U', role: authMocks.role },
    status: 'authed',
    login: vi.fn(),
    logout: vi.fn(),
    bootstrap: vi.fn(),
  }),
}));

const server = (overrides = {}) => ({
  id: 's1',
  name: 'Alpha',
  transport: 'stdio' as const,
  enabled: true,
  state: 'connected' as const,
  last_error: null,
  ...overrides,
});

const emptyReport = {
  started: [],
  stopped: [],
  replaced: [],
  renamed: [],
  unchanged: [],
  skipped: [],
  failed: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchMcpServers.mockResolvedValue([]);
  api.syncMcpServers.mockResolvedValue(emptyReport);
});

describe('McpServersView', () => {
  it('renders rows with transport and status pills', async () => {
    api.fetchMcpServers.mockResolvedValue([
      server(),
      server({ id: 's2', name: 'Beta', transport: 'http', state: 'stopped' }),
    ]);
    render(<McpServersView />);
    expect(await screen.findByText('Alpha')).toBeTruthy();
    expect(screen.getByText('Beta')).toBeTruthy();
    expect(screen.getByText('Connected')).toBeTruthy();
    expect(screen.getByText('Stopped')).toBeTruthy();
    expect(screen.getByText('stdio')).toBeTruthy();
    expect(screen.getByText('http')).toBeTruthy();
  });

  it('shows last_error only on crashed rows', async () => {
    api.fetchMcpServers.mockResolvedValue([
      server({ state: 'crashed', last_error: 'connection refused' }),
      server({ id: 's2', name: 'Beta', state: 'restarting', last_error: 'old failure' }),
    ]);
    render(<McpServersView />);
    expect(await screen.findByText('connection refused')).toBeTruthy();
    expect(screen.queryByText('old failure')).toBeNull();
    expect(screen.getByText('Restarting')).toBeTruthy();
  });

  it('renders the empty state', async () => {
    render(<McpServersView />);
    expect(await screen.findByText(/No MCP servers configured/)).toBeTruthy();
  });

  it('shows an error banner with Retry that re-fetches', async () => {
    api.fetchMcpServers.mockRejectedValueOnce(new Error('offline'));
    render(<McpServersView />);
    expect(await screen.findByText(/load servers/)).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/No MCP servers configured/)).toBeTruthy();
  });

  it('member does not see Apply changes', async () => {
    authMocks.role = 'member';
    render(<McpServersView />);
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: /Apply changes/ })).toBeNull();
  });

  it('owner syncs: summary strip with non-empty buckets, then refetch', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, started: ['a'], failed: ['b'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/Started 1 · Failed 1/)).toBeTruthy();
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('all-unchanged sync reports up to date', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, unchanged: ['a'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/Fleet already up to date/)).toBeTruthy();
  });

  it('sync failure shows an inline error and keeps the list', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    api.syncMcpServers.mockRejectedValueOnce(new Error('boom'));
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/apply changes/)).toBeTruthy();
    expect(screen.getByText('Alpha')).toBeTruthy();
  });

  it('dismissing the summary strip hides it', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, started: ['a'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    await screen.findByText(/Started 1/);
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(/Started 1/)).toBeNull();
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run from `frontend/`: `npx vitest run tests/views/McpServersView.test.tsx`
Expected: FAIL — cannot resolve `../../src/views/McpServersView`.

- [ ] **Step 3: Implement the component**

Create `frontend/src/views/McpServersView.tsx`:

```tsx
// MCP server list view (issue #47): every persisted server with live fleet
// state. Fetch on mount + manual Refresh + owner-only "Apply changes"
// (POST /mcp/servers/sync per ADR 0002's explicit-reconciliation posture).
// No h1 here — the TopBar renders the route title (shell.spec.ts pins it).
import { useCallback, useEffect, useRef, useState } from 'react';
import { Badge, Button, Card } from '../components/ui';
import type { BadgeTone } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchMcpServers,
  syncMcpServers,
  type McpServerState,
  type McpServerView,
  type McpSyncReport,
} from '../lib/api/mcpServers';
import styles from './McpServersView.module.css';

const STATUS_META: Record<McpServerState, { label: string; tone: BadgeTone }> = {
  connected: { label: 'Connected', tone: 'ok' },
  starting: { label: 'Starting', tone: 'warn' },
  restarting: { label: 'Restarting', tone: 'warn' },
  crashed: { label: 'Crashed', tone: 'err' },
  stopped: { label: 'Stopped', tone: 'neutral' },
  disabled: { label: 'Disabled', tone: 'neutral' },
};

function describeError(error: unknown, action: string): string {
  if (error instanceof Error && 'status' in error) {
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

function summarizeReport(report: McpSyncReport): string {
  const parts: string[] = [];
  const buckets: [string, string[]][] = [
    ['Started', report.started],
    ['Stopped', report.stopped],
    ['Replaced', report.replaced],
    ['Renamed', report.renamed],
    ['Skipped', report.skipped],
    ['Failed', report.failed],
  ];
  for (const [label, ids] of buckets) {
    if (ids.length > 0) parts.push(`${label} ${ids.length}`);
  }
  return parts.length > 0 ? `Fleet updated — ${parts.join(' · ')}` : 'Fleet already up to date.';
}

export default function McpServersView() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';
  const [servers, setServers] = useState<McpServerView[]>([]);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [syncReport, setSyncReport] = useState<McpSyncReport | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const refresh = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setError(null);
    fetchMcpServers()
      .then((list) => {
        if (requestRef.current !== requestId) return;
        setServers(list);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setError(describeError(err, 'load servers'));
        setState('error');
      });
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const applyChanges = useCallback(async () => {
    setSyncing(true);
    setSyncError(null);
    try {
      setSyncReport(await syncMcpServers());
      refresh();
    } catch (err: unknown) {
      setSyncError(describeError(err, 'apply changes'));
    } finally {
      setSyncing(false);
    }
  }, [refresh]);

  return (
    <Card>
      <div className={styles.actions}>
        <Button
          variant="secondary"
          size="sm"
          onClick={refresh}
          disabled={state === 'loading'}
        >
          Refresh
        </Button>
        {isOwner && (
          <Button
            variant="primary"
            size="sm"
            onClick={() => void applyChanges()}
            disabled={syncing}
          >
            {syncing ? 'Applying…' : 'Apply changes'}
          </Button>
        )}
      </div>
      {syncReport !== null && (
        <div className={styles.syncStrip} role="status">
          <span>{summarizeReport(syncReport)}</span>
          <button
            type="button"
            className={styles.dismiss}
            aria-label="Dismiss"
            onClick={() => setSyncReport(null)}
          >
            ×
          </button>
        </div>
      )}
      {syncError !== null && <p className={styles.errorText}>{syncError}</p>}

      {state === 'loading' && <p className={styles.status}>Loading servers…</p>}
      {state === 'error' && (
        <div>
          <p className={styles.errorText}>{error}</p>
          <Button variant="secondary" size="sm" onClick={refresh}>
            Retry
          </Button>
        </div>
      )}
      {state === 'ready' && servers.length === 0 && (
        <p className={styles.status}>
          No MCP servers configured. Server management lands in a future update.
        </p>
      )}
      {state === 'ready' && servers.length > 0 && (
        <ul className={styles.list}>
          {servers.map((server) => (
            <li key={server.id} className={styles.row}>
              <div className={styles.rowMain}>
                <span className={styles.name}>{server.name}</span>
                {server.state === 'crashed' && server.last_error !== null && (
                  <span className={styles.errorText}>{server.last_error}</span>
                )}
              </div>
              <span className={styles.badges}>
                <Badge tone="neutral">{server.transport}</Badge>
                <Badge tone={STATUS_META[server.state].tone}>
                  {STATUS_META[server.state].label}
                </Badge>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
```

Create `frontend/src/views/McpServersView.module.css`:

```css
.actions {
  display: flex;
  gap: 12px;
  margin-bottom: 16px;
}

.syncStrip {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--color-accent-soft);
  border: 1px solid var(--color-accent);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  font-size: var(--font-sm);
  margin-bottom: 12px;
}

.dismiss {
  margin-left: auto;
  background: none;
  border: none;
  color: var(--color-text-dim);
  cursor: pointer;
  font-size: 1rem;
  padding: 0 4px;
}

.status {
  font-size: var(--font-md);
  color: var(--color-text-dim);
}

.errorText {
  color: var(--color-err);
  font-size: var(--font-sm);
}

.list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  background: var(--color-bg-deep);
}

.rowMain {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.name {
  font-size: var(--font-md);
  font-weight: 600;
}

.badges {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run from `frontend/`: `npx vitest run tests/views/McpServersView.test.tsx`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/McpServersView.tsx frontend/src/views/McpServersView.module.css frontend/tests/views/McpServersView.test.tsx
git commit -m "feat(ui): MCP server list view with status pills and sync"
```

---

### Task 6: Wire the route, verify everything, update TODO

**Files:**
- Modify: `frontend/src/router.tsx` (replace the `/mcp` `PlaceholderView`)

- [ ] **Step 1: Replace the placeholder route**

In `frontend/src/router.tsx`, add the import next to the other view imports:

```tsx
import McpServersView from './views/McpServersView';
```

and replace the `mcpRoute` definition (the `PlaceholderView` block at ~line 127) with:

```tsx
/** MCP fleet list view (issue #47): persisted servers + live status. */
const mcpRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/mcp',
  staticData: { title: 'MCP Servers' },
  component: McpServersView,
});
```

- [ ] **Step 2: Full frontend verification**

Run from `frontend/`:

```bash
npm test
npm run lint
npm run build
```

Expected: all vitest suites pass (including `tests/App.test.tsx` and the shell unit tests); eslint clean; `tsc -b && vite build` succeeds. Note: `tests/e2e/shell.spec.ts` needs a live stack and is not part of `npm test` — its heading assertion stays green because `staticData.title` is unchanged.

- [ ] **Step 3: Full backend verification**

Run from `backend/`:

```bash
uv run pytest tests/ -v
uv run ruff check src/ tests/
uv run mypy src/
```

Expected: all tests pass; lint and types clean.

- [ ] **Step 4: Check off the TODO item**

In `docs/TODO.md`, change:

```markdown
- [ ] 1. Build MCP server list view (connected servers, status indicators)
```

to:

```markdown
- [x] 1. Build MCP server list view (connected servers, status indicators) — PR #171
```

- [ ] **Step 5: Commit and push**

```bash
git add frontend/src/router.tsx docs/TODO.md
git commit -m "feat(ui): mount McpServersView at /mcp (issue #47)"
git push
```

---

## Self-Review (completed at plan time)

1. **Spec coverage:** §1 backend endpoint → Tasks 2–3; §2 frontend view + API module + router → Tasks 4–6; §3 error handling → Task 5 tests (error banner/retry, sync inline error, member gating); §4 testing → every task is TDD; e2e placeholder check → Task 6 Step 2 note. No gaps.
2. **Placeholder scan:** no TBD/TODO/"similar to Task N"; every code step is complete code.
3. **Type consistency:** `McpServerView`/`McpServerListResponse` (backend) ↔ `McpServerView`/`McpSyncReport` (TS, snake_case fields match the JSON); `_merge_server_views(rows, statuses)` signature identical in Tasks 2–3; `fetchMcpServers`/`syncMcpServers` names identical in Tasks 4–5; `STATUS_META` keys cover all six `McpServerState` members.
