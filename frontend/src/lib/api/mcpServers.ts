// MCP server config API surface (rows only, ADR 0004). Mirrors the backend
// contract in backend/src/octave/routes/mcp_servers.py. Responses never
// carry config material (env/headers values) — the backend view model is
// the redaction boundary. The live-fleet surface (sync/test/tool explorer)
// was deleted with the in-house MCP client.
import { deleteRequest, get, patch, post, put } from './client';

export type McpServerState = 'configured' | 'disabled';

export interface McpServerView {
  id: string;
  name: string;
  transport: 'stdio' | 'http';
  enabled: boolean;
  state: McpServerState;
}

export async function fetchMcpServers(): Promise<McpServerView[]> {
  const res = await get<{ servers: McpServerView[] }>('/api/mcp/servers');
  return res.servers;
}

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

export type McpSecretMapInput = Record<string, string | null>;

export interface McpServerCreateInput {
  name: string;
  enabled?: boolean;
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

export async function fetchMcpServerDetail(id: string): Promise<McpServerDetail> {
  return get<McpServerDetail>(`/api/mcp/servers/${encodeURIComponent(id)}`);
}

export async function createMcpServer(input: McpServerCreateInput): Promise<McpServerDetail> {
  return post<McpServerDetail>('/api/mcp/servers', input);
}

export async function updateMcpServer(
  id: string,
  input: McpServerUpdateInput
): Promise<McpServerDetail> {
  return put<McpServerDetail>(`/api/mcp/servers/${encodeURIComponent(id)}`, input);
}

export async function setMcpServerEnabled(id: string, enabled: boolean): Promise<McpServerDetail> {
  return patch<McpServerDetail>(`/api/mcp/servers/${encodeURIComponent(id)}`, { enabled });
}

export async function deleteMcpServer(id: string): Promise<void> {
  await deleteRequest(`/api/mcp/servers/${encodeURIComponent(id)}`);
}
