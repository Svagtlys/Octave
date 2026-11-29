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
`events`, `agent_instances`, child sessions) are removed by FK cascade.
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
