// MCP servers client (issue #47): URL/shape contract against the backend
// routes. Responses carry no secret material by construction (the backend
// view model omits env/headers/command/url).
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock('./client', () => clientMocks);

import { fetchMcpServers, syncMcpServers } from './mcpServers';

beforeEach(() => vi.clearAllMocks());

describe('fetchMcpServers', () => {
  it('GETs the servers path and unwraps the envelope', async () => {
    clientMocks.get.mockResolvedValue({
      servers: [
        {
          id: 's1',
          name: 'Alpha',
          transport: 'stdio',
          enabled: true,
          state: 'connected',
          last_error: null,
        },
      ],
    });
    const servers = await fetchMcpServers();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/servers');
    expect(servers).toHaveLength(1);
    expect(servers[0].state).toBe('connected');
  });
});

describe('syncMcpServers', () => {
  it('POSTs the sync path and returns the report', async () => {
    const report = {
      started: ['a'],
      stopped: [],
      replaced: [],
      renamed: [],
      unchanged: ['b'],
      skipped: [],
      failed: [],
    };
    clientMocks.post.mockResolvedValue(report);
    const res = await syncMcpServers();
    expect(clientMocks.post).toHaveBeenCalledWith('/api/mcp/servers/sync');
    expect(res.started).toEqual(['a']);
  });
});
