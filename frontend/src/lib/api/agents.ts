// Agent management API surface (issue #187). Mirrors the backend contract in
// backend/src/octave/routes/agents.py and routes/sessions.py: definitions are
// owner-writable (403 for members), model_tag binds a TagModelBinding, PATCH
// sends a partial object — only keys present are merged (undefined =
// untouched, explicit null clears assignment keys). Session binding locks
// with 409 once any agent instance exists for the session.
import { deleteRequest, get, patch, post } from './client';

export interface AgentAssignments {
  prompt: string | null;
  skills: string[];
  preference_tags: string[];
  tags: string[];
  preference_names: string[];
  token_budget: number | null;
  tools_default_searchable: boolean;
}

export interface AgentDefinition {
  id: string;
  name: string;
  status: 'active' | 'paused';
  model_binding: {
    kind: string;
    tags?: string[];
    /** Legacy single-tag shape; the backend migrates on read. */
    tag?: string;
    adapter?: string;
    model?: string;
  } | null;
  assignments: AgentAssignments;
}

export interface SessionAgent {
  instance_id: string;
  agent_id: string;
  agent_name: string;
  definition_status: 'active' | 'paused';
  instance_status: 'idle' | 'active';
  assignments: AgentAssignments;
}

/** Every agent definition (management page + chat picker). */
export async function listAgents(): Promise<AgentDefinition[]> {
  const res = await get<{ items: AgentDefinition[] }>('/api/agents');
  return res.items;
}

/** Owner-only create bound to model capability tags; 201 -> the new row. */
export async function createAgent(input: {
  name: string;
  model_tags: string[];
}): Promise<AgentDefinition> {
  return post<AgentDefinition>('/api/agents', input);
}

/**
 * Owner-only partial update. Only keys present in the body merge / edit;
 * explicit null clears assignment keys. 404 unknown agent, 422 invalid
 * tag/budget shapes.
 */
export async function patchAgent(
  agentId: string,
  body: {
    name?: string;
    model_tags?: string[];
  } & Partial<AgentAssignments>
): Promise<AgentDefinition> {
  return patch<AgentDefinition>(`/api/agents/${encodeURIComponent(agentId)}`, body);
}

/** Owner-only delete; 409 for the built-in agent or while serving sessions. */
export async function deleteAgent(agentId: string): Promise<void> {
  await deleteRequest<void>(`/api/agents/${encodeURIComponent(agentId)}`);
}

/** The session's running-agent roster (membership-gated). */
export async function fetchSessionAgents(sessionId: string): Promise<SessionAgent[]> {
  const res = await get<{ items: SessionAgent[] }>(
    `/api/sessions/${encodeURIComponent(sessionId)}/agents`
  );
  return res.items;
}

/**
 * Choose the chat's agent before its first message (owner-only). 409 once
 * the roster is locked; 422 unknown agent id.
 */
export async function setSessionAgent(sessionId: string, agentId: string | null): Promise<void> {
  await patch(`/api/sessions/${encodeURIComponent(sessionId)}/agent`, {
    agent_id: agentId,
  });
}

// Availability tier view (issue #185, ADR 0003): per-agent tier per fleet
// tool. Read-only observability of the injected/searchable policy — tiers are
// derived, never stored. Mirrors ToolAvailabilityResponse in routes/agents.py.

export interface AvailabilityTool {
  name: string;
  description: string | null;
  tags: string[];
  tier: 'injected' | 'searchable';
}

export interface ServerAvailability {
  server_id: string;
  server_name: string;
  state: 'stopped' | 'starting' | 'connected' | 'restarting' | 'crashed';
  tools: AvailabilityTool[];
}

export interface ToolAvailability {
  agent_id: string;
  agent_name: string;
  agent_tags: string[];
  tools_default_searchable: boolean;
  counts: { injected: number; searchable: number };
  servers: ServerAvailability[];
  disconnected_servers: string[];
}

/** Per-agent availability tiers over the fleet (issue #185). */
export async function fetchAgentToolAvailability(
  agentId: string
): Promise<ToolAvailability> {
  return get<ToolAvailability>(
    `/api/agents/${encodeURIComponent(agentId)}/tool-availability`
  );
}
