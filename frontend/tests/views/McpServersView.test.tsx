// McpServersView (issue #47): list + status pills, empty/error states,
// owner-gated Apply changes (sync) with a summary strip and refetch.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServersView from '../../src/views/McpServersView';

const api = vi.hoisted(() => ({
  fetchMcpServers: vi.fn(),
  syncMcpServers: vi.fn(),
  setMcpServerEnabled: vi.fn(),
  deleteMcpServer: vi.fn(),
  fetchMcpServerDetail: vi.fn(),
  // Pulled in via the mounted McpServerForm; unused until the form saves.
  createMcpServer: vi.fn(),
  updateMcpServer: vi.fn(),
  testMcpServer: vi.fn(),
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

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    to,
    params,
    ...rest
  }: {
    children: ReactNode;
    to: string;
    params: Record<string, string>;
  }) => <a href={to.replace('$serverId', params.serverId)} {...rest}>{children}</a>,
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
  api.setMcpServerEnabled.mockResolvedValue({});
  api.deleteMcpServer.mockResolvedValue(undefined);
  api.fetchMcpServerDetail.mockResolvedValue({
    id: 's1',
    name: 'Alpha',
    enabled: true,
    transport: 'stdio',
    command: 'run',
    args: [],
    env_keys: {},
    url: null,
    headers_keys: null,
  });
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
    expect(await screen.findByText(/Add your first server/)).toBeTruthy();
  });

  it('shows an error banner with Retry that re-fetches', async () => {
    api.fetchMcpServers.mockRejectedValueOnce(new Error('offline'));
    render(<McpServersView />);
    expect(await screen.findByText(/load servers/)).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/Add your first server/)).toBeTruthy();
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

  it('links each server name to the tool explorer', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    const link = await screen.findByRole('link', { name: 'Alpha' });
    expect(link.getAttribute('href')).toBe('/mcp/servers/s1');
  });

  it('every non-action cell navigates to the tool explorer', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await screen.findByRole('link', { name: 'Alpha' });
    expect(screen.getByRole('link', { name: 'stdio' }).getAttribute('href')).toBe(
      '/mcp/servers/s1'
    );
    expect(screen.getByRole('link', { name: 'Connected' }).getAttribute('href')).toBe(
      '/mcp/servers/s1'
    );
  });

  it('the Tools button links to the explorer', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    const tools = await screen.findByRole('link', { name: 'View Alpha tools' });
    expect(tools.getAttribute('href')).toBe('/mcp/servers/s1');
    expect(tools.textContent).toBe('Tools');
  });
});

describe('McpServersView CRUD affordances (issue #48)', () => {
  it('owner sees Add server and row actions; member sees none', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    const owner = render(<McpServersView />);
    expect(await screen.findByRole('button', { name: 'Add server' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Edit Alpha' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Delete Alpha' })).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: 'Enable Alpha' })).toBeTruthy();
    owner.unmount();
    authMocks.role = 'member';
    render(<McpServersView />);
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('button', { name: 'Add server' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit Alpha' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Enable Alpha' })).toBeNull();
  });

  it('toggling the row checkbox PATCHes and refetches', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await userEvent.click(
      await screen.findByRole('checkbox', { name: 'Enable Alpha' })
    );
    await waitFor(() =>
      expect(api.setMcpServerEnabled).toHaveBeenCalledWith('s1', false)
    );
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('delete asks for confirmation before removing', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Alpha' }));
    expect(
      await screen.findByText(/will be removed from the fleet/)
    ).toBeTruthy();
    expect(api.deleteMcpServer).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(api.deleteMcpServer).toHaveBeenCalledWith('s1'));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('opening Edit mounts the form on the row', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Alpha' }));
    expect(
      await screen.findByRole('dialog', { name: 'Edit MCP server' })
    ).toBeTruthy();
  });
});
