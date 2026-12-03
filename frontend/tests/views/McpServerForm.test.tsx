// McpServerForm (issue #48): create/edit modal with keep-semantics
// serialization, transport switch, and the ephemeral Test button.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import McpServerForm from '../../src/views/McpServerForm';
import { ApiError } from '../../src/lib/api/client';

const api = vi.hoisted(() => ({
  fetchMcpServerDetail: vi.fn(),
  createMcpServer: vi.fn(),
  updateMcpServer: vi.fn(),
  testMcpServer: vi.fn(),
}));
vi.mock('../../src/lib/api/mcpServers', () => api);

const settingsApi = vi.hoisted(() => ({ fetchMcpSettings: vi.fn() }));
vi.mock('../../src/lib/api/mcpSettings', () => settingsApi);

const detail = {
  id: 's1',
  name: 'Alpha',
  enabled: true,
  transport: 'stdio' as const,
  command: 'run',
  args: ['--x'],
  env_keys: { TOKEN: null },
  url: null,
  headers_keys: null,
};

function renderForm(serverId: string | null = null) {
  const onSaved = vi.fn();
  const onOpenChange = vi.fn();
  render(
    <McpServerForm
      open
      serverId={serverId}
      onOpenChange={onOpenChange}
      onSaved={onSaved}
    />
  );
  return { onSaved, onOpenChange };
}

const globalConfig = {
  source: 'db' as const,
  default_transport: 'stdio' as const,
  request_timeout_seconds: 30,
  initialize_timeout_seconds: 30,
  restart_base_delay_seconds: 1,
  restart_max_delay_seconds: 60,
  restart_max_attempts: 5,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchMcpServerDetail.mockResolvedValue(detail);
  api.createMcpServer.mockResolvedValue(detail);
  api.updateMcpServer.mockResolvedValue(detail);
  api.testMcpServer.mockResolvedValue({ ok: true, tool_count: 4, error: null });
  settingsApi.fetchMcpSettings.mockResolvedValue(globalConfig);
});

const saveDisabled = () =>
  (screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled;

describe('McpServerForm create', () => {
  it('renders blank fields and disabled Save until dirty', async () => {
    renderForm(null);
    await screen.findByRole('button', { name: 'Save' });
    expect(saveDisabled()).toBe(true);
    await userEvent.type(screen.getByLabelText('Name'), 'Beta');
    expect(saveDisabled()).toBe(false);
  });

  it('validates required command before saving', async () => {
    renderForm(null);
    await userEvent.type(screen.getByLabelText('Name'), 'Beta');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Command is required.')).toBeTruthy();
    expect(api.createMcpServer).not.toHaveBeenCalled();
  });

  it('creates with stdio fields and calls onSaved', async () => {
    const { onSaved } = renderForm(null);
    await userEvent.type(screen.getByLabelText('Name'), 'Beta');
    await userEvent.type(screen.getByLabelText('Command'), 'serve');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.createMcpServer).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Beta',
          command: 'serve',
          transport: 'stdio',
        })
      )
    );
    expect(onSaved).toHaveBeenCalled();
  });

  it('surfaces 409 as a name error', async () => {
    api.createMcpServer.mockRejectedValue(new ApiError(409, 'taken'));
    renderForm(null);
    await userEvent.type(screen.getByLabelText('Name'), 'Dup');
    await userEvent.type(screen.getByLabelText('Command'), 'c');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(
      await screen.findByText('That name is already in use.')
    ).toBeTruthy();
  });
});

describe('McpServerForm edit', () => {
  it('hydrates from the detail fetch', async () => {
    renderForm('s1');
    expect(await screen.findByDisplayValue('Alpha')).toBeTruthy();
    expect(screen.getByDisplayValue('run')).toBeTruthy();
    expect(screen.getByDisplayValue('TOKEN')).toBeTruthy();
    expect(saveDisabled()).toBe(true);
  });

  it('blank kept-secret serializes as null', async () => {
    renderForm('s1');
    await screen.findByDisplayValue('Alpha');
    await userEvent.click(screen.getByRole('button', { name: 'Add row' }));
    await userEvent.type(
      screen.getByLabelText('Environment variable 2 name'),
      'NEW'
    );
    await userEvent.type(
      screen.getByLabelText('Environment variable 2 value'),
      'v'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateMcpServer).toHaveBeenCalledWith('s1', {
        name: 'Alpha',
        enabled: true,
        transport: 'stdio',
        command: 'run',
        args: ['--x'],
        env: { TOKEN: null, NEW: 'v' },
      })
    );
  });

  it('removing a stored row drops the key (delete semantics)', async () => {
    renderForm('s1');
    await screen.findByDisplayValue('TOKEN');
    await userEvent.click(screen.getByRole('button', { name: 'Remove TOKEN' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.updateMcpServer).toHaveBeenCalledWith(
        's1',
        expect.objectContaining({ env: {} })
      )
    );
  });

  it('a new row with blank value blocks save', async () => {
    renderForm('s1');
    await screen.findByDisplayValue('Alpha');
    await userEvent.click(screen.getByRole('button', { name: 'Add row' }));
    await userEvent.type(
      screen.getByLabelText('Environment variable 2 name'),
      'BAD'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(
      await screen.findByText('New env rows need a value (blank means keep).')
    ).toBeTruthy();
    expect(api.updateMcpServer).not.toHaveBeenCalled();
  });

  it('Test sends server_id and renders the result line', async () => {
    renderForm('s1');
    await screen.findByDisplayValue('Alpha');
    await userEvent.click(
      screen.getByRole('button', { name: 'Test connection' })
    );
    await waitFor(() =>
      expect(api.testMcpServer).toHaveBeenCalledWith(
        expect.objectContaining({ server_id: 's1' })
      )
    );
    expect(
      await screen.findByText('Connection OK — 4 tools discovered')
    ).toBeTruthy();
  });

  it('switching transport swaps the field set', async () => {
    renderForm('s1');
    await screen.findByDisplayValue('run');
    await userEvent.click(screen.getByRole('combobox'));
    await userEvent.click(await screen.findByRole('option', { name: /http/ }));
    expect(screen.getByLabelText('URL')).toBeTruthy();
    expect(screen.queryByLabelText('Command')).toBeNull();
  });
});

describe('create transport preselect (#58)', () => {
  it('preselects the saved default transport in create mode', async () => {
    settingsApi.fetchMcpSettings.mockResolvedValue({
      ...globalConfig,
      default_transport: 'http',
    });
    renderForm(null);
    // The URL field only renders when transport === 'http'.
    await waitFor(() => expect(screen.getByLabelText('URL')).toBeTruthy());
    // Pre-seeding must not make the form dirty (Save stays disabled).
    expect(saveDisabled()).toBe(true);
  });

  it('edit mode keeps the server transport over the saved default', async () => {
    settingsApi.fetchMcpSettings.mockResolvedValue({
      ...globalConfig,
      default_transport: 'http',
    });
    renderForm('s1'); // detail.transport = stdio
    await screen.findByDisplayValue('run');
    expect(screen.getByLabelText('Command')).toBeTruthy();
    expect(screen.queryByLabelText('URL')).toBeNull();
  });

  it('falls back to stdio when the settings fetch fails', async () => {
    settingsApi.fetchMcpSettings.mockRejectedValue(new Error('offline'));
    renderForm(null);
    await screen.findByLabelText('Command');
    expect(screen.queryByLabelText('URL')).toBeNull();
  });
});
