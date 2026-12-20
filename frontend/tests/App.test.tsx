import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router';
import { routeTree } from '../src/router';
import { fetchHealth, fetchAuthStatus, fetchMe } from '../src/lib/api/client';

// Full-tree renders mount Sidebar -> HealthStatus and the AuthProvider
// probe; keep tests hermetic and default to an authed owner so the shell
// routes render.
const apiMocks = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  fetchHealth: vi.fn(),
  fetchAuthStatus: vi.fn(),
  fetchMe: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  bootstrap: vi.fn(),
  setUnauthorizedHandler: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => apiMocks);
// The /sessions hub mounts ConversationList -> useConversations; keep the
// list hermetic with a fixed one-row page.
const sessionsMocks = vi.hoisted(() => ({
  fetchSessions: vi.fn(),
  fetchLatestMessages: vi.fn(),
  fetchOlderMessages: vi.fn(),
  createSession: vi.fn(),
  deleteSession: vi.fn(),
}));
vi.mock('../src/lib/api/sessions', () => sessionsMocks);
// The ToC mounts the notebook shelf + the Now pile; keep both hermetic.
const notebookMocks = vi.hoisted(() => ({
  fetchNotebooks: vi.fn(),
  createNotebook: vi.fn(),
  renameNotebook: vi.fn(),
  fetchNotebook: vi.fn(),
  deleteNotebook: vi.fn(),
}));
vi.mock('../src/lib/api/notebooks', () => notebookMocks);
const stickyMocks = vi.hoisted(() => ({
  fetchStickies: vi.fn(),
  createSticky: vi.fn(),
  moveSticky: vi.fn(),
  dismissSticky: vi.fn(),
}));
vi.mock('../src/lib/api/stickies', () => stickyMocks);
vi.mocked(stickyMocks.fetchStickies).mockResolvedValue([]);
vi.mocked(notebookMocks.fetchNotebooks).mockResolvedValue([
  {
    id: 'nb-1',
    name: 'Kitchen renovation',
    page_count: 1,
    recent_pages: [
      {
        id: 'hub-1',
        title: 'Hub conversation',
        pinned: false,
        created_at: '2026-11-20T00:00:00Z',
        last_activity: '2026-11-24T12:00:00Z',
      },
    ],
  },
]);
// The /agents result viewer mounts AgentsView -> useSessionSummaries; keep
// the list hermetic with an empty page.
const summariesMocks = vi.hoisted(() => ({
  fetchSessionSummaries: vi.fn(),
  fetchSessionSummaryDetail: vi.fn(),
  refreshSessionSummary: vi.fn(),
}));
vi.mock('../src/lib/api/summaries', () => summariesMocks);
// The /settings route mounts SettingsView -> inferenceSettings API; keep it
// hermetic with a fixed env-source config.
const inferenceSettingsMocks = vi.hoisted(() => ({
  fetchInferenceSettings: vi.fn(),
  fetchInferenceAdapters: vi.fn(),
  fetchInferenceModels: vi.fn(),
  updateInferenceSettings: vi.fn(),
}));
vi.mock('../src/lib/api/inferenceSettings', () => inferenceSettingsMocks);
// The /mcp route mounts McpServersView -> mcpServers API; keep it hermetic
// with an empty fleet.
const mcpServersMocks = vi.hoisted(() => ({
  fetchMcpServers: vi.fn(),
  syncMcpServers: vi.fn(),
}));
vi.mock('../src/lib/api/mcpServers', () => mcpServersMocks);
vi.mocked(mcpServersMocks.fetchMcpServers).mockResolvedValue([]);
vi.mocked(inferenceSettingsMocks.fetchInferenceSettings).mockResolvedValue({
  source: 'env',
  adapter: 'openai',
  base_url: 'http://localhost:11434/v1',
  default_model: null,
  api_key_set: false,
});
vi.mocked(inferenceSettingsMocks.fetchInferenceAdapters).mockResolvedValue(['openai']);
vi.mocked(summariesMocks.fetchSessionSummaries).mockResolvedValue({
  items: [],
  total: 0,
  limit: 20,
  offset: 0,
});
vi.mocked(sessionsMocks.fetchSessions).mockResolvedValue({
  items: [
    {
      id: 'hub-1',
      title: 'Hub conversation',
      created_at: '2026-11-20T00:00:00Z',
      last_activity: '2026-11-24T12:00:00Z',
      last_message: 'hello',
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
});
vi.mocked(fetchHealth).mockResolvedValue({ status: 'ok' });
vi.mocked(fetchAuthStatus).mockResolvedValue({ setup_required: false });
vi.mocked(fetchMe).mockResolvedValue({
  id: 'u1',
  username: 'alice',
  display_name: 'Alice',
  role: 'owner',
});

function renderAt(path: string) {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(<RouterProvider router={router} />);
}

describe('App routing', () => {
  it('renders the table of contents at / (notebooks + recent pages)', async () => {
    renderAt('/');
    expect(await screen.findByText('Kitchen renovation')).toBeDefined();
    // Prefix match: the page row starts with the title; the ⋯ actions
    // button ("Actions for …") must not collide.
    expect(
      await screen.findByRole('button', { name: /^Hub conversation/ })
    ).toBeDefined();
    expect(await screen.findByText('Appendix')).toBeDefined();
  });

  it('renders the Vault placeholder at /vault', async () => {
    renderAt('/vault');
    expect(await screen.findByRole('heading', { level: 2, name: 'Vault' })).toBeDefined();
  });

  it('renders the MCP server list view at /mcp', async () => {
    renderAt('/mcp');
    // TopBar renders the route title (h1); the view fetches the fleet.
    expect(await screen.findByRole('heading', { level: 1, name: 'MCP Servers' })).toBeDefined();
    expect(mcpServersMocks.fetchMcpServers).toHaveBeenCalled();
  });

  it('renders the Agents result viewer at /agents', async () => {
    renderAt('/agents');
    expect(await screen.findByRole('heading', { level: 2, name: 'Agents' })).toBeDefined();
    expect(
      screen.queryByText('Agent dashboard and result viewer land in the Agent Manager UI issues.')
    ).toBeNull();
  });

  it('renders the inference engine settings panel at /settings', async () => {
    renderAt('/settings');
    expect(await screen.findByText('Inference Engine')).toBeDefined();
    expect(await screen.findByLabelText('Endpoint URL')).toBeDefined();
  });

  it('redirects the retired /sessions hub to the ToC', async () => {
    renderAt('/sessions');
    expect(await screen.findByText('Kitchen renovation')).toBeDefined();
  });

  it('renders a Not Found view for unknown routes', async () => {
    renderAt('/nope');
    expect(await screen.findByRole('heading', { level: 2, name: 'Not Found' })).toBeDefined();
  });

  it('shows the paper shell (skip link) on every route', async () => {
    renderAt('/agents');
    expect(
      await screen.findByRole('link', { name: /skip to main content/i })
    ).toBeDefined();
  });

  it('provides a skip link targeting the main content', async () => {
    renderAt('/');
    const skip = await screen.findByRole('link', { name: /skip to main content/i });
    expect(skip.getAttribute('href')).toBe('#main-content');
    expect(document.getElementById('main-content')).not.toBeNull();
  });
});
