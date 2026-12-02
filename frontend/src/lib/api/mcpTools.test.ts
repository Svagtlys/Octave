// MCP tool explorer client (issue #49): URL/shape contract against the
// backend routes. Tool schemas are not secrets (the agent already sees them);
// config material never appears in these responses.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock('./client', () => clientMocks);

import { fetchFleetTools, fetchServerTools, refreshServerTools } from './mcpTools';

beforeEach(() => vi.clearAllMocks());

describe('fetchServerTools', () => {
  it('GETs the tools path', async () => {
    clientMocks.get.mockResolvedValue({
      server_id: 's1',
      server_name: 'Alpha',
      transport: 'stdio',
      enabled: true,
      state: 'connected',
      registered: true,
      fetched_at: null,
      last_error: null,
      tools: [{ name: 'echo', description: null, input_schema: { type: 'object' } }],
    });
    const res = await fetchServerTools('s1');
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/servers/s1/tools');
    expect(res.registered).toBe(true);
    expect(res.tools[0].name).toBe('echo');
  });
});

describe('refreshServerTools', () => {
  it('POSTs the tools/refresh path', async () => {
    clientMocks.post.mockResolvedValue({
      server_id: 's1',
      server_name: 'Alpha',
      transport: 'stdio',
      enabled: true,
      state: 'connected',
      registered: true,
      fetched_at: null,
      last_error: null,
      tools: [],
    });
    const res = await refreshServerTools('s1');
    expect(clientMocks.post).toHaveBeenCalledWith('/api/mcp/servers/s1/tools/refresh');
    expect(res.tools).toEqual([]);
  });
});

describe('fetchFleetTools', () => {
  it('GETs the fleet path and unwraps the envelope', async () => {
    clientMocks.get.mockResolvedValue({
      tools: [
        {
          server_id: 's1',
          server_name: 'Alpha',
          state: 'connected',
          name: 'echo',
          description: null,
          input_schema: { type: 'object' },
        },
      ],
    });
    const tools = await fetchFleetTools();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/tools');
    expect(tools[0].server_name).toBe('Alpha');
  });
});
