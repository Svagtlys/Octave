// The page ledger: files (images/PDFs) that live behind a page.
// Chat images are mirrored server-side at send; uploads are explicit.

import { deleteRequest, get } from './client';

export interface FileMeta {
  id: string;
  session_id: string;
  filename: string;
  mime: string;
  size_bytes: number;
  source: 'chat' | 'upload';
  created_at: string;
}

/** Fire after sending images / uploading so open panels refetch. */
export const LEDGER_EVENT = 'octave:ledger-changed';

export function notifyLedgerChanged(): void {
  window.dispatchEvent(new Event(LEDGER_EVENT));
}

export async function listSessionFiles(sessionId: string): Promise<FileMeta[]> {
  return get<FileMeta[]>(`/api/sessions/${encodeURIComponent(sessionId)}/files`);
}

export function fileUrl(fileId: string): string {
  return `${import.meta.env.VITE_API_URL ?? ''}/api/files/${encodeURIComponent(fileId)}`;
}

export async function deleteSessionFile(fileId: string): Promise<void> {
  await deleteRequest<void>(`/api/files/${encodeURIComponent(fileId)}`);
}

/** Explicit ledger upload (multipart — the shared JSON client won't do). */
export async function uploadSessionFile(sessionId: string, file: File): Promise<FileMeta> {
  const form = new FormData();
  form.append('file', file, file.name);
  const res = await fetch(
    `${import.meta.env.VITE_API_URL ?? ''}/api/sessions/${encodeURIComponent(sessionId)}/files`,
    { method: 'POST', body: form, credentials: 'include' }
  );
  if (!res.ok) {
    let detail = `upload failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  return (await res.json()) as FileMeta;
}
