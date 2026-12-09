// Agent tool availability page (issue #185): tier grid grouped by server,
// counts + flag badge, tag chips, disconnected footnote, explorer links, and
// the loading/error/fleet-empty states.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen } from '@testing-library/react';
import { ApiError } from '../../src/lib/api/client';
import AgentToolAvailabilityView from '../../src/views/AgentToolAvailabilityView';

const api = vi.hoisted(() => ({
  fetchAgentToolAvailability: vi.fn(),
}));
vi.mock('../../src/lib/api/agents', () => api);

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    to,
    params,
  }: {
    children: ReactNode;
    to: string;
    params?: Record<string, string>;
  }) => (
    <a
      href={to
        .replace('$serverId', params?.serverId ?? '')
        .replace('$agentId', params?.agentId ?? '')}
    >
      {children}
    </a>
  ),
}));

const availability = (overrides = {}) => ({
  agent_id: 'a_1',
  agent_name: 'Octave',
  agent_tags: ['coding'],
  tools_default_searchable: false,
  counts: { injected: 2, searchable: 1 },
  servers: [
    {
      server_id: 's1',
      server_name: 'Alpha',
      state: 'connected' as const,
      tools: [
        { name: 'edit', description: 'Edit files', tags: ['coding'], tier: 'injected' as const },
        { name: 'read', description: null, tags: [], tier: 'injected' as const },
        { name: 'deploy', description: null, tags: ['ops'], tier: 'searchable' as const },
      ],
    },
  ],
  disconnected_servers: [] as string[],
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchAgentToolAvailability.mockResolvedValue(availability());
});

describe('AgentToolAvailabilityView', () => {
  it('renders agent name, flag-off header, and counts line', async () => {
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(await screen.findByText('Octave')).toBeTruthy();
    expect(screen.getByText('2 injected · 1 searchable')).toBeTruthy();
    expect(screen.queryByText('untagged tools hidden by default')).toBeNull();
  });

  it('shows the flag badge when tools_default_searchable is on', async () => {
    api.fetchAgentToolAvailability.mockResolvedValue(
      availability({ tools_default_searchable: true })
    );
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(await screen.findByText('untagged tools hidden by default')).toBeTruthy();
  });

  it('renders server sections with tier badges and tag chips', async () => {
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(await screen.findByText('Alpha')).toBeTruthy();
    expect(screen.getByText('Connected')).toBeTruthy();
    expect(screen.getAllByText('Injected')).toHaveLength(2);
    expect(screen.getAllByText('Searchable')).toHaveLength(1);
    // 'coding' renders twice: the agent's header chip and the edit tool's chip.
    expect(screen.getAllByText('coding')).toHaveLength(2);
    expect(screen.getByText('ops')).toBeTruthy();
    expect(screen.getByText('Edit files')).toBeTruthy();
  });

  it('links each tool to the per-server explorer', async () => {
    render(<AgentToolAvailabilityView agentId="a_1" />);
    const link = await screen.findByRole('link', { name: /edit/ });
    expect(link.getAttribute('href')).toBe('/mcp/servers/s1');
  });

  it('footnotes disconnected servers', async () => {
    api.fetchAgentToolAvailability.mockResolvedValue(
      availability({ disconnected_servers: ['Beta', 'Gamma'] })
    );
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(
      await screen.findByText('2 servers not connected — their tools appear once running.')
    ).toBeTruthy();
  });

  it('fleet-empty state', async () => {
    api.fetchAgentToolAvailability.mockResolvedValue(
      availability({ servers: [], counts: { injected: 0, searchable: 0 } })
    );
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(await screen.findByText('No MCP tools discovered yet.')).toBeTruthy();
  });

  it('error state with retry', async () => {
    api.fetchAgentToolAvailability.mockRejectedValue(new ApiError(500, 'boom'));
    render(<AgentToolAvailabilityView agentId="a_1" />);
    expect(await screen.findByText("Couldn't load agent tools (500).")).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy();
  });
});
