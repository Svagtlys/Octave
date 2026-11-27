// Inference settings client (issue #57): URL/payload contract against the
// backend routes. The api_key is only ever SENT (never received); GET shape
// carries api_key_set + api_key_hint.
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
      api_key_hint: null,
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
  it('unwraps the models envelope', async () => {
    clientMocks.get.mockResolvedValue({
      models: [{ id: 'm1', owned_by: null }],
    });
    const models = await fetchInferenceModels();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/inference/models');
    expect(models).toEqual([{ id: 'm1', owned_by: null }]);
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
