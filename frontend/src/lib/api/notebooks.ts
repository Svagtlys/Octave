// Notebook shelving API (Notebook UI, plan 2026-12-29). Mirrors backend
// routes/notebooks.py: the ToC is the notebook list with recent pages; the
// detail route answers every page of one notebook.

import { deleteRequest, get, patch, post } from './client';

export interface PageSummary {
  id: string;
  title: string | null;
  pinned: boolean;
  created_at: string;
  last_activity: string;
}

export interface NotebookSummary {
  id: string;
  name: string;
  page_count: number;
  recent_pages: PageSummary[];
}

export interface NotebookDetail {
  id: string;
  name: string;
  pages: PageSummary[];
}

export async function fetchNotebooks(): Promise<NotebookSummary[]> {
  return get<NotebookSummary[]>('/api/notebooks');
}

export async function createNotebook(name: string): Promise<NotebookSummary> {
  return post<NotebookSummary>('/api/notebooks', { name });
}

export async function renameNotebook(
  notebookId: string,
  name: string,
): Promise<NotebookSummary> {
  return patch<NotebookSummary>(`/api/notebooks/${encodeURIComponent(notebookId)}`, {
    name,
  });
}

export async function fetchNotebook(notebookId: string): Promise<NotebookDetail> {
  return get<NotebookDetail>(`/api/notebooks/${encodeURIComponent(notebookId)}`);
}

export async function deleteNotebook(notebookId: string): Promise<void> {
  await deleteRequest<void>(`/api/notebooks/${encodeURIComponent(notebookId)}`);
}
