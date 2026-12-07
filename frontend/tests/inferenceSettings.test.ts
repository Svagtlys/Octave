// Inference settings client (issue #57): URL/payload contract against the
// backend routes. The api_key is only ever SENT (never received); GET shape
// carries api_key_set and nothing else key-related.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchInferenceSettings,
  updateInferenceSettings,
  fetchInferenceModels,
  fetchInferenceAdapters,
} from '../src/lib/api/inferenceSettings';

beforeEach(() => vi.clearAllMocks());

describe('fetchInferenceSettings', () => {
  it('GETs the settings path', async () => {
    clientMocks.get.mockResolvedValue({
      source: 'db',
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: null,
      api_key_set: false,
    });
    const res = await fetchInferenceSettings();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference');
    expect(res.source).toBe('db');
  });
});

describe('updateInferenceSettings', () => {
  it('PUTs the full payload', async () => {
    clientMocks.put.mockResolvedValue({ source: 'db' });
    await updateInferenceSettings({
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: 'm',
      api_key: 'sk-x',
      clear_api_key: false,
    });
    expect(clientMocks.put).toHaveBeenCalledWith('/api/settings/inference', {
      adapter: 'openai',
      base_url: 'http://a/v1',
      default_model: 'm',
      api_key: 'sk-x',
      clear_api_key: false,
    });
  });
});

describe('fetchInferenceModels', () => {
  it('returns the full envelope with probe fields', async () => {
    clientMocks.get.mockResolvedValue({
      models: [{ id: 'm1', owned_by: null }],
      tags_probed: true,
      tags_derived_for: 2,
    });
    const res = await fetchInferenceModels();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/models');
    expect(res).toEqual({
      models: [{ id: 'm1', owned_by: null }],
      tags_probed: true,
      tags_derived_for: 2,
    });
  });
});

describe('fetchInferenceAdapters', () => {
  it('unwraps the adapters envelope', async () => {
    clientMocks.get.mockResolvedValue({ adapters: ['openai'] });
    const adapters = await fetchInferenceAdapters();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/adapters');
    expect(adapters).toEqual(['openai']);
  });
});
