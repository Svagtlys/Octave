// Agent management API client (issue #187).
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createAgent,
  deleteAgent,
  fetchAgentToolAvailability,
  fetchSessionAgents,
  listAgents,
  patchAgent,
  setSessionAgent,
} from '../src/lib/api/agents';

function stubFetch(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status < 400,
    status,
    text: async () => JSON.stringify(body),
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

const definition = {
  id: 'a1',
  name: 'Coder',
  status: 'active',
  model_binding: { kind: 'tag', tag: 'quick' },
  assignments: {
    prompt: null,
    skills: [],
    preference_tags: [],
    tags: ['coding'],
    preference_names: [],
    token_budget: null,
    tools_default_searchable: false,
  },
};

describe('listAgents', () => {
  it('GETs the definitions endpoint and returns items', async () => {
    const fetchMock = stubFetch(200, { items: [definition] });
    const agents = await listAgents();
    expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:8000/api/agents');
    expect(agents[0].name).toBe('Coder');
    expect(agents[0].model_binding).toEqual({ kind: 'tag', tag: 'quick' });
  });
});

describe('createAgent', () => {
  it('POSTs name + model_tags', async () => {
    const fetchMock = stubFetch(201, definition);
    const created = await createAgent({ name: 'Coder', model_tags: ['quick'] });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://localhost:8000/api/agents');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ name: 'Coder', model_tags: ['quick'] });
    expect(created.id).toBe('a1');
  });
});

describe('patchAgent', () => {
  it('PATCHes with only the given keys and returns the definition', async () => {
    const fetchMock = stubFetch(200, { ...definition, name: 'New' });
    const updated = await patchAgent('a1', { name: 'New', tags: ['x'] });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://localhost:8000/api/agents/a1');
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body)).toEqual({ name: 'New', tags: ['x'] });
    expect(updated.name).toBe('New');
  });
});

describe('deleteAgent', () => {
  it('DELETEs the definition path', async () => {
    const fetchMock = stubFetch(204, '');
    await deleteAgent('a/1');
    expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:8000/api/agents/a%2F1');
    expect(fetchMock.mock.calls[0][1].method).toBe('DELETE');
  });
});

describe('fetchSessionAgents', () => {
  it('GETs the roster endpoint and returns items', async () => {
    const fetchMock = stubFetch(200, {
      items: [
        {
          instance_id: 'i1',
          agent_id: 'a1',
          agent_name: 'Octave',
          definition_status: 'active',
          instance_status: 'idle',
          assignments: definition.assignments,
        },
      ],
    });
    const agents = await fetchSessionAgents('s/1');
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://localhost:8000/api/sessions/s%2F1/agents'
    );
    expect(agents[0].agent_name).toBe('Octave');
  });
});

describe('setSessionAgent', () => {
  it('PATCHes the session agent binding', async () => {
    const fetchMock = stubFetch(200, {});
    await setSessionAgent('s1', 'a1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://localhost:8000/api/sessions/s1/agent');
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body)).toEqual({ agent_id: 'a1' });
  });

  it('sends null to clear the choice', async () => {
    const fetchMock = stubFetch(200, {});
    await setSessionAgent('s1', null);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ agent_id: null });
  });
});

describe('fetchAgentToolAvailability', () => {
  it('GETs the agent tool-availability path', async () => {
    const fetchMock = stubFetch(200, {
      agent_id: 'a_1',
      agent_name: 'Octave',
      agent_tags: ['coding'],
      tools_default_searchable: false,
      counts: { injected: 2, searchable: 1 },
      servers: [
        {
          server_id: 's1',
          server_name: 'Alpha',
          state: 'connected',
          tools: [
            { name: 'edit', description: 'Edit files', tags: ['coding'], tier: 'injected' },
          ],
        },
      ],
      disconnected_servers: ['Beta'],
    });
    const res = await fetchAgentToolAvailability('a_1');
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://localhost:8000/api/agents/a_1/tool-availability'
    );
    expect(fetchMock.mock.calls[0][1].method).toBe('GET');
    expect(res.counts.injected).toBe(2);
    expect(res.servers[0].tools[0].tier).toBe('injected');
    expect(res.disconnected_servers).toEqual(['Beta']);
  });
});

