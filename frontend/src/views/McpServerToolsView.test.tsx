// Explorer tag surfaces (PR #194): badges in rows, registry section gated on
// registered + auth role, per-tool editor wiring. Router/auth/API all mocked.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';

const toolsMocks = vi.hoisted(() => ({
  fetchServerTools: vi.fn(),
  refreshServerTools: vi.fn(),
}));
const tagMocks = vi.hoisted(() => ({
  fetchToolTagDefs: vi.fn(),
  fetchServerToolTags: vi.fn(),
  assignToolTags: vi.fn(),
  createToolTagDef: vi.fn(),
  updateToolTagDescription: vi.fn(),
  deleteToolTagDef: vi.fn(),
  serverIdsFromError: vi.fn(),
}));
const authMocks = vi.hoisted(() => ({ user: { role: 'owner' as 'owner' | 'member' } }));

vi.mock('../lib/api/mcpTools', () => toolsMocks);
vi.mock('../lib/api/mcpTags', () => tagMocks);
vi.mock('../lib/auth/useAuth', () => ({ useAuth: () => ({ user: authMocks.user }) }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}));

import McpServerToolsView from './McpServerToolsView';
import type { McpServerTools } from '../lib/api/mcpTools';

function toolsResponse(over: Partial<McpServerTools> = {}): McpServerTools {
  return {
    server_id: 's1',
    server_name: 'Alpha',
    transport: 'stdio',
    enabled: true,
    state: 'connected',
    registered: true,
    fetched_at: null,
    last_error: null,
    tools: [
      { name: 'deploy', description: 'Deploy things', input_schema: { type: 'object' } },
      { name: 'read', description: null, input_schema: { type: 'object' } },
    ],
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.user = { role: 'owner' };
  toolsMocks.fetchServerTools.mockResolvedValue(toolsResponse());
  tagMocks.fetchToolTagDefs.mockResolvedValue([
    { name: 'ops', description: null },
    { name: 'safe', description: null },
  ]);
  tagMocks.fetchServerToolTags.mockResolvedValue({ server_id: 's1', tags: { deploy: ['ops'] } });
});

describe('McpServerToolsView tags', () => {
  it('renders tag badges in tool list rows', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    // "ops" appears as both the row badge and the detail-pane chip.
    expect(await screen.findAllByText('ops')).toBeTruthy();
  });

  it('registry section hidden when server not registered', async () => {
    toolsMocks.fetchServerTools.mockResolvedValue(
      toolsResponse({ registered: false, tools: [] })
    );
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText(/Server is not running/);
    expect(screen.queryByText('Tag registry')).toBeNull();
  });

  it('registry section present for owners when registered', async () => {
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    expect(screen.getByText('Tag registry')).toBeTruthy();
  });

  it('chip removal sends full-replacement PUT then refetches', async () => {
    tagMocks.assignToolTags.mockResolvedValue({ server_id: 's1', tool_name: 'deploy', tags: [] });
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    await userEvent.click(screen.getByRole('button', { name: 'remove ops from deploy' }));
    await waitFor(() =>
      expect(tagMocks.assignToolTags).toHaveBeenCalledWith('s1', 'deploy', [])
    );
    await waitFor(() => expect(tagMocks.fetchServerToolTags).toHaveBeenCalledTimes(2));
  });

  it('members can read but controls are disabled', async () => {
    authMocks.user = { role: 'member' };
    render(<McpServerToolsView serverId="s1" />);
    await screen.findByText('Alpha');
    const remove = screen.getByRole('button', {
      name: 'remove ops from deploy',
    }) as HTMLButtonElement;
    expect(remove.disabled).toBe(true);
  });
});
