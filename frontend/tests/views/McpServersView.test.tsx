// McpServersView (config rows only, ADR 0004): list + config-state pills,
// empty/error states, owner-gated CRUD. Sync/tool-explorer coverage left
// with the deleted in-house fleet client.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServersView from '../../src/views/McpServersView';

const api = vi.hoisted(() => ({
  fetchMcpServers: vi.fn(),
  setMcpServerEnabled: vi.fn(),
  deleteMcpServer: vi.fn(),
  fetchMcpServerDetail: vi.fn(),
  // Pulled in via the mounted McpServerForm; unused until the form saves.
  createMcpServer: vi.fn(),
  updateMcpServer: vi.fn(),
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
  state: 'configured' as const,
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchMcpServers.mockResolvedValue([]);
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
  it('renders rows with transport and config-state pills', async () => {
    api.fetchMcpServers.mockResolvedValue([
      server(),
      server({ id: 's2', name: 'Beta', transport: 'http', state: 'disabled', enabled: false }),
    ]);
    render(<McpServersView />);
    expect(await screen.findByText('Alpha')).toBeTruthy();
    expect(screen.getByText('Beta')).toBeTruthy();
    expect(screen.getByText('Configured')).toBeTruthy();
    expect(screen.getByText('Disabled')).toBeTruthy();
    expect(screen.getByText('stdio')).toBeTruthy();
    expect(screen.getByText('http')).toBeTruthy();
  });

  it('labels the state column as Config state', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    expect(await screen.findByRole('columnheader', { name: 'Config state' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Server' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Transport' })).toBeTruthy();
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
});

describe('McpServersView CRUD affordances', () => {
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
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Enable Alpha' }));
    await waitFor(() => expect(api.setMcpServerEnabled).toHaveBeenCalledWith('s1', false));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('delete asks for confirmation before removing', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Alpha' }));
    expect(await screen.findByText(/will be removed from the saved config/)).toBeTruthy();
    expect(api.deleteMcpServer).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(api.deleteMcpServer).toHaveBeenCalledWith('s1'));
    await waitFor(() => expect(api.fetchMcpServers).toHaveBeenCalledTimes(2));
  });

  it('opening Edit mounts the form on the row', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Alpha' }));
    expect(await screen.findByRole('dialog', { name: 'Edit MCP server' })).toBeTruthy();
  });

  it('no fleet-era affordances remain (sync button, tool links)', async () => {
    api.fetchMcpServers.mockResolvedValue([server()]);
    render(<McpServersView />);
    await screen.findByText('Alpha');
    expect(screen.queryByRole('button', { name: /Apply changes/ })).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
  });
});
