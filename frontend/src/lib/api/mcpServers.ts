// MCP server list API surface (issue #47). Mirrors the backend contract in
// backend/src/octave/routes/mcp_servers.py. Responses never carry config
// material (env/headers/command/url) — the backend view model is the
// redaction boundary. Sync is owner-only server-side; the view gates the
// button by role as a courtesy.
import { deleteRequest, get, patch, post, put } from './client';

export type McpServerState =
  'disabled' | 'stopped' | 'starting' | 'connected' | 'restarting' | 'crashed';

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

// --- CRUD + ephemeral test (issue #48) ---

/** Owner-only detail. env/headers arrive key-visible/value-masked:
 * `{ TOKEN: null }` — null means "stored, never sent". */
export interface McpServerDetail {
  id: string;
  name: string;
  enabled: boolean;
  transport: 'stdio' | 'http';
  command: string | null;
  args: string[] | null;
  env_keys: Record<string, null> | null;
  url: string | null;
  headers_keys: Record<string, null> | null;
}

/** Per-key keep semantics: null = keep stored value (spec §2). */
export type McpSecretMapInput = Record<string, string | null>;

export interface McpServerCreateInput {
  name: string;
  enabled: boolean;
  transport: 'stdio' | 'http';
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
}

export interface McpServerUpdateInput {
  name?: string;
  enabled?: boolean;
  transport?: 'stdio' | 'http';
  command?: string;
  args?: string[];
  env?: McpSecretMapInput;
  url?: string;
  headers?: McpSecretMapInput;
}

export interface McpTestInput extends McpServerUpdateInput {
  /** Edit mode: backend merges blank secret values from the stored row. */
  server_id?: string;
}

export interface McpTestResult {
  ok: boolean;
  tool_count: number | null;
  error: string | null;
}

export async function fetchMcpServerDetail(id: string): Promise<McpServerDetail> {
  return get<McpServerDetail>(`/api/mcp/servers/${id}`);
}

export async function createMcpServer(
  input: McpServerCreateInput
): Promise<McpServerDetail> {
  return post<McpServerDetail>('/api/mcp/servers', input);
}

export async function updateMcpServer(
  id: string,
  input: McpServerUpdateInput
): Promise<McpServerDetail> {
  return put<McpServerDetail>(`/api/mcp/servers/${id}`, input);
}

export async function setMcpServerEnabled(
  id: string,
  enabled: boolean
): Promise<McpServerDetail> {
  return patch<McpServerDetail>(`/api/mcp/servers/${id}`, { enabled });
}

export async function deleteMcpServer(id: string): Promise<void> {
  await deleteRequest<void>(`/api/mcp/servers/${id}`);
}

export async function testMcpServer(input: McpTestInput): Promise<McpTestResult> {
  return post<McpTestResult>('/api/mcp/servers/test', input);
}
