// Model Tags card container (issue #188): hydrates the registry, shows the
// save-config note, gates writes for members. Children editors are real; only
// their API modules are stubbed so nothing hits fetch.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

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
