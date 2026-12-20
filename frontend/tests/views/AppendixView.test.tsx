import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router';
import { routeTree } from '../../src/router';

const clientMocks = vi.hoisted(() => ({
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
vi.mock('../../src/lib/api/client', () => clientMocks);

const userMocks = vi.hoisted(() => ({
  fetchUsers: vi.fn(),
  createUser: vi.fn(),
  setUserStatus: vi.fn(),
}));
vi.mock('../../src/lib/api/users', () => userMocks);
vi.mock('../../src/lib/api/stickies', () => ({
  fetchStickies: vi.fn().mockResolvedValue([]),
  createSticky: vi.fn(),
  moveSticky: vi.fn(),
  dismissSticky: vi.fn(),
}));
vi.mock('../../src/lib/api/notebooks', () => ({
  fetchNotebooks: vi.fn().mockResolvedValue([]),
  createNotebook: vi.fn(),
  renameNotebook: vi.fn(),
  fetchNotebook: vi.fn(),
  deleteNotebook: vi.fn(),
}));

const owner = {
  id: 'u1',
  username: 'alice',
  display_name: 'Alice',
  role: 'owner' as const,
};
const bob = {
  id: 'u2',
  username: 'bob',
  display_name: 'Bob',
  role: 'member' as const,
  status: 'active' as const,
};

function renderAt(path = '/apx') {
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
  userMocks.fetchUsers.mockResolvedValue([
    { ...owner, status: 'active' },
    bob,
  ]);
});

describe('Appendix household (owner)', () => {
  it('lists members with roles and a deactivate control for members', async () => {
    renderAt();
    expect(await screen.findByText('Appendix')).toBeDefined();
    expect(await screen.findByText('Bob')).toBeDefined();
    // Exactly one deactivate control — Bob's; the owner never gets one.
    expect(screen.getAllByRole('button', { name: 'deactivate' })).toHaveLength(1);
  });

  it('deactivating a member calls the API and refetches', async () => {
    userMocks.setUserStatus.mockResolvedValue({ ...bob, status: 'deactivated' });
    renderAt();
    await userEvent.click(await screen.findByRole('button', { name: 'deactivate' }));
    await waitFor(() =>
      expect(userMocks.setUserStatus).toHaveBeenCalledWith('u2', 'deactivated')
    );
    await waitFor(() => expect(userMocks.fetchUsers).toHaveBeenCalledTimes(2));
  });

  it('add member posts the form fields', async () => {
    userMocks.createUser.mockResolvedValue({
      id: 'u3',
      username: 'carol',
      display_name: 'Carol',
      role: 'member',
      status: 'active',
    });
    renderAt();
    await userEvent.click(await screen.findByRole('button', { name: '＋ add member' }));
    await userEvent.type(screen.getByPlaceholderText(/username/), 'carol');
    await userEvent.type(screen.getByPlaceholderText(/display name/), 'Carol');
    await userEvent.type(screen.getByPlaceholderText(/initial password/), 'pw-init');
    await userEvent.click(screen.getByRole('button', { name: 'Add member' }));
    await waitFor(() =>
      expect(userMocks.createUser).toHaveBeenCalledWith({
        username: 'carol',
        display_name: 'Carol',
        password: 'pw-init',
      })
    );
  });
});
