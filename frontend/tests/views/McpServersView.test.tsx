// McpServersView (issue #47): list + status pills, empty/error states,
// owner-gated Apply changes (sync) with a summary strip and refetch.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServersView from '../../src/views/McpServersView';

const api = vi.hoisted(() => ({
  fetchMcpServers: vi.fn(),
  syncMcpServers: vi.fn(),
}));
vi.mock('../../src/lib/api/mcpServers', () => api);

const authMocks = vi.hoisted(() => ({ role: 'owner' as 'owner' | 'member' }));
vi.mock('../../src/lib/auth/useAuth', () => ({
  useAuth: () => ({
    user: { id: 'u1', username: 'u', display_name: 'U', role: authMocks.role },
    status: 'authed',
    login: vi.fn(),
    logout: vi.fn(),
    bootstrap: vi.fn(),
  }),
}));

const server = (overrides = {}) => ({
  id: 's1',
  name: 'Alpha',
  transport: 'stdio' as const,
  enabled: true,
  state: 'connected' as const,
  last_error: null,
  ...overrides,
});

const emptyReport = {
  started: [],
  stopped: [],
  replaced: [],
  renamed: [],
  unchanged: [],
  skipped: [],
  failed: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchMcpServers.mockResolvedValue([]);
  api.syncMcpServers.mockResolvedValue(emptyReport);
});

describe('McpServersView', () => {
  it('renders rows with transport and status pills', async () => {
    api.fetchMcpServers.mockResolvedValue([
      server(),
      server({ id: 's2', name: 'Beta', transport: 'http', state: 'stopped' }),
    ]);
    render(<McpServersView />);
    expect(await screen.findByText('Alpha')).toBeTruthy();
    expect(screen.getByText('Beta')).toBeTruthy();
    expect(screen.getByText('Connected')).toBeTruthy();
    expect(screen.getByText('Stopped')).toBeTruthy();
    expect(screen.getByText('stdio')).toBeTruthy();
    expect(screen.getByText('http')).toBeTruthy();
  });

  it('labels the status column as Octave connector status', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    expect(
      await screen.findByRole('columnheader', { name: 'Octave connector status' })
    ).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Server' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Transport' })).toBeTruthy();
  });

  it('shows last_error only on crashed rows', async () => {
    api.fetchMcpServers.mockResolvedValue([
      server({ state: 'crashed', last_error: 'connection refused' }),
      server({ id: 's2', name: 'Beta', state: 'restarting', last_error: 'old failure' }),
    ]);
    render(<McpServersView />);
    expect(await screen.findByText('connection refused')).toBeTruthy();
    expect(screen.queryByText('old failure')).toBeNull();
    expect(screen.getByText('Restarting')).toBeTruthy();
  });

  it('renders the empty state', async () => {
    render(<McpServersView />);
    expect(await screen.findByText(/No MCP servers configured/)).toBeTruthy();
  });

  it('shows an error banner with Retry that re-fetches', async () => {
    api.fetchMcpServers.mockRejectedValueOnce(new Error('offline'));
    render(<McpServersView />);
    expect(await screen.findByText(/load servers/)).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/No MCP servers configured/)).toBeTruthy();
  });

  it('member does not see Apply changes', async () => {
    authMocks.role = 'member';
    render(<McpServersView />);
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: /Apply changes/ })).toBeNull();
  });

  it('owner syncs: summary strip with non-empty buckets, then refetch', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, started: ['a'], failed: ['b'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/Started 1 · Failed 1/)).toBeTruthy();
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('all-unchanged sync reports up to date', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, unchanged: ['a'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/Fleet already up to date/)).toBeTruthy();
  });

  it('sync failure shows an inline error and keeps the list', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    api.syncMcpServers.mockRejectedValueOnce(new Error('boom'));
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    expect(await screen.findByText(/apply changes/)).toBeTruthy();
    expect(screen.getByText('Alpha')).toBeTruthy();
  });

  it('dismissing the summary strip hides it', async () => {
    api.syncMcpServers.mockResolvedValue({ ...emptyReport, started: ['a'] });
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply changes' }));
    await screen.findByText(/Started 1/);
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(/Started 1/)).toBeNull();
  });
});
