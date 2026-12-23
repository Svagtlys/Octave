import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import StickiesLayer from '../../src/components/layout/StickiesLayer';
import * as stickies from '../../src/lib/api/stickies';

// Non-chat route so the add button renders (it is hidden on /sessions/*).
vi.mock('@tanstack/react-router', () => ({
  useRouterState: (sel: { select: (s: { location: { pathname: string } }) => unknown }) =>
    sel.select({ location: { pathname: '/sessions-list' } }),
}));

vi.mock('../../src/lib/api/stickies', () => ({
  fetchStickies: vi.fn(),
  createSticky: vi.fn(),
  moveSticky: vi.fn(),
  announceStickiesChanged: vi.fn(),
  dismissSticky: vi.fn(),
}));

const sticky = (id: string, body = `note ${id}`) => ({
  id,
  body,
  source: 'You',
  pos_x: 20,
  pos_y: 120,
  created_at: '2026-11-24T12:00:00Z',
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(stickies.fetchStickies).mockResolvedValue([sticky('s1')]);
});

describe('StickiesLayer', () => {
  it('renders the pile from the API', async () => {
    render(<StickiesLayer />);
    expect(await screen.findByText('note s1')).toBeDefined();
    expect(screen.getByText('You')).toBeDefined();
  });

  it('dismiss removes the note and calls the API', async () => {
    vi.mocked(stickies.dismissSticky).mockResolvedValue(undefined);
    render(<StickiesLayer />);
    await screen.findByText('note s1');
    await userEvent.click(screen.getByRole('button', { name: /dismiss note/i }));
    await waitFor(() => expect(stickies.dismissSticky).toHaveBeenCalledWith('s1'));
    expect(screen.queryByText('note s1')).toBeNull();
  });

  it('✎ note adds a sticky through the API', async () => {
    vi.mocked(stickies.createSticky).mockResolvedValue(sticky('s2', 'ask electrician'));
    render(<StickiesLayer />);
    await userEvent.click(await screen.findByRole('button', { name: /new sticky note/i }));
    const input = await screen.findByPlaceholderText(/pin a note/i);
    await userEvent.type(input, 'ask electrician');
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(stickies.createSticky).toHaveBeenCalledWith('ask electrician', 'You'));
    expect(await screen.findByText('ask electrician')).toBeDefined();
  });
});
