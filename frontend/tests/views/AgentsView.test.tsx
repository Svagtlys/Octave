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

  it('links the selected agent to its tool availability view', async () => {
    render(<AgentsView />);
    const link = await screen.findByRole('link', { name: 'View tools' });
    expect(link.getAttribute('href')).toBe('/agents/a_1/tools');
  });

  it('save sends only dirty keys', async () => {
    vi.mocked(agentsApi.patchAgent).mockResolvedValue(
      definition({ name: 'Renamed' })
    );
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    const nameInput = (await screen.findByLabelText('Name')) as HTMLInputElement;
    await userEvent.clear(nameInput);
    await userEvent.type(nameInput, 'Renamed');
    await userEvent.click(screen.getByRole('button', { name: /^Save$/ }));
    await waitFor(() => {
      expect(agentsApi.patchAgent).toHaveBeenCalledWith('a_1', { name: 'Renamed' });
    });
  });

  it('invalid capability tag is rejected client-side', async () => {
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    const tagInput = await screen.findByLabelText('Capability tags');
    await userEvent.type(tagInput, 'Bad Tag{Enter}');
    expect(await screen.findByRole('alert')).toBeDefined();
  });

  it('create posts with the first registry tag', async () => {
    vi.mocked(agentsApi.createAgent).mockResolvedValue(
      definition({ id: 'a_new', name: 'Agent 3' })
    );
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /New agent/ }));
    await waitFor(() => {
      expect(agentsApi.createAgent).toHaveBeenCalledWith({
        name: 'Agent 3',
        model_tags: ['quick'],
      });
    });
  });

  it('delete removes the row; built-in delete is disabled', async () => {
    vi.mocked(agentsApi.deleteAgent).mockResolvedValue(undefined);
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    await userEvent.click(await screen.findByRole('button', { name: /^Delete$/ }));
    await waitFor(() => {
      expect(agentsApi.deleteAgent).toHaveBeenCalledWith('a_1');
    });
    expect(screen.queryByRole('button', { name: /Octave/ })).toBeNull();
    // The built-in agent's Delete is disabled.
    await userEvent.click(screen.getByRole('button', { name: /Built-in/ }));
    expect(
      (screen.getByRole('button', { name: /^Delete$/ }) as HTMLButtonElement).disabled
    ).toBe(true);
  });

  it('serving-agent 409 shows the dedicated message', async () => {
    vi.mocked(agentsApi.deleteAgent).mockRejectedValue(new ApiError(409, 'serving'));
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    await userEvent.click(await screen.findByRole('button', { name: /^Delete$/ }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('serving sessions');
  });

  it('members get a read-only editor without Save/Delete/New', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: memberUser,
      status: 'authed',
      login: vi.fn(),
      logout: vi.fn(),
      bootstrap: vi.fn(),
    });
    render(<AgentsView />);
    await userEvent.click(await screen.findByRole('button', { name: /Octave/ }));
    expect(
      await screen.findByText('Agent definitions are editable by the owner only.')
    ).toBeDefined();
    expect(screen.queryByRole('button', { name: /^Save$/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Delete$/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /New agent/ })).toBeNull();
    expect((screen.getByLabelText('Name') as HTMLInputElement).disabled).toBe(true);
  });

  it('list failure shows the error with retry', async () => {
    vi.mocked(agentsApi.listAgents).mockRejectedValue(new ApiError(500, 'boom'));
    render(<AgentsView />);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('500');
  });
});
