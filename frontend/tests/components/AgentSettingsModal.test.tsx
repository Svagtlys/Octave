// AgentSettingsModal (issue #184): tag chips, searchable-flag, budget, prompt.
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AgentSettingsModal } from '../../src/components/chat/AgentSettingsModal';
import type { SessionAgent } from '../../src/lib/api/agents';

const AGENT: SessionAgent = {
  instance_id: 'i1',
  agent_id: 'a1',
  agent_name: 'Octave',
  definition_status: 'active',
  instance_status: 'idle',
  assignments: {
    prompt: 'Be helpful',
    skills: [],
    preference_tags: [],
    tags: ['coding'],
    preference_names: [],
    token_budget: 2000,
    tools_default_searchable: false,
  },
};

function renderModal(overrides: Partial<Parameters<typeof AgentSettingsModal>[0]> = {}) {
  const onSave = vi.fn().mockResolvedValue(undefined);
  const onClose = vi.fn();
  render(
    <AgentSettingsModal agent={AGENT} onSave={onSave} onClose={onClose} {...overrides} />,
  );
  return { onSave, onClose };
}

describe('AgentSettingsModal', () => {
  it('prefills all four fields from the agent', () => {
    renderModal();
    expect(screen.getByText('coding')).toBeTruthy();
    expect((screen.getByLabelText('Token budget') as HTMLInputElement).value).toBe('2000');
    expect(screen.getByDisplayValue('Be helpful')).toBeTruthy();
    expect(
      (screen.getByLabelText(/Hide untagged tools/) as HTMLElement).getAttribute(
        'aria-checked',
      ),
    ).toBe('false');
  });

  it('adds a tag chip on Enter and removes it on click', async () => {
    renderModal();
    const input = screen.getByLabelText(/Capability tags/);
    await userEvent.type(input, 'thinking{Enter}');
    expect(screen.getByText('thinking')).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Remove thinking' }));
    expect(screen.queryByText('thinking')).toBeNull();
  });

  it('rejects an invalid tag inline and does not add it', async () => {
    renderModal();
    const input = screen.getByLabelText(/Capability tags/);
    await userEvent.type(input, 'Bad Tag{Enter}');
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.queryByText('Bad Tag')).toBeNull();
  });

  it('saves only changed keys; toggling the flag sends it', async () => {
    const { onSave } = renderModal();
    await userEvent.click(screen.getByLabelText(/Hide untagged tools/));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave.mock.calls[0][0]).toEqual({ tools_default_searchable: true });
  });

  it('clearing the prompt sends explicit null', async () => {
    const { onSave } = renderModal();
    const prompt = screen.getByRole('textbox', { name: /System prompt/ });
    await userEvent.clear(prompt);
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSave.mock.calls[0][0]).toEqual({ prompt: null });
  });

  it('empty budget sends explicit null', async () => {
    const { onSave } = renderModal();
    await userEvent.clear(screen.getByLabelText('Token budget'));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSave.mock.calls[0][0]).toEqual({ token_budget: null });
  });

  it('surfaces save errors and stays open', async () => {
    const onSave = vi.fn().mockRejectedValue(new Error('boom'));
    render(<AgentSettingsModal agent={AGENT} onSave={onSave} onClose={vi.fn()} />);
    await userEvent.click(screen.getByLabelText(/Hide untagged tools/));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toBeTruthy();
  });
});
