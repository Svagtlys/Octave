// SettingsView (issue #57): hydration, dirty-gating, key keep/clear payload,
// member gating. Direct render (no router) inside TooltipProvider.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TooltipProvider } from '../src/components/ui';
import SettingsView from '../src/views/SettingsView';

const api = vi.hoisted(() => ({
  fetchInferenceSettings: vi.fn(),
  updateInferenceSettings: vi.fn(),
  fetchInferenceModels: vi.fn(),
  fetchInferenceAdapters: vi.fn(),
}));
vi.mock('../src/lib/api/inferenceSettings', () => api);

vi.mock('../src/lib/api/modelTags', () => ({
  fetchTagRegistry: vi
    .fn()
    .mockResolvedValue({ tags: [], assignments: {}, config_saved: false }),
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(() => []),
  assignModelTags: vi.fn(),
}));

const authMocks = vi.hoisted(() => ({ role: 'owner' as 'owner' | 'member' }));
vi.mock('../src/lib/auth/useAuth', () => ({
  useAuth: () => ({
    user: { id: 'u1', username: 'u', display_name: 'U', role: authMocks.role },
    status: 'authed',
    login: vi.fn(),
    logout: vi.fn(),
    bootstrap: vi.fn(),
  }),
}));

const config = {
  source: 'db' as const,
  adapter: 'openai',
  base_url: 'http://ollama:11434/v1',
  default_model: 'llama3.1',
  api_key_set: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  authMocks.role = 'owner';
  api.fetchInferenceSettings.mockResolvedValue(config);
  api.fetchInferenceAdapters.mockResolvedValue(['openai']);
  api.fetchInferenceModels.mockResolvedValue({
    models: [],
    tags_probed: true,
    tags_derived_for: 0,
  });
  api.updateInferenceSettings.mockResolvedValue({
    ...config,
    tags_probed: true,
    tags_derived_for: 0,
  });
});

function renderView() {
  return render(
    <TooltipProvider>
      <SettingsView />
    </TooltipProvider>
  );
}

describe('SettingsView', () => {
  it('hydrates the form from GET', async () => {
    renderView();
    expect(await screen.findByDisplayValue('http://ollama:11434/v1')).toBeTruthy();
    expect(screen.getByDisplayValue('llama3.1')).toBeTruthy();
    expect(screen.getByText(/Saved — leave blank to keep/)).toBeTruthy();
  });

  it('Save is disabled until the form is dirty', async () => {
    renderView();
    const save = await screen.findByRole('button', { name: 'Save' });
    expect(save.hasAttribute('disabled')).toBe(true);
    await userEvent.type(screen.getByDisplayValue('http://ollama:11434/v1'), '/x');
    expect(save.hasAttribute('disabled')).toBe(false);
  });

  it('blank key keeps the stored key: no api_key in the payload', async () => {
    renderView();
    const save = await screen.findByRole('button', { name: 'Save' });
    await userEvent.type(screen.getByDisplayValue('llama3.1'), '-2');
    await userEvent.click(save);
    await waitFor(() => expect(api.updateInferenceSettings).toHaveBeenCalledTimes(1));
    const payload = api.updateInferenceSettings.mock.calls[0][0];
    expect(payload).not.toHaveProperty('api_key');
    expect(payload.clear_api_key).toBe(false);
    expect(await screen.findByText(/Saved — active immediately/)).toBeTruthy();
  });

  it('typed key is sent as api_key', async () => {
    renderView();
    // Wait for hydration before typing (findBy avoids the load race).
    await userEvent.type(
      await screen.findByLabelText('API Key'),
      'sk-newsecret9999'
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.updateInferenceSettings).toHaveBeenCalledTimes(1));
    expect(api.updateInferenceSettings.mock.calls[0][0].api_key).toBe('sk-newsecret9999');
  });

  it('Fetch models is disabled while the form is dirty', async () => {
    renderView();
    const fetchBtn = await screen.findByRole('button', { name: 'Fetch models' });
    expect(fetchBtn.hasAttribute('disabled')).toBe(false);
    await userEvent.type(screen.getByDisplayValue('http://ollama:11434/v1'), '?');
    expect(fetchBtn.hasAttribute('disabled')).toBe(true);
  });

  it('Fetch models reports the served list', async () => {
    api.fetchInferenceModels.mockResolvedValue({
      models: [
        { id: 'llama3.1', owned_by: null },
        { id: 'qwen', owned_by: null },
      ],
      tags_probed: true,
      tags_derived_for: 0,
    });
    renderView();
    await userEvent.click(await screen.findByRole('button', { name: 'Fetch models' }));
    expect(await screen.findByText(/Connected — 2 models found/)).toBeTruthy();
  });

  it('member sees the owner gate and cannot save or fetch', async () => {
    authMocks.role = 'member';
    renderView();
    expect(await screen.findByText(/Owner privileges required/)).toBeTruthy();
    expect(
      (await screen.findByRole('button', { name: 'Save' })).hasAttribute('disabled')
    ).toBe(true);
    expect(
      (await screen.findByRole('button', { name: 'Fetch models' })).hasAttribute(
        'disabled'
      )
    ).toBe(true);
  });
});
