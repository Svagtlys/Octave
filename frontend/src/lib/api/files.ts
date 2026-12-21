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
