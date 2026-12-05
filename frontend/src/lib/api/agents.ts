// Agent assignments API surface (issue #184). Mirrors the backend contract
// in backend/src/octave/routes/agents.py: GET returns the full validated
// AgentAssignments (defaults filled); PATCH sends a partial object — only
// keys present are merged (undefined = untouched, explicit null = clear).
import { get, patch } from './client';

export interface AgentAssignments {
  prompt: string | null;
  skills: string[];
  preference_tags: string[];
  tags: string[];
  preference_names: string[];
  token_budget: number | null;
  tools_default_searchable: boolean;
}

export interface SessionAgent {
  instance_id: string;
  agent_id: string;
  agent_name: string;
  definition_status: 'active' | 'paused';
  instance_status: 'idle' | 'active';
  assignments: AgentAssignments;
}

export async function fetchSessionAgents(sessionId: string): Promise<SessionAgent[]> {
  const res = await get<{ items: SessionAgent[] }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/agents`,
  );
  return res.items;
}

export async function patchAgentAssignments(
  agentId: string,
  patchBody: Partial<AgentAssignments>,
): Promise<AgentAssignments> {
  const res = await patch<{ assignments: AgentAssignments }>(
    `/api/agents/${encodeURIComponent(agentId)}`,
    patchBody,
  );
  return res.assignments;
}
