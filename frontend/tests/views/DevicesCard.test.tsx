// DevicesCard (Phase 6a): pairing-code flow, device list with online
// state, owner-only assign/forget. The card polls; tests control ticks.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DevicesCard from '../../src/views/DevicesCard';

const api = vi.hoisted(() => ({
  fetchDevices: vi.fn(),
  mintPairCode: vi.fn(),
  assignDevice: vi.fn(),
  deleteDevice: vi.fn(),
  fetchMe: vi.fn(),
  get: vi.fn(),
}));

vi.mock('../../src/lib/api/devices', () => api);
vi.mock('../../src/lib/api/client', () => ({
  fetchMe: api.fetchMe,
  get: api.get,
  ApiError: class ApiError extends Error {},
}));

const owner = { id: 'u1', username: 'alice', display_name: 'Alice', role: 'owner' as const };
const member = { id: 'u2', username: 'bob', display_name: 'Bob', role: 'member' as const };

const device = {
  id: 'd1',
  name: 'laptop',
  enabled: true,
  user_id: null,
  last_seen_at: new Date().toISOString(),
  online: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchDevices.mockResolvedValue([device]);
  api.mintPairCode.mockResolvedValue({
    code: 'ABCD-1234',
    expires_at: new Date(Date.now() + 900_000).toISOString(),
    pair_command:
      'curl -fsSL https://octave.local/api/devices/host.mjs -o octave-pi-host.mjs && node octave-pi-host.mjs pair https://octave.local --code ABCD-1234',
    host_script_url: 'https://octave.local/api/devices/host.mjs',
    binaries: [
      {
        name: 'octave-pi-host-linux-x64',
        label: 'Linux (64-bit)',
        url: '/api/devices/host-bin/octave-pi-host-linux-x64',
        size_label: '97 MB',
      },
    ],
    pi_download_url: 'https://pi.dev/download',
  });
  api.assignDevice.mockResolvedValue(undefined);
  api.deleteDevice.mockResolvedValue(undefined);
  api.fetchMe.mockResolvedValue(owner);
  api.get.mockResolvedValue([owner, member]);
  vi.spyOn(window, 'confirm').mockReturnValue(true);
});

describe('DevicesCard', () => {
  it('lists devices with online state and owners get controls', async () => {
    render(<DevicesCard />);
    await waitFor(() => screen.getByText('laptop'));
    expect(screen.getByText('online')).toBeTruthy();
    expect(screen.getByRole('button', { name: /pair a new device/i })).toBeTruthy();
  });

  it('mints a pairing code and shows the copy-paste command', async () => {
    render(<DevicesCard />);
    await waitFor(() => screen.getByText('laptop'));
    await userEvent.click(screen.getByRole('button', { name: /pair a new device/i }));
    await waitFor(() =>
      screen.getByText(/curl -fsSL .*host\.mjs.* --code ABCD-1234/),
    );
    // Standalone build card: file identity + the chmod step. A Linux
    // download has no extension and no execute bit, so the file manager
    // and the shell both call it "unknown" until it is made runnable.
    expect(screen.getByText('Linux (64-bit)')).toBeTruthy();
    expect(screen.getByText('97 MB')).toBeTruthy();
    // Full pipeline: chmod (execute bit does not survive download) -> pair
    // on the browser's own origin -> run. The pairing UI must hand over the
    // whole line, not just the chmod step.
    expect(
      screen.getByText(
        /chmod \+x \.\/octave-pi-host-linux-x64 && \.\/octave-pi-host-linux-x64 pair \S+ --code ABCD-1234 && \.\/octave-pi-host-linux-x64 run/,
      ),
    ).toBeTruthy();
    const download = screen.getByRole('link', { name: /Linux/ });
    expect(download.getAttribute('href')).toBe('/api/devices/host-bin/octave-pi-host-linux-x64');
    expect(download.hasAttribute('download')).toBe(true);
    expect(api.mintPairCode).toHaveBeenCalledTimes(1);
  });

  it('assign passes the chosen user id', async () => {
    render(<DevicesCard />);
    await waitFor(() => screen.getByText('laptop'));
    // Radix Select: open the trigger, pick the option (no native select).
    await userEvent.click(screen.getByRole('combobox'));
    await userEvent.click(await screen.findByRole('option', { name: 'Bob' }));
    await waitFor(() => expect(api.assignDevice).toHaveBeenCalledWith('d1', 'u2'));
  });

  it('forget deletes after confirm', async () => {
    render(<DevicesCard />);
    await waitFor(() => screen.getByText('laptop'));
    await userEvent.click(screen.getByRole('button', { name: /forget/i }));
    await waitFor(() => expect(api.deleteDevice).toHaveBeenCalledWith('d1'));
  });

  it('members see the list but no pairing or assignment controls', async () => {
    api.fetchMe.mockResolvedValue(member);
    render(<DevicesCard />);
    await waitFor(() => screen.getByText('laptop'));
    expect(screen.queryByRole('button', { name: /pair a new device/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /forget/i })).toBeNull();
    expect(screen.getByText(/ask the owner/i)).toBeTruthy();
  });
});
