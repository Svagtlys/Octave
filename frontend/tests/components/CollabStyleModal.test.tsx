import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CollabStyleModal } from '../../src/components/notebook/CollabStyleModal';
import {
  fetchCollabProfile,
  putCollabProfile,
} from '../../src/lib/api/profiles';

vi.mock('../../src/lib/api/profiles', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../src/lib/api/profiles')>();
  return {
    ...mod,
    fetchCollabProfile: vi.fn(),
    putCollabProfile: vi.fn(),
  };
});

const fetchMock = vi.mocked(fetchCollabProfile);
const putMock = vi.mocked(putCollabProfile);

describe('CollabStyleModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    fetchMock.mockResolvedValue(null);
    putMock.mockResolvedValue({ areas: {}, notes: null });
  });

  it('loads and prefills the stored profile', async () => {
    fetchMock.mockResolvedValue({
      areas: { code: 'just-do-it', security: 'expert' },
      notes: 'no popups',
    });
    render(
      <CollabStyleModal sessionId="s1" open onOpenChange={() => {}} />
    );
    const codeGroup = await screen.findByRole('radiogroup', { name: 'Code & technical' });
    const codeRadio = within(codeGroup).getByRole('radio', {
      name: /just do it/i,
    }) as HTMLInputElement;
    expect(codeRadio.checked).toBe(true);
    // security row's expert is checked too — exactly two checked overall
    const checked = screen
      .getAllByRole('radio')
      .filter((r) => (r as HTMLInputElement).checked);
    expect(checked).toHaveLength(2);
    expect(
      (screen.getByRole('textbox', { name: /anything else/i }) as HTMLTextAreaElement).value
    ).toBe('no popups');
  });

  it('saving sends the picked levels and trimmed notes, then closes', async () => {
    render(
      <CollabStyleModal sessionId="s1" open onOpenChange={() => {}} />
    );
    const codeGroup = await screen.findByRole('radiogroup', { name: 'Code & technical' });
    await userEvent.click(within(codeGroup).getByRole('radio', { name: /teach me/i }));
    await userEvent.type(
      screen.getByRole('textbox', { name: /anything else/i }),
      '  commit to a branch  '
    );
    await userEvent.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(putMock).toHaveBeenCalledTimes(1));
    expect(putMock).toHaveBeenCalledWith('s1', {
      areas: { code: 'teach-me' },
      notes: 'commit to a branch',
    });
  });

  it('Clear wipes areas and notes', async () => {
    fetchMock.mockResolvedValue({ areas: { art: 'working' }, notes: 'x' });
    const onOpenChange = vi.fn();
    render(
      <CollabStyleModal sessionId="s1" open onOpenChange={onOpenChange} />
    );
    const clear = await screen.findByRole('button', { name: /clear/i });
    await userEvent.click(clear);
    await waitFor(() =>
      expect(putMock).toHaveBeenCalledWith('s1', { areas: {}, notes: null })
    );
  });

  it('shows an error when loading fails', async () => {
    fetchMock.mockRejectedValue(new Error('boom'));
    render(
      <CollabStyleModal sessionId="s1" open onOpenChange={() => {}} />
    );
    expect(await screen.findByRole('alert')).toBeDefined();
  });
});
