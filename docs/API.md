# Octave API

Base URL: `/api`. Auth: HttpOnly `octave_session` cookie (see
`docs/ARCHITECTURE.md`).

## Sessions

### `POST /api/sessions`

Create a session owned by the caller. Body: `{ "title"?: string <=200 }`.
`201` → `{ id, title, created_at, last_activity, last_message }`.

### `GET /api/sessions`

The caller's sessions, most-recently-active first. Query: `limit` (1–100,
default 20), `offset` (>=0). `200` → `{ items: Session[], total, limit, offset }`.

### `GET /api/sessions/{id}/messages`

The session transcript (`user_message`/`assistant_message` events only),
cursor-paginated by `seq` (issue #151; backward paging issue #43). Items
are always `{ seq, kind, author, content, timestamp }`.

Three mutually-exclusive paging modes (`422` if combined):

- **default / `cursor`** (>=0): forward, oldest-first. Omit `cursor` for the
  oldest page; echo `next_cursor` (the last `seq` returned) to advance.
  `next_cursor: null` terminates.
- **`end=true`**: the *newest* page (chat-open), rendered oldest-first within
  the page. `prev_cursor` = oldest `seq` returned, or `null` when no older
  messages remain.
- **`before_seq`** (>=1): the page just below `seq` N, same shape as `end`.

`limit` 1–200, default 50. `200` →
`{ items, next_cursor, prev_cursor }` (`prev_cursor` only set in backward
mode). Errors: `401` unauthenticated, `404` unknown session, `403` caller is
neither owner nor current participant, `422` invalid params.

### `DELETE /api/sessions/{id}`

Hard delete an owned session (issue #160). Owner-only — a current
participant may read but not destroy. Child rows (`session_participants`,
child sessions) are removed by FK cascade; the session's pi transcript JSONL
under its pi home is removed alongside it.
`204` empty body on success. Errors: `401` unauthenticated, `404` unknown
session (repeat delete included), `403` caller is not the owner.

## MCP Fleet

### `GET /api/mcp/servers`

List every persisted MCP server merged with live fleet state (issue #47).
Any authenticated user (reading is visibility; `sync` below stays
owner-only). Read-only — no commit.

Response `200` (`env`/`headers`/`command`/`url` never serialize — the view
model is the redaction boundary, ADR 0002):

```json
{
  "servers": [
    {
      "id": "abc123",
      "name": "Alpha",
      "transport": "stdio",
      "enabled": true,
      "state": "connected",
      "last_error": null
    }
  ]
}
```

`state` derivation: `enabled=false` → `disabled`; enabled with no fleet
entry → `stopped`; otherwise the manager's live state
(`starting`/`connected`/`restarting`/`crashed`). Fleet-only ids (explicit
`configs=` boots without a row) are not listed — the DB is the source of
truth. Errors: `401` unauthenticated, `503` when no MCP fleet is configured.

### `POST /api/mcp/servers/sync`

Reconcile the live MCP fleet with the persisted `mcp_servers` rows: start
newly enabled servers, stop+unregister removed/disabled ones, re-register
changed ones, rename in place — no restart. Owner-only. Read-only on the
DB: it applies what is already persisted.

Response `200` (ids only; configs carry secrets and never appear):

```json
{
  "started": ["id1"],
  "stopped": [],
  "replaced": [],
  "renamed": [],
  "unchanged": ["id2"],
  "skipped": [],
  "failed": []
}
```

`503` when no MCP fleet is configured. Corrupt rows land in `skipped`;
per-server failures in `failed` (the rest of the sync proceeds).

### `GET /api/mcp/servers/{id}`

Owner-only detail for the edit form (issue #48). `env`/`headers` arrive
key-visible / value-masked — `{ "TOKEN": null }` means "stored, never sent".
`404` unknown id.

### `POST /api/mcp/servers`

Create a server (owner-only). Body: `name`, `enabled`, `transport`
(`stdio`: `command`/`args`/`env`; `http`: `url`/`headers`). `201` + detail
shape; the server is reconciled into the live fleet immediately. `409` name
taken, `422` incoherent transport body.

### `PUT /api/mcp/servers/{id}`

Update with per-key secret merge (owner-only): `env`/`headers` maps use
`null` = keep stored value, absent key = delete. Plaintext fields
(`command`/`args`/`url`) replace stored values; changing `transport`
requires the new transport's fields. `422` blank value for an unknown key,
incoherent result, or transport switch without fields; `409` rename
collision; `404` unknown id. Auto-applies to the fleet.

### `PATCH /api/mcp/servers/{id}`

Toggle `enabled` (owner-only). Disable retires the server from the live
fleet; enable starts it. `200` + detail shape; `404` unknown id.

### `DELETE /api/mcp/servers/{id}`

Remove the row and retire the fleet entry (owner-only). `204`; `404`
unknown id.

### `POST /api/mcp/servers/test`

Ephemeral connect with the (unsaved) form config: initialize + `tools/list`
then close. Never persists, never touches the fleet. With `server_id`,
blank secret values keep the stored ones (merged server-side). `200`
`{ "ok": true, "tool_count": 3, "error": null }` — connection failure is
also `200` with `ok: false` and a redacted `error`. `422` incoherent body;
`404` unknown `server_id`.

### `GET /api/mcp/servers/{id}/tools`

One server's tool inventory for the explorer (issue #49). Any authenticated
user (reading is visibility). Row is the `404` gate. A row the fleet has not
registered (stopped/disabled) reads as `registered: false` with an empty
`tools` list; a registered server returns its cached inventory (the registry
auto-refetches when stale or after a restart). `config` material never
serializes — this is not a detail view.

Response `200`:

```json
{
  "server_id": "abc123",
  "server_name": "Alpha",
  "transport": "stdio",
  "enabled": true,
  "state": "connected",
  "registered": true,
  "fetched_at": "2026-12-01T10:00:00Z",
  "last_error": null,
  "tools": [
    {
      "name": "echo",
      "description": "Echo the input",
      "input_schema": { "type": "object", "properties": { "text": { "type": "string" } } }
    }
  ]
}
```

`state` derivation matches `GET /api/mcp/servers`. Errors: `401`
unauthenticated, `404` unknown id, `503` when no MCP fleet is configured.

### `POST /api/mcp/servers/{id}/tools/refresh`

Force `tools/list` re-discovery for one server (owner-only). A server the
fleet has not registered is a `409` (`server is not running`). A discovery
I/O failure is **not** an error: the registry keeps last-known-good tools and
records `last_error`, so the response is `200` with `last_error` set. Returns
the same shape as `GET …/tools`. Errors: `401` unauthenticated, `403`
non-owner, `404` unknown id, `409` not running, `503` no fleet configured.

Fleet-mutation failure after a committed CRUD write returns `502` — the row
persists and the next sync heals (spec §6).
