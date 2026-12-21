import { get, put } from './client';

/**
 * Session collaboration profiles ("ask me like I'm…"). Mirrors
 * pi_bridge/collab.py — area ids and level ids must stay in sync.
 */

export const COLLAB_AREAS = [
  { id: 'code', label: 'Code & technical' },
  { id: 'art', label: 'Art & visuals' },
  { id: 'design', label: 'Design & UX' },
  { id: 'security', label: 'Security & privacy' },
  { id: 'tools', label: 'Tools & setup' },
  { id: 'other', label: 'Everything else' },
] as const;

export const COLLAB_LEVELS = [
  { id: 'just-do-it', label: 'Just do it', hint: 'decide, act, one-line report — don’t ask' },
  { id: 'working', label: 'Working knowledge', hint: 'ask only for the genuinely-mine calls' },
  { id: 'teach-me', label: 'Teach me', hint: 'explain what & why as you go' },
  { id: 'expert', label: 'Expert', hint: 'no hand-holding, full vocabulary' },
] as const;

export type CollabAreaId = (typeof COLLAB_AREAS)[number]['id'];
export type CollabLevelId = (typeof COLLAB_LEVELS)[number]['id'];

export interface CollabProfile {
  areas: Partial<Record<CollabAreaId, CollabLevelId>>;
  notes: string | null;
}

export async function fetchCollabProfile(
  sessionId: string,
): Promise<CollabProfile | null> {
  const res = await get<{ profile: CollabProfile | null }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/profile`,
  );
  return res.profile;
}

export async function putCollabProfile(
  sessionId: string,
  profile: CollabProfile,
): Promise<CollabProfile> {
  const res = await put<{ profile: CollabProfile }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/profile`,
    profile,
  );
  return res.profile;
}
