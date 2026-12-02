// MCP tool explorer API surface (issue #49). Mirrors the backend contract in
// backend/src/octave/routes/mcp_servers.py. Tool schemas are not secrets (the
// agent already sees them) — reads are visibility (any authed user), refresh
// is owner-only. Config material never appears in these responses.
import { get, post } from './client';
import type { McpServerState } from './mcpServers';

export interface McpToolView {
  name: string;
  description: string | null;
  input_schema: Record<string, unknown>;
}

export interface McpServerTools {
  server_id: string;
  server_name: string;
  transport: 'stdio' | 'http';
  enabled: boolean;
  state: McpServerState;
  registered: boolean;
  fetched_at: string | null;
  last_error: string | null;
  tools: McpToolView[];
}

export async function fetchServerTools(id: string): Promise<McpServerTools> {
  return get<McpServerTools>(`/api/mcp/servers/${id}/tools`);
}

export async function refreshServerTools(id: string): Promise<McpServerTools> {
  return post<McpServerTools>(`/api/mcp/servers/${id}/tools/refresh`);
}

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
