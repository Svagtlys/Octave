// Model tag registry client (issue #188): URL/payload contract against the
// backend tag routes. deleteTagDef appends ?force=true only when asked.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  deleteRequest: vi.fn(),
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
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchTagRegistry,
  createTagDef,
  updateTagDescription,
  deleteTagDef,
  assignModelTags,
  modelIdsFromError,
} from '../src/lib/api/modelTags';

beforeEach(() => vi.clearAllMocks());

describe('fetchTagRegistry', () => {
  it('GETs the tags path', async () => {
    clientMocks.get.mockResolvedValue({ tags: [], assignments: {}, config_saved: false });
    const res = await fetchTagRegistry();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/tags');
    expect(res.config_saved).toBe(false);
  });
});

describe('createTagDef', () => {
  it('POSTs name + description', async () => {
    clientMocks.post.mockResolvedValue({ name: 'coding', description: null });
    await createTagDef('coding');
    expect(clientMocks.post).toHaveBeenCalledWith('/api/settings/inference/tags', {
      name: 'coding',
      description: null,
    });
  });
});

describe('updateTagDescription', () => {
  it('PATCHes the encoded tag path', async () => {
    clientMocks.patch.mockResolvedValue({ name: 'coding', description: 'x' });
    await updateTagDescription('coding', 'x');
    expect(clientMocks.patch).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding',
      { description: 'x' },
    );
  });
});

describe('deleteTagDef', () => {
  it('DELETEs without force by default', async () => {
    clientMocks.deleteRequest.mockResolvedValue({});
    await deleteTagDef('coding');
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding',
    );
  });
  it('appends ?force=true when forced', async () => {
    clientMocks.deleteRequest.mockResolvedValue({});
    await deleteTagDef('coding', true);
    expect(clientMocks.deleteRequest).toHaveBeenCalledWith(
      '/api/settings/inference/tags/coding?force=true',
    );
  });
});

describe('assignModelTags', () => {
  it('PUTs the full tag list to the encoded model path', async () => {
    clientMocks.put.mockResolvedValue({ model_id: 'm/1', tags: ['coding'] });
    await assignModelTags('m/1', ['coding']);
    expect(clientMocks.put).toHaveBeenCalledWith(
      '/api/settings/inference/tags/assignments/m%2F1',
      { tags: ['coding'] },
    );
  });
});

describe('modelIdsFromError', () => {
  it('reads model_ids from a wrapped 409 detail', () => {
    const err = new clientMocks.ApiError(
      409,
      JSON.stringify({ detail: { error: 'ModelTagInUse', model_ids: ['a', 'b'] } }),
    );
    expect(modelIdsFromError(err)).toEqual(['a', 'b']);
  });
  it('returns [] for non-ApiError or unparsable bodies', () => {
    expect(modelIdsFromError(new Error('boom'))).toEqual([]);
    expect(modelIdsFromError(new clientMocks.ApiError(500, 'not json'))).toEqual([]);
  });
});
