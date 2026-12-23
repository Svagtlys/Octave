// Stickies API — the Now pile (Notebook UI, plan 2026-12-29). Mirrors
// backend routes/stickies.py. Positions persist where the user dropped them;
// dismiss is a hard DELETE.

import { deleteRequest, get, patch, post } from './client';

export interface Sticky {
  id: string;
  body: string;
  source: string | null;
  pos_x: number | null;
  pos_y: number | null;
  created_at: string;
}

export async function fetchStickies(): Promise<Sticky[]> {
  return get<Sticky[]>('/api/stickies');
}

export async function createSticky(
  body: string,
  source?: string,
): Promise<Sticky> {
  return post<Sticky>('/api/stickies', { body, source: source ?? null });
}

export async function moveSticky(
  id: string,
  posX: number,
  posY: number,
): Promise<Sticky> {
  return patch<Sticky>(`/api/stickies/${encodeURIComponent(id)}`, {
    pos_x: posX,
    pos_y: posY,
  });
}

export async function dismissSticky(id: string): Promise<void> {
  await deleteRequest<void>(`/api/stickies/${encodeURIComponent(id)}`);
}


/** Cross-component invalidation: the docked SideRail and the floating
 * StickiesLayer both render the same rows; whoever mutates announces. */
export function announceStickiesChanged(): void {
  window.dispatchEvent(new Event('octave:stickies-changed'));
}
