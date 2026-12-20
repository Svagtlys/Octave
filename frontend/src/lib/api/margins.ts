// Margin notes (D5 desktop margin column). Mirrors
// backend/src/octave/routes/sessions.py /sessions/{id}/margins.
import { deleteRequest, get, post } from './client';

export interface MarginNoteT {
  id: string;
  kind: 'note' | 'pin';
  body: string;
  /** Transcript seq the pin quotes (hover anchor); null for jottings. */
  source_seq: number | null;
  created_at: string | null;
}

export async function fetchMargins(sessionId: string): Promise<MarginNoteT[]> {
  return get<MarginNoteT[]>(`/api/sessions/${sessionId}/margins`);
}

export async function createMargin(
  sessionId: string,
  body: string,
  kind: 'note' | 'pin' = 'note',
  sourceSeq?: number | null
): Promise<MarginNoteT> {
  return post<MarginNoteT>(`/api/sessions/${sessionId}/margins`, {
    kind,
    body,
    source_seq: sourceSeq ?? null,
  });
}

export async function deleteMargin(sessionId: string, noteId: string): Promise<void> {
  await deleteRequest(`/api/sessions/${sessionId}/margins/${noteId}`);
}

/** Citation block prepended to a prompt that carries margin refs. pi sees
 * the quoted text; the durable handle stays the note id. */
export function composeWithCitations(refs: MarginNoteT[], text: string): string {
  if (refs.length === 0) return text;
  const quotes = refs
    .map((r) => `> ${r.body.replace(/\n/g, '\n> ')}\n  (${r.kind === 'pin' ? 'pinned from this page' : 'my margin note'})`)
    .join('\n');
  return `Citing from the margin:\n${quotes}\n\n${text}`;
}
