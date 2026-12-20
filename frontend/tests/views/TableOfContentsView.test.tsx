import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router';
import { routeTree } from '../../src/router';

const clientMocks = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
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
vi.mock('../../src/lib/api/client', () => clientMocks);

const nbMocks = vi.hoisted(() => ({
  fetchNotebooks: vi.fn(),
  createNotebook: vi.fn(),
  renameNotebook: vi.fn(),
  fetchNotebook: vi.fn(),
  deleteNotebook: vi.fn(),
}));
vi.mock('../../src/lib/api/notebooks', () => nbMocks);

const sessionMocks = vi.hoisted(() => ({
  createSession: vi.fn(),
  updateSession: vi.fn(),
  fetchSessions: vi.fn().mockResolvedValue({ items: [] }),
  fetchLatestMessages: vi.fn(),
  fetchOlderMessages: vi.fn(),
}));
vi.mock('../../src/lib/api/sessions', () => sessionMocks);
vi.mock('../../src/lib/api/stickies', () => ({
  fetchStickies: vi.fn().mockResolvedValue([]),
  createSticky: vi.fn(),
  moveSticky: vi.fn(),
  dismissSticky: vi.fn(),
}));

const page = (id: string, title: string) => ({
  id,
  title,
  pinned: false,
  created_at: '2026-11-20T10:00:00Z',
  last_activity: '2026-11-24T10:00:00Z',
});

const shelves = () => [
  {
    id: 'nb1',
    name: 'Work',
    page_count: 2,
    recent_pages: [page('p1', 'Standup notes'), page('p2', 'Budget')],
  },
  { id: 'nb2', name: 'Garden', page_count: 1, recent_pages: [page('p3', 'Tomatoes')] },
];

const owner = {
  id: 'u1',
  username: 'alice',
  display_name: 'Alice',
  role: 'owner' as const,
};

function renderAt(path = '/') {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(<RouterProvider router={router} />);
}

beforeEach(() => {
  vi.clearAllMocks();
  clientMocks.fetchHealth.mockResolvedValue({ status: 'ok' });
  clientMocks.fetchAuthStatus.mockResolvedValue({ setup_required: false });
  clientMocks.fetchMe.mockResolvedValue(owner);
  nbMocks.fetchNotebooks.mockResolvedValue(shelves());
  nbMocks.renameNotebook.mockResolvedValue(shelves()[0]);
  sessionMocks.updateSession.mockResolvedValue({
    id: 'p1',
    title: 'x',
    notebook_id: 'nb1',
  });
});

describe('ToC housekeeping', () => {
  it('renames a notebook through the ✎ editor', async () => {
    renderAt();
    await userEvent.click(await screen.findByRole('button', { name: 'Rename Work' }));
    const input = await screen.findByLabelText('Notebook name');
    await userEvent.clear(input);
    await userEvent.type(input, 'Work 2027');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));
    await waitFor(() => expect(nbMocks.renameNotebook).toHaveBeenCalledWith('nb1', 'Work 2027'));
    await waitFor(() => expect(nbMocks.fetchNotebooks).toHaveBeenCalledTimes(2));
  });

  it('renames a page through the ⋯ menu', async () => {
    renderAt();
    await userEvent.click(
      await screen.findByRole('button', { name: 'Actions for Standup notes' }),
    );
    await userEvent.click(await screen.findByRole('button', { name: '✎ rename' }));
    const input = await screen.findByLabelText('Page title');
    await userEvent.clear(input);
    await userEvent.type(input, 'Standups Q1');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));
    await waitFor(() =>
      expect(sessionMocks.updateSession).toHaveBeenCalledWith('p1', { title: 'Standups Q1' }),
    );
  });

  it('moves a page to another notebook', async () => {
    renderAt();
    await userEvent.click(
      await screen.findByRole('button', { name: 'Actions for Budget' }),
    );
    await userEvent.click(await screen.findByRole('button', { name: '⇄ move to…' }));
    const select = await screen.findByLabelText('Move page to notebook');
    await userEvent.selectOptions(select, 'nb2');
    await userEvent.click(screen.getByRole('button', { name: 'go' }));
    await waitFor(() =>
      expect(sessionMocks.updateSession).toHaveBeenCalledWith('p2', { notebook_id: 'nb2' }),
    );
  });
});
