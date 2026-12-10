// MCP tool-tag client (PR #194): URL/shape contract against routes/mcp_tags.py.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  deleteRequest: vi.fn(),
  // instanceof ApiError must survive the module mock (client mock replaces the
  // class; stub it exactly like tests/modelTags.test.ts does for #188).
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
      this.name = 'ApiError';
    }
  },
}));
vi.mock('./client', () => clientMocks);

import {
  assignToolTags,
  createToolTagDef,
  deleteToolTagDef,
  fetchServerToolTags,
  fetchToolTagDefs,
  serverIdsFromError,
  updateToolTagDescription,
} from './mcpTags';
import { ApiError } from './client';

beforeEach(() => vi.clearAllMocks());

describe('tag defs', () => {
  it('fetchToolTagDefs GETs the registry and unwraps', async () => {
    clientMocks.get.mockResolvedValue({ tags: [{ name: 'ops', description: null }] });
    const defs = await fetchToolTagDefs();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/tags');
    expect(defs).toEqual([{ name: 'ops', description: null }]);
  });

  it('createToolTagDef POSTs the collection', async () => {
    clientMocks.post.mockResolvedValue({ name: 'ops', description: null });
    await createToolTagDef('ops', null);
    expect(clientMocks.post).toHaveBeenCalledWith('/api/mcp/tags', {
      name: 'ops',
      description: null,
    });
  });

  it('updateToolTagDescription PATCHes the item', async () => {
    clientMocks.patch.mockResolvedValue({ name: 'ops', description: 'd' });
    await updateToolTagDescription('ops', 'd');
    expect(clientMocks.patch).toHaveBeenCalledWith('/api/mcp/tags/ops', {
      description: 'd',
    });
  });

  it('deleteToolTagDef DELETEs, force as query param', async () => {
    clientMocks.deleteRequest.mockResolvedValue(undefined);
    await deleteToolTagDef('ops');
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith('/api/mcp/tags/ops');
    await deleteToolTagDef('ops', true);
    expect(clientMocks.deleteRequest).toHaveBeenLastCalledWith('/api/mcp/tags/ops?force=true');
  });
});

describe('assignments', () => {
  it('fetchServerToolTags GETs the per-server map', async () => {
    clientMocks.get.mockResolvedValue({ server_id: 's1', tags: { deploy: ['ops'] } });
    const res = await fetchServerToolTags('s1');
    expect(clientMocks.get).toHaveBeenCalledWith('/api/mcp/servers/s1/tags');
    expect(res.tags.deploy).toEqual(['ops']);
  });

  it('assignToolTags PUTs a full replacement list', async () => {
    clientMocks.put.mockResolvedValue({ server_id: 's1', tool_name: 'deploy', tags: ['ops'] });
    const res = await assignToolTags('s1', 'deploy', ['ops']);
    expect(clientMocks.put).toHaveBeenCalledWith('/api/mcp/servers/s1/tags/deploy', {
      tags: ['ops'],
    });
    expect(res.tags).toEqual(['ops']);
  });

  it('URL-encodes tool names', async () => {
    clientMocks.put.mockResolvedValue({ server_id: 's', tool_name: 'a/b', tags: [] });
    await assignToolTags('s', 'a/b', []);
    expect(clientMocks.put).toHaveBeenCalledWith('/api/mcp/servers/s/tags/a%2Fb', {
      tags: [],
    });
  });
});

describe('serverIdsFromError', () => {
  it('extracts server_ids from a 409 confirm body', () => {
    const body = JSON.stringify({
      detail: { error: 'McpTagInUse', detail: 'in use', server_ids: ['s1', 's2'] },
    });
    expect(serverIdsFromError(new ApiError(409, body))).toEqual(['s1', 's2']);
  });

  it('returns [] for other errors', () => {
    expect(serverIdsFromError(new ApiError(500, 'boom'))).toEqual([]);
    expect(serverIdsFromError(new Error('plain'))).toEqual([]);
  });
});
