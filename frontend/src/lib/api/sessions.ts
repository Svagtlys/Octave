// Session transcript API surface (issue #43). Mirrors the backend contract
// in backend/src/octave/routes/sessions.py: cursor pagination by `seq`.
// Chat opens at the newest page (`end=true`) and walks backward via
// `before_seq`; both render items oldest-first within the page and carry
// `prev_cursor` (null = no older messages remain).
import { deleteRequest, get, patch, post, put } from './client';

export interface LedgerAttachment {
  id: string;
  filename: string;
  mime: string;
  kind: 'image' | 'doc';
}

export interface TranscriptMessage {
  seq: number;
  kind: string;
  author: string | null;
  content: string | null;
  /** ISO-8601 datetime (events.created_at serialized). */
  timestamp: string;
  /** Dialect reasoning content (issue #45); present on agent rows when the
   * model emitted thinking. Rendered collapsed. */
  thinking?: string | null;
  /** Wall-clock thinking duration in whole seconds (measured at settle);
   * powers the "thought for N s" line. Absent on older rows. */
  thinking_secs?: number | null;
  /** Tool card fields (issue #113); set on tool_call/tool_result rows only. */
  call_id?: string | null;
  server_id?: string | null;
  tool?: string | null;
  exposed_tool?: string | null;
  arguments?: string | null;
  is_error?: boolean | null;
  /** Client-side optimistic image previews (data URLs). Live-only: the
   *  pi session file keeps the real bytes; reload rows carry
   *  ``attachments`` instead (ledger mirrors). */
  images?: string[];
  /** Ledger mirrors recorded at send (image/PDF history): stable file ids
   *  — thumbnails + lightbox straight from the file route. */
  attachments?: LedgerAttachment[] | null;
}

export interface TranscriptPage {
  items: TranscriptMessage[];
  next_cursor: number | null;
  prev_cursor: number | null;
}

/** The newest page of a session's transcript (chat-open). */
export async function fetchLatestMessages(sessionId: string): Promise<TranscriptPage> {
  return get<TranscriptPage>(`/api/sessions/${encodeURIComponent(sessionId)}/messages?end=true`);
}

/**
 * The page immediately older than `beforeSeq` (the previous page's
 * `prev_cursor`), oldest-first within the page. 401/403/404 raise
 * ApiError via the client.
 */
export async function fetchOlderMessages(
  sessionId: string,
  beforeSeq: number
): Promise<TranscriptPage> {
  const params = new URLSearchParams({ before_seq: String(beforeSeq) });
  return get<TranscriptPage>(`/api/sessions/${encodeURIComponent(sessionId)}/messages?${params}`);
}

// --- session list / create / delete (issue #46) ---
// Mirrors backend routes/sessions.py: GET envelope {items,total,limit,offset},
// most-recently-active first; POST 201 with {title|null}; preview pre-truncated
// to 140 chars at the route boundary.

export interface SessionSummary {
  id: string;
  title: string | null;
  /** ISO-8601 datetime. */
  created_at: string;
  last_activity: string;
  /** Backend-truncated preview (<= 140 chars); null when no message events. */
  last_message: string | null;
  /** The chat's chosen agent (issue #187); null = default fallback. */
  agent_id?: string | null;
  /** Runner name this chat runs on; null/absent = this server. */
  runtime_host?: string | null;
  /** Notebook UI shelf id (plan 2026-12-29); null = unshelved. */
  notebook_id?: string | null;
  /** Ribbon-tab flag (Notebook UI). */
  pinned?: boolean;
}

export interface SessionListPage {
  items: SessionSummary[];
  total: number;
  limit: number;
  offset: number;
}

/** The caller's sessions, most-recently-active first. */
export async function fetchSessions(limit = 50, offset = 0): Promise<SessionListPage> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  return get<SessionListPage>(`/api/sessions?${params}`);
}

/** Create a session; 201 -> the new row (last_activity = created_at).
 * ``notebookId`` picks the shelf; omitted = the owner's default notebook. */
export async function createSession(
  title?: string,
  notebookId?: string | null,
): Promise<SessionSummary> {
  const body: Record<string, unknown> = { title: title ?? null };
  if (notebookId !== undefined && notebookId !== null) body.notebook_id = notebookId;
  return post<SessionSummary>('/api/sessions', body);
}

/**
 * Page housekeeping (Notebook UI): rename and/or re-shelve. Send ONLY the
 * fields to change — the backend distinguishes absent from explicit null
 * (title:null clears the manual title; notebook_id:null unshelves).
 */
export async function updateSession(
  sessionId: string,
  fields: { title?: string | null; notebook_id?: string | null },
): Promise<{ id: string; title: string | null; notebook_id: string | null }> {
  return patch<{ id: string; title: string | null; notebook_id: string | null }>(
    `/api/sessions/${sessionId}`,
    fields,
  );
}

/**
 * Delete a session permanently (issue #160). Owner-only: 404 unknown id,
 * 403 exists-but-not-owner, 204 success (empty body). Child rows go via
 * FK cascade server-side.
 */
export async function deleteSession(sessionId: string): Promise<void> {
  await deleteRequest<void>(`/api/sessions/${encodeURIComponent(sessionId)}`);
}

/** G undo: revive one's own tombstoned page (404 if purged/not yours). */
export async function restoreSession(sessionId: string): Promise<void> {
  await post(`/api/sessions/${encodeURIComponent(sessionId)}/restore`, {});
}

/** Pin an UNUSED chat to a runner (null = this server). 409 once the
 * session has spoken or is running — the picker only shows while unused. */
export async function setSessionRuntimeHost(
  sessionId: string,
  runtimeHost: string | null,
): Promise<void> {
  await patch<unknown>(
    `/api/sessions/${encodeURIComponent(sessionId)}/runtime-host`,
    { runtime_host: runtimeHost },
  );
}

/** Ribbon-tab toggle (Notebook UI). */
export async function setSessionPinned(
  sessionId: string,
  pinned: boolean,
): Promise<void> {
  await patch<unknown>(`/api/sessions/${encodeURIComponent(sessionId)}/pin`, {
    pinned,
  });
}

export async function setSessionAgent(
  sessionId: string,
  agentId: string | null,
): Promise<void> {
  await put<unknown>(`/api/sessions/${encodeURIComponent(sessionId)}/agent`, {
    agent_id: agentId,
  });
}
