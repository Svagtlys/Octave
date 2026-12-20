// Notebook shell behaviors (replaces the old conversation-panel suite):
// the chat page shows its title + ribbon pin (toggle -> API + event), and
// the ToC / notebook shelves create pages on the right shelf and navigate.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router';
import { routeTree } from '../src/router';

const apiMocks = vi.hoisted(() => ({
  fetchHealth: vi.fn(),
  fetchAuthStatus: vi.fn(),
  fetchMe: vi.fn(),
}));
vi.mock('../src/lib/api/client', () => ({
  ...apiMocks,
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  setUnauthorizedHandler: vi.fn(),
}));
const sessionsMocks = vi.hoisted(() => ({
  fetchSessions: vi.fn(),
  fetchLatestMessages: vi.fn(),
  fetchOlderMessages: vi.fn(),
  createSession: vi.fn(),
  deleteSession: vi.fn(),
  setSessionPinned: vi.fn(),
  setSessionRuntimeHost: vi.fn(),
}));
vi.mock('../src/lib/api/sessions', () => sessionsMocks);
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
vi.mock('../src/lib/api/devices', () => ({ fetchDevices: vi.fn().mockResolvedValue([]) }));
vi.mock('../src/lib/api/useSessionSocket', () => ({
  useSessionSocket: () => ({
    status: 'open',
    sendUserMessage: vi.fn(),
    sendPiAbort: vi.fn(),
    respondPiUi: vi.fn(),
  }),
}));

const page = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  title: `Page ${id}`,
  created_at: '2026-11-20T00:00:00Z',
  last_activity: '2026-11-24T12:00:00Z',
  last_message: 'preview',
  pinned: false,
  notebook_id: 'nb-1',
  ...extra,
});

beforeEach(() => {
  vi.clearAllMocks();
  apiMocks.fetchHealth.mockResolvedValue({ status: 'ok' });
  apiMocks.fetchAuthStatus.mockResolvedValue({ setup_required: false });
  apiMocks.fetchMe.mockResolvedValue({
    id: 'u1',
    username: 'alice',
    display_name: 'Alice',
    role: 'owner',
  });
  stickyMocks.fetchStickies.mockResolvedValue([]);
  sessionsMocks.fetchLatestMessages.mockResolvedValue({
    items: [],
    next_cursor: null,
    prev_cursor: null,
  });
  sessionsMocks.fetchSessions.mockResolvedValue({
    items: [page('b'), page('a')],
    total: 2,
    limit: 100,
    offset: 0,
  });
  notebookMocks.fetchNotebooks.mockResolvedValue([
    {
      id: 'nb-1',
      name: 'Kitchen renovation',
      page_count: 2,
      recent_pages: [
        {
          id: 'b',
          title: 'Page b',
          pinned: false,
          created_at: '2026-11-20T00:00:00Z',
          last_activity: '2026-11-24T12:00:00Z',
        },
      ],
    },
  ]);
  notebookMocks.fetchNotebook.mockResolvedValue({
    id: 'nb-1',
    name: 'Kitchen renovation',
    pages: [
      {
        id: 'b',
        title: 'Page b',
        pinned: false,
        created_at: '2026-11-20T00:00:00Z',
        last_activity: '2026-11-24T12:00:00Z',
      },
      {
        id: 'a',
        title: 'Page a',
        pinned: true,
        created_at: '2026-11-19T00:00:00Z',
        last_activity: '2026-11-23T12:00:00Z',
      },
    ],
  });
});

function renderAt(path: string) {
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  render(<RouterProvider router={router} />);
  return router;
}

describe('notebook page header', () => {
  it('shows the page title and an unpin affordance for unpinned pages', async () => {
    renderAt('/sessions/a');
    expect(await screen.findByText('Page a')).toBeDefined();
    expect(await screen.findByRole('button', { name: '☆ pin page' })).toBeDefined();
  });

  it('pin toggles through the API and fires the rail refresh event', async () => {
    sessionsMocks.setSessionPinned.mockResolvedValue(undefined);
    renderAt('/sessions/a');
    const eventSpy = vi.spyOn(window, 'dispatchEvent');
    await userEvent.click(await screen.findByRole('button', { name: '☆ pin page' }));
    await waitFor(() =>
      expect(sessionsMocks.setSessionPinned).toHaveBeenCalledWith('a', true)
    );
    expect(eventSpy.mock.calls.some(([e]) => (e as Event).type === 'octave:pinned')).toBe(true);
  });

  it('breadcrumb links back to the owning notebook', async () => {
    renderAt('/sessions/a');
    const back = await screen.findByRole('button', { name: '← Kitchen renovation' });
    await userEvent.click(back);
    await waitFor(() => expect(notebookMocks.fetchNotebook).toHaveBeenCalledWith('nb-1'));
  });
});

describe('page creation from the shelves', () => {
  it('the ToC "+" button creates a session on that shelf and opens it', async () => {
    sessionsMocks.createSession.mockResolvedValue(page('new'));
    renderAt('/');
    await userEvent.click(
      await screen.findByRole('button', { name: /new page in kitchen renovation/i })
    );
    await waitFor(() =>
      expect(sessionsMocks.createSession).toHaveBeenCalledWith(undefined, 'nb-1')
    );
    await waitFor(() => expect(sessionsMocks.fetchLatestMessages).toHaveBeenCalledWith('new'));
  });

  it('the notebook ToC lists every page and its new-page button targets the shelf', async () => {
    renderAt('/n/nb-1');
    expect(await screen.findByText('Page a')).toBeDefined();
    expect(await screen.findByText('Page b')).toBeDefined();
    sessionsMocks.createSession.mockResolvedValue(page('new'));
    await userEvent.click(await screen.findByRole('button', { name: '＋ new page' }));
    await waitFor(() =>
      expect(sessionsMocks.createSession).toHaveBeenCalledWith(undefined, 'nb-1')
    );
  });
});
