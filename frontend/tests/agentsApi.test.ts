// Agent assignments API client (issue #184).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchSessionAgents, patchAgentAssignments } from '../src/lib/api/agents';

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
          assignments: {
            prompt: null,
            skills: [],
            preference_tags: [],
            tags: ['coding'],
            preference_names: [],
            token_budget: null,
            tools_default_searchable: false,
          },
        },
      ],
    });
    const agents = await fetchSessionAgents('s/1');
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://localhost:8000/api/sessions/s%2F1/agents',
    );
    expect(agents[0].agent_name).toBe('Octave');
  });
});

describe('patchAgentAssignments', () => {
  it('PATCHes with only the changed keys and returns assignments', async () => {
    const fetchMock = stubFetch(200, {
      assignments: {
        prompt: null,
        skills: [],
        preference_tags: [],
        tags: ['x'],
        preference_names: [],
        token_budget: null,
        tools_default_searchable: true,
      },
    });
    const result = await patchAgentAssignments('a1', {
      tags: ['x'],
      tools_default_searchable: true,
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://localhost:8000/api/agents/a1');
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body)).toEqual({ tags: ['x'], tools_default_searchable: true });
    expect(result.tools_default_searchable).toBe(true);
  });
});
