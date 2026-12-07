// Model tag registry client (issue #188). Mirrors the backend contract in
// routes/settings_inference.py. Writes are owner-only server-side; the UI also
// gates them. modelIdsFromError decodes the confirm-and-force 409 body.
import { ApiError, deleteRequest, get, patch, post, put } from './client';

export interface ModelTagDef {
  name: string;
  description: string | null;
}

export interface TagRegistry {
  tags: ModelTagDef[];
  assignments: Record<string, string[]>;
  config_saved: boolean;
}

export interface AssignResult {
  model_id: string;
  tags: string[];
}

const BASE = '/api/settings/inference/tags';

export async function fetchTagRegistry(): Promise<TagRegistry> {
  return get<TagRegistry>(BASE);
}

export async function createTagDef(
  name: string,
  description?: string | null
): Promise<ModelTagDef> {
  return post<ModelTagDef>(BASE, { name, description: description ?? null });
}

export async function updateTagDescription(
  name: string,
  description: string | null
): Promise<ModelTagDef> {
  return patch<ModelTagDef>(`${BASE}/${encodeURIComponent(name)}`, { description });
}

export async function deleteTagDef(name: string, force = false): Promise<void> {
  await deleteRequest<void>(`${BASE}/${encodeURIComponent(name)}${force ? '?force=true' : ''}`);
}

export async function assignModelTags(modelId: string, tags: string[]): Promise<AssignResult> {
  return put<AssignResult>(`${BASE}/assignments/${encodeURIComponent(modelId)}`, { tags });
}

/** Model ids carried by a tag, read from a delete-conflict (409) error body. */
export function modelIdsFromError(err: unknown): string[] {
  if (err instanceof ApiError) {
    try {
      const body = JSON.parse(err.message) as {
        detail?: { model_ids?: unknown };
      };
      const ids = body.detail?.model_ids;
      return Array.isArray(ids) ? (ids as string[]) : [];
    } catch {
      return [];
    }
  }
  return [];
}
