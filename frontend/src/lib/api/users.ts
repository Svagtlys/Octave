// Household management API (Appendix). Mirrors backend routes/auth.py:
// GET/POST /auth/users + PATCH /auth/users/{id} are owner-only.

import { get, patch, post } from './client';

export interface HouseholdUser {
  id: string;
  username: string;
  display_name: string;
  role: 'owner' | 'member';
  status: 'active' | 'deactivated';
}

export async function fetchUsers(): Promise<HouseholdUser[]> {
  return get<HouseholdUser[]>('/api/auth/users');
}

export async function createUser(input: {
  username: string;
  password: string;
  display_name: string;
}): Promise<HouseholdUser> {
  return post<HouseholdUser>('/api/auth/users', input);
}

export async function setUserStatus(
  userId: string,
  status: 'active' | 'deactivated',
): Promise<HouseholdUser> {
  return patch<HouseholdUser>(`/api/auth/users/${encodeURIComponent(userId)}`, {
    status,
  });
}
