// MCP global settings client (issue #58): URL/payload contract vs the backend.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => clientMocks);

import {
  fetchMcpSettings,
  updateMcpSettings,
} from '../src/lib/api/mcpSettings';

beforeEach(() => vi.clearAllMocks());

describe('fetchMcpSettings', () => {
  it('GETs the settings path', async () => {
    clientMocks.get.mockResolvedValue({
      source: 'db',
      default_transport: 'http',
      request_timeout_seconds: 20,
      initialize_timeout_seconds: 15,
      restart_base_delay_seconds: 2,
      restart_max_delay_seconds: 45,
      restart_max_attempts: 4,
    });
    const res = await fetchMcpSettings();
    expect(clientMocks.get).toHaveBeenCalledWith('/api/settings/mcp');
    expect(res.source).toBe('db');
    expect(res.default_transport).toBe('http');
  });
});

describe('updateMcpSettings', () => {
  it('PUTs the full payload', async () => {
    clientMocks.put.mockResolvedValue({ source: 'db' });
    await updateMcpSettings({
      default_transport: 'stdio',
      request_timeout_seconds: 30,
      initialize_timeout_seconds: 30,
      restart_base_delay_seconds: 1,
      restart_max_delay_seconds: 60,
      restart_max_attempts: 5,
    });
    expect(clientMocks.put).toHaveBeenCalledWith('/api/settings/mcp', {
      default_transport: 'stdio',
      request_timeout_seconds: 30,
      initialize_timeout_seconds: 30,
      restart_base_delay_seconds: 1,
      restart_max_delay_seconds: 60,
      restart_max_attempts: 5,
    });
  });
});
