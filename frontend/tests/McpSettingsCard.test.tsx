// MCP global settings card (issue #58): hydration, dirty-gating, save payload,
// 403 handling. Auth is faked via the useAuth mock.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMocks = vi.hoisted(() => ({
  fetchMcpSettings: vi.fn(),
  updateMcpSettings: vi.fn(),
}));
vi.mock('../src/lib/api/mcpSettings', () => apiMocks);

const authMock = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock('../src/lib/auth/useAuth', () => authMock);

import McpSettingsCard from '../src/views/McpSettingsCard';

const CONFIG = {
  source: 'env' as const,
  default_transport: 'stdio' as const,
  request_timeout_seconds: 30,
  initialize_timeout_seconds: 30,
  restart_base_delay_seconds: 1,
  restart_max_delay_seconds: 60,
  restart_max_attempts: 5,
};

beforeEach(() => {
  vi.clearAllMocks();
  authMock.useAuth.mockReturnValue({ user: { role: 'owner' } });
  apiMocks.fetchMcpSettings.mockResolvedValue(CONFIG);
});

it('hydrates fields from GET', async () => {
  render(<McpSettingsCard />);
  const req = (await screen.findByLabelText(/Request timeout/i)) as HTMLInputElement;
  await waitFor(() => expect(req.value).toBe('30'));
});

it('Save is disabled until dirty, then PUTs the full payload', async () => {
  apiMocks.updateMcpSettings.mockResolvedValue(CONFIG);
  render(<McpSettingsCard />);
  const save = (await screen.findByRole('button', {
    name: /^save/i,
  })) as HTMLButtonElement;
  await waitFor(() => expect(save.disabled).toBe(true));
  const attempts = (await screen.findByLabelText(/Max attempts/i)) as HTMLInputElement;
  await userEvent.clear(attempts);
  await userEvent.type(attempts, '8');
  await waitFor(() => expect(save.disabled).toBe(false));
  await userEvent.click(save);
  await waitFor(() =>
    expect(apiMocks.updateMcpSettings).toHaveBeenCalledWith(
      expect.objectContaining({ restart_max_attempts: 8 }),
    ),
  );
});

it('member sees owner-required and Save is disabled', async () => {
  authMock.useAuth.mockReturnValue({ user: { role: 'member' } });
  render(<McpSettingsCard />);
  const save = (await screen.findByRole('button', {
    name: /^save/i,
  })) as HTMLButtonElement;
  expect(await screen.findByText(/owner privileges required/i)).toBeTruthy();
  expect(save.disabled).toBe(true);
});
