import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AgentsView from '../../src/views/AgentsView';
import * as agentsApi from '../../src/lib/api/agents';
import * as modelTagsApi from '../../src/lib/api/modelTags';
import { ApiError } from '../../src/lib/api/client';
import { useAuth } from '../../src/lib/auth/useAuth';

vi.mock('../../src/lib/api/agents');
vi.mock('../../src/lib/api/modelTags');
vi.mock('../../src/lib/auth/useAuth');

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    to,
    params,
  }: {
    children: ReactNode;
    to: string;
    params?: Record<string, string>;
  }) => <a href={to.replace('$agentId', params?.agentId ?? '')}>{children}</a>,
}));

const ownerUser = {
  id: 'u1',
  username: 'alice',
  display_name: 'Alice',
  role: 'owner' as const,
};
const memberUser = {
  id: 'u2',
  username: 'bob',
  display_name: 'Bob',
  role: 'member' as const,
};

const definition = (
  overrides: Partial<agentsApi.AgentDefinition> = {}
): agentsApi.AgentDefinition => ({
  id: 'a_1',
  name: 'Octave',
  status: 'active',
  model_binding: { kind: 'tag', tags: ['quick'] },
  assignments: {
    prompt: 'You are helpful.',
    skills: [],
    preference_tags: [],
    tags: ['coding'],
    preference_names: [],
    token_budget: null,
    tools_default_searchable: false,
  },
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(useAuth).mockReturnValue({
    user: ownerUser,
    status: 'authed',
    login: vi.fn(),
    logout: vi.fn(),
    bootstrap: vi.fn(),
  });
  vi.mocked(agentsApi.listAgents).mockResolvedValue([
    definition(),
    definition({
      id: 'octave-default',
      name: 'Built-in',
      model_binding: { kind: 'explicit', adapter: 'openai', model: 'gpt' },
    }),
  ]);
  vi.mocked(modelTagsApi.fetchTagRegistry).mockResolvedValue({
    tags: [
      { name: 'quick', description: null },
      { name: 'deep', description: 'Think hard' },
    ],
    assignments: { 'llama-3b': ['quick', 'deep'], 'small-net': ['quick'] },
    config_saved: true,
  });
});

describe('AgentsView (management page, issue #187)', () => {
  it('lists definitions with model-tag and built-in markers', async () => {
    render(<AgentsView />);
    expect(await screen.findByText('Octave')).toBeDefined();
    expect(screen.getByText('Built-in')).toBeDefined();
    expect(screen.getByText('built-in')).toBeDefined();
    expect(screen.getAllByText('quick').length).toBeGreaterThan(0);
    expect(screen.getByText('unbound')).toBeDefined();
  });

  it('selecting a row prefills the editor', async () => {
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    const nameInput = (await screen.findByLabelText('Name')) as HTMLInputElement;
    expect(nameInput.value).toBe('Octave');
    const prompt = (await screen.findByLabelText('System prompt')) as HTMLTextAreaElement;
    expect(prompt.value).toBe('You are helpful.');
  });

});
