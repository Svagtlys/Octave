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
