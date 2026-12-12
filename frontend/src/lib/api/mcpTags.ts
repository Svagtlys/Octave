// MCP tool-tag registry + assignment client (PR #194). Mirrors the backend
// contract in routes/mcp_tags.py. Writes are owner-only server-side; the UI
// also gates them. serverIdsFromError decodes the confirm-and-force 409 body.
import { ApiError, deleteRequest, get, patch, post, put } from './client';

export interface ToolTagDef {
  name: string;
  description: string | null;
}

export interface ServerToolTags {
  server_id: string;
  tags: Record<string, string[]>;
}

export interface AssignToolTagsResult {
  server_id: string;
  tool_name: string;
  tags: string[];
}

const BASE = '/api/mcp/tags';

export async function fetchToolTagDefs(): Promise<ToolTagDef[]> {
  const res = await get<{ tags: ToolTagDef[] }>(BASE);
  return res.tags;
}

export async function createToolTagDef(
  name: string,
  description?: string | null
): Promise<ToolTagDef> {
  return post<ToolTagDef>(BASE, { name, description: description ?? null });
}

export async function updateToolTagDescription(
  name: string,
  description: string | null
): Promise<ToolTagDef> {
  return patch<ToolTagDef>(`${BASE}/${encodeURIComponent(name)}`, { description });
}

export async function deleteToolTagDef(name: string, force = false): Promise<void> {
  await deleteRequest<void>(`${BASE}/${encodeURIComponent(name)}${force ? '?force=true' : ''}`);
}

export async function fetchServerToolTags(serverId: string): Promise<ServerToolTags> {
  return get<ServerToolTags>(`/api/mcp/servers/${encodeURIComponent(serverId)}/tags`);
}

export async function assignToolTags(
  serverId: string,
  toolName: string,
  tags: string[]
): Promise<AssignToolTagsResult> {
  return put<AssignToolTagsResult>(
    `/api/mcp/servers/${encodeURIComponent(serverId)}/tags/${encodeURIComponent(toolName)}`,
    { tags }
  );
}

/** Server ids carried by a tag-def delete conflict (409) error body. */
export function serverIdsFromError(err: unknown): string[] {
  if (err instanceof ApiError) {
    try {
      const body = JSON.parse(err.message) as {
        detail?: { server_ids?: unknown };
      };
      const ids = body.detail?.server_ids;
      return Array.isArray(ids) ? (ids as string[]) : [];
    } catch {
      return [];
    }
  }
  return [];
}
