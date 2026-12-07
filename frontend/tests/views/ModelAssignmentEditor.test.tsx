// Model assignment editor (issue #188): fetch engine models, toggle defined
// tags per model via full-replacement PUT; config_saved=false hides the list.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import userEvent from '@testing-library/user-event';

const tagApi = vi.hoisted(() => ({
  assignModelTags: vi.fn(),
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

const modelApi = vi.hoisted(() => ({
  fetchInferenceModels: vi.fn(),
}));
vi.mock('../../src/lib/api/inferenceSettings', () => modelApi);

import ModelAssignmentEditor from '../../src/views/ModelAssignmentEditor';

const TAGS = [
  { name: 'coding', description: null },
  { name: 'thinking', description: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  modelApi.fetchInferenceModels.mockResolvedValue({
    models: [
      { id: 'llama3.1', owned_by: null },
      { id: 'qwen', owned_by: null },
    ],
    tags_probed: true,
    tags_derived_for: 0,
  });
  tagApi.assignModelTags.mockResolvedValue({ model_id: 'llama3.1', tags: [] });
});

function renderEditor(
  overrides: Partial<ComponentProps<typeof ModelAssignmentEditor>> = {},
) {
  const props = {
    tags: TAGS,
    assignments: {},
    configSaved: true,
    isOwner: true,
    onChanged: vi.fn(),
    ...overrides,
  };
  render(<ModelAssignmentEditor {...props} />);
  return props;
}

it('shows a save-config note when config is not saved', async () => {
  renderEditor({ configSaved: false });
  expect(await screen.findByText(/save your inference engine config/i)).toBeTruthy();
});

it('fetches models and lists each with its assigned tags', async () => {
  renderEditor({ assignments: { 'llama3.1': ['coding'] } });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  expect(await screen.findByText('llama3.1')).toBeTruthy();
  expect(screen.getByText('qwen')).toBeTruthy();
  // The assigned chip is present for llama3.1.
  expect(screen.getAllByText('coding').length).toBeGreaterThan(0);
});

it('adding a tag PUTs the full replacement list', async () => {
  const { onChanged } = renderEditor({ assignments: { 'llama3.1': ['coding'] } });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  await screen.findByText('llama3.1');
  // Radix Select (role=combobox), not a native <select> — drive it with
  // trigger-click + option-click. Options land in a Radix portal on
  // document.body, so query them screen-wide (ui.test.tsx pattern); the open
  // row's option name is unique. selectOptions does not work on Radix.
  const row = screen.getByText('llama3.1').parentElement as HTMLElement;
  await userEvent.click(within(row).getByRole('combobox'));
  await userEvent.click(await screen.findByRole('option', { name: 'thinking' }));
  await waitFor(() =>
    expect(tagApi.assignModelTags).toHaveBeenCalledWith('llama3.1', [
      'coding',
      'thinking',
    ]),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('removing a tag PUTs the remaining list', async () => {
  const { onChanged } = renderEditor({
    assignments: { 'llama3.1': ['coding', 'thinking'] },
  });
  await userEvent.click(await screen.findByRole('button', { name: /fetch models/i }));
  await screen.findByText('llama3.1');
  await userEvent.click(await screen.findByLabelText(/remove thinking from llama3.1/i));
  await waitFor(() =>
    expect(tagApi.assignModelTags).toHaveBeenCalledWith('llama3.1', ['coding']),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('non-owner cannot fetch or toggle', async () => {
  renderEditor({ isOwner: false });
  const fetch = (await screen.findByRole('button', {
    name: /fetch models/i,
  })) as HTMLButtonElement;
  expect(fetch.disabled).toBe(true);
});
