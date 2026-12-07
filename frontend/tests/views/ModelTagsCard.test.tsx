// Model Tags card container (issue #188): hydrates the registry, shows the
// save-config note, gates writes for members. Children editors are real; only
// their API modules are stubbed so nothing hits fetch.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const tagApi = vi.hoisted(() => ({
  fetchTagRegistry: vi.fn(),
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(() => []),
  assignModelTags: vi.fn(),
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

vi.mock('../../src/lib/api/inferenceSettings', () => ({
  fetchInferenceModels: vi.fn(),
}));

const authMock = vi.hoisted(() => ({ useAuth: vi.fn() }));
vi.mock('../../src/lib/auth/useAuth', () => authMock);

import ModelTagsCard from '../../src/views/ModelTagsCard';

beforeEach(() => {
  vi.clearAllMocks();
  authMock.useAuth.mockReturnValue({ user: { role: 'owner' } });
});

it('hydrates tag rows from GET', async () => {
  tagApi.fetchTagRegistry.mockResolvedValue({
    tags: [{ name: 'coding', description: 'Code generation' }],
    assignments: {},
    config_saved: true,
  });
  render(<ModelTagsCard />);
  expect(await screen.findByText('coding')).toBeTruthy();
});

it('shows the save-config note when config_saved is false', async () => {
  tagApi.fetchTagRegistry.mockResolvedValue({
    tags: [],
    assignments: {},
    config_saved: false,
  });
  render(<ModelTagsCard />);
  expect(await screen.findByText(/save your inference engine config/i)).toBeTruthy();
});

it('member sees owner-required and disabled create control', async () => {
  authMock.useAuth.mockReturnValue({ user: { role: 'member' } });
  tagApi.fetchTagRegistry.mockResolvedValue({
    tags: [],
    assignments: {},
    config_saved: true,
  });
  render(<ModelTagsCard />);
  const add = (await screen.findByRole('button', {
    name: /^add$/i,
  })) as HTMLButtonElement;
  expect(add.disabled).toBe(true);
});

// -- capability probe summary lines (issue #189) --------------------------------

async function renderOwnerWithConfig() {
  tagApi.fetchTagRegistry.mockResolvedValue({
    tags: [{ name: 'vision', description: null }],
    assignments: {},
    config_saved: true,
  });
  render(<ModelTagsCard />);
  await screen.findByText('vision');
}

it('fetch models shows the derived-tags summary and refetches the registry', async () => {
  await renderOwnerWithConfig();
  const fetchMock = vi.mocked(
    (await import('../../src/lib/api/inferenceSettings')).fetchInferenceModels
  );
  fetchMock.mockResolvedValue({
    models: [{ id: 'm1', owned_by: null }],
    tags_probed: true,
    tags_derived_for: 2,
  });
  await userEvent.click(screen.getByRole('button', { name: /fetch models/i }));
  expect(await screen.findByText(/derived tags for 2 models/i)).toBeTruthy();
  // onChanged refetch: initial hydrate + post-probe refetch
  expect(tagApi.fetchTagRegistry).toHaveBeenCalledTimes(2);
});

it('fetch models reports a failed probe', async () => {
  await renderOwnerWithConfig();
  const fetchMock = vi.mocked(
    (await import('../../src/lib/api/inferenceSettings')).fetchInferenceModels
  );
  fetchMock.mockResolvedValue({
    models: [{ id: 'm1', owned_by: null }],
    tags_probed: false,
    tags_derived_for: 0,
  });
  await userEvent.click(screen.getByRole('button', { name: /fetch models/i }));
  expect(await screen.findByText(/couldn't derive tags from the engine/i)).toBeTruthy();
});

it('fetch models stays silent when nothing new was derived', async () => {
  await renderOwnerWithConfig();
  const fetchMock = vi.mocked(
    (await import('../../src/lib/api/inferenceSettings')).fetchInferenceModels
  );
  fetchMock.mockResolvedValue({
    models: [{ id: 'm1', owned_by: null }],
    tags_probed: true,
    tags_derived_for: 0,
  });
  await userEvent.click(screen.getByRole('button', { name: /fetch models/i }));
  await screen.findByText('m1');
  expect(screen.queryByText(/derived tags/i)).toBeNull();
});
