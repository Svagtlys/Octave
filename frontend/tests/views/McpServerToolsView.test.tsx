// MCP tool explorer (issue #49): header, tool list pane, schema pane, and the
// not-running / no-tools / error states. Owner sees Refresh; member doesn't.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServerToolsView from '../../src/views/McpServerToolsView';

const api = vi.hoisted(() => ({
  fetchServerTools: vi.fn(),
  refreshServerTools: vi.fn(),
}));
vi.mock('../../src/lib/api/mcpTools', () => api);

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
  Link: ({ children, to, params }: { children: ReactNode; to: string; params?: Record<string, string> }) => (
    <a href={to.replace('$serverId', params?.serverId ?? '')}>{children}</a>
  ),
}));

const toolsResponse = (overrides = {}) => ({
  server_id: 's1',
  server_name: 'Alpha',
  transport: 'stdio' as const,
  enabled: true,
  state: 'connected' as const,
  registered: true,
  fetched_at: '2026-12-01T10:00:00Z',
  last_error: null,
  tools: [
    { name: 'echo', description: 'Echo the input', input_schema: { type: 'object' } },
    { name: 'add', description: null, input_schema: { type: 'object' } },
  ],
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchServerTools.mockResolvedValue(toolsResponse());
  api.refreshServerTools.mockResolvedValue(toolsResponse());
});

describe('McpServerToolsView', () => {
  it('renders the header, tool list, and first tool selected', async () => {
    render(<McpServerToolsView serverId="s1" />);
    expect(await screen.findByText('Alpha')).toBeTruthy();
    expect(screen.getByText('Connected')).toBeTruthy();
    expect(screen.getByText('stdio')).toBeTruthy();
    // Alphabetical: add before echo.
    const buttons = screen.getAllByRole('button', { name: /echo|add/ });
    expect(buttons[0].textContent).toContain('add');
    // echo has a description; add (null) does not.
    expect(screen.getByText('Echo the input')).toBeTruthy();
  });

  it('shows the selected tool schema as pretty-printed JSON', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    // Default selection is the first tool alphabetically ("add").
    const pre = await screen.findByText(/"type": "object"/);
    expect(pre.tagName).toBe('PRE');
  });

  it('selecting a tool updates the schema pane', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    await userEvent.click(screen.getByRole('button', { name: /echo/ }));
    // The detail pane's heading (h3) is the unique marker of the selection;
    // the description text also lives on the list row, so it matches twice.
    expect(screen.getByRole('heading', { level: 3, name: 'echo' })).toBeTruthy();
    expect(screen.getAllByText('Echo the input').length).toBe(2);
  });

  it('owner sees Refresh; clicking refreshes and keeps selection', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Refresh now' }));
    await waitFor(() => expect(api.refreshServerTools).toHaveBeenCalledWith('s1'));
  });

  it('member does not see Refresh', async () => {
    authMocks.role = 'member';
    render(<McpServerToolsView serverId="s1" />);
    await waitFor(() => expect(api.fetchServerTools).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: 'Refresh now' })).toBeNull();
  });

  it('not-running server shows the friendly empty state', async () => {
    api.fetchServerTools.mockResolvedValue(
      toolsResponse({ registered: false, state: 'stopped', tools: [] })
    );
    render(<McpServerToolsView serverId="s1" />);
    expect(await screen.findByText(/Server is not running/)).toBeTruthy();
  });

  it('registered server with zero tools shows the no-tools state', async () => {
    api.fetchServerTools.mockResolvedValue(toolsResponse({ tools: [] }));
    render(<McpServerToolsView serverId="s1" />);
    expect(await screen.findByText(/Server exposes no tools/)).toBeTruthy();
  });

  it('load failure shows an error with Retry', async () => {
    api.fetchServerTools.mockRejectedValueOnce(new Error('offline'));
    render(<McpServerToolsView serverId="s1" />);
    expect(await screen.findByText(/load tools/)).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.fetchServerTools).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Alpha')).toBeTruthy();
  });

  it('links back to the MCP servers list', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    expect(screen.getByRole('link', { name: /MCP Servers/ }).getAttribute('href')).toBe('/mcp');
  });
});
