// Remote provider credentials (Appendix → Providers).
// Backend: GET/PUT /api/settings/inference/subscriptions — per-user,
// env-allowlisted into the user's pi home auth.json. Values never come
// back from the server; status is boolean + names only.

import { get, post, put } from './client';

export interface SubscriptionStatus {
  provider: string;
  label: string;
  mode: 'api-key' | 'sign-in';
  env_names: string[];
  credential_names: string[];
  connected: boolean;
}

export async function fetchSubscriptions(): Promise<SubscriptionStatus[]> {
  return get<SubscriptionStatus[]>('/api/settings/inference/subscriptions');
}

/** Empty-string value for a name removes that credential (backend contract). */
export async function setProviderEnv(
  provider: string,
  env: Record<string, string>,
): Promise<void> {
  await put<void>('/api/settings/inference/subscriptions', { provider, env });
}

// ChatGPT plan (Codex models): device-code sign-in. The backend holds
// the pending grant; the UI shows the code and polls.

export interface ChatGptDeviceLogin {
  user_code: string;
  verification_uri: string;
  expires_in: number;
}

export type ChatGptPollStatus =
  | 'none'
  | 'pending'
  | 'connected'
  | 'expired'
  | 'failed';

export async function startChatGptSignIn(): Promise<ChatGptDeviceLogin> {
  return post<ChatGptDeviceLogin>(
    '/api/settings/inference/subscriptions/chatgpt/start',
  );
}

export async function pollChatGptSignIn(): Promise<{ status: ChatGptPollStatus }> {
  return post<{ status: ChatGptPollStatus }>(
    '/api/settings/inference/subscriptions/chatgpt/poll',
  );
}
