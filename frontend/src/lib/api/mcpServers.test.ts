// MCP servers client (issue #47): URL/shape contract against the backend
// routes. Responses carry no secret material by construction (the backend
// view model omits env/headers/command/url).
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  deleteRequest: vi.fn(),
}));
vi.mock('./client', () => clientMocks);

import {
  createMcpServer,
  deleteMcpServer,
  fetchMcpServerDetail,
  fetchMcpServers,
  setMcpServerEnabled,
  updateMcpServer,
} from './mcpServers';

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


describe('CRUD client (issue #48)', () => {
  it('fetchMcpServerDetail GETs the detail path', async () => {
    clientMocks.get.mockResolvedValue({ id: 's1', name: 'A', transport: 'stdio' });
    await fetchMcpServerDetail('s1');
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/servers/s1');
  });

  it('createMcpServer POSTs the collection', async () => {
    clientMocks.post.mockResolvedValue({ id: 's1' });
    await createMcpServer({
      name: 'A',
      enabled: true,
      transport: 'stdio',
      command: 'c',
    });
    expect(clientMocks.post).toHaveBeenCalledWith('/api/mcp/servers', {
      name: 'A',
      enabled: true,
      transport: 'stdio',
      command: 'c',
    });
  });

  it('updateMcpServer PUTs the item with the keep-semantics map', async () => {
    clientMocks.put.mockResolvedValue({ id: 's1' });
    await updateMcpServer('s1', { env: { TOKEN: null, NEW: 'v' } });
    expect(clientMocks.put).toHaveBeenCalledWith('/api/mcp/servers/s1', {
      env: { TOKEN: null, NEW: 'v' },
    });
  });

  it('setMcpServerEnabled PATCHes the enabled flag', async () => {
    clientMocks.patch.mockResolvedValue({ id: 's1' });
    await setMcpServerEnabled('s1', false);
    expect(clientMocks.patch).toHaveBeenCalledWith('/api/mcp/servers/s1', {
      enabled: false,
    });
  });

  it('deleteMcpServer DELETEs the item', async () => {
    clientMocks.deleteRequest.mockResolvedValue(undefined);
    await deleteMcpServer('s1');
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith('/api/mcp/servers/s1');
  });

});
