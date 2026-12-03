// MCP global settings API surface (issue #58). Mirrors the backend contract in
// backend/src/octave/routes/settings_mcp.py. No secrets — every field is a
// non-sensitive tuning knob. default_transport drives the server-form preselect.
import { get, put } from './client';

export type McpTransport = 'stdio' | 'http';

export interface McpGlobalConfig {
  source: 'db' | 'env';
  default_transport: McpTransport;
  request_timeout_seconds: number;
  initialize_timeout_seconds: number;
  restart_base_delay_seconds: number;
  restart_max_delay_seconds: number;
  restart_max_attempts: number;
}

export interface UpdateMcpGlobalConfigInput {
  default_transport: McpTransport;
  request_timeout_seconds: number;
  initialize_timeout_seconds: number;
  restart_base_delay_seconds: number;
  restart_max_delay_seconds: number;
  restart_max_attempts: number;
}

export async function fetchMcpSettings(): Promise<McpGlobalConfig> {
  return get<McpGlobalConfig>('/api/settings/mcp');
}

export async function updateMcpSettings(
  input: UpdateMcpGlobalConfigInput
): Promise<McpGlobalConfig> {
  return put<McpGlobalConfig>('/api/settings/mcp', input);
}
