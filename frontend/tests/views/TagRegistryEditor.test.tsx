// Tag registry editor (issue #188): create with client-side regex gate,
// description-only edit, delete with confirm-and-force on 409.
import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import userEvent from '@testing-library/user-event';

const tagApi = vi.hoisted(() => ({
  createTagDef: vi.fn(),
  updateTagDescription: vi.fn(),
  deleteTagDef: vi.fn(),
  modelIdsFromError: vi.fn(),
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
      this.name = 'ApiError';
    }
  },
}));
vi.mock('../../src/lib/api/modelTags', () => tagApi);

import TagRegistryEditor from '../../src/views/TagRegistryEditor';

const TAGS = [
  { name: 'coding', description: 'Code generation' },
  { name: 'thinking', description: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  tagApi.modelIdsFromError.mockReturnValue([]);
});

function renderEditor(
  overrides: Partial<ComponentProps<typeof TagRegistryEditor>> = {},
) {
  const props = { tags: TAGS, isOwner: true, onChanged: vi.fn(), ...overrides };
  render(<TagRegistryEditor {...props} />);
  return props;
}

it('renders a row per tag with its name and description', async () => {
  renderEditor();
  expect(await screen.findByText('coding')).toBeTruthy();
  expect(screen.getByText('Code generation')).toBeTruthy();
});

it('create rejects an invalid name client-side without calling the API', async () => {
  const { onChanged } = renderEditor();
  const nameInput = await screen.findByLabelText(/New tag name/i);
  await userEvent.type(nameInput, 'Bad Name!');
  await userEvent.click(screen.getByRole('button', { name: /^add$/i }));
  expect(tagApi.createTagDef).not.toHaveBeenCalled();
  expect(await screen.findByRole('alert')).toBeTruthy();
  void onChanged;
});

it('create posts a valid name and calls onChanged', async () => {
  tagApi.createTagDef.mockResolvedValue({ name: 'quick', description: null });
  const { onChanged } = renderEditor();
  await userEvent.type(await screen.findByLabelText(/New tag name/i), 'quick');
  await userEvent.click(screen.getByRole('button', { name: /^add$/i }));
  await waitFor(() => expect(tagApi.createTagDef).toHaveBeenCalledWith('quick', null));
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('description edit PATCHes the new description', async () => {
  tagApi.updateTagDescription.mockResolvedValue({
    name: 'coding',
    description: 'updated',
  });
  const { onChanged } = renderEditor();
  const editButtons = await screen.findAllByRole('button', { name: /^edit$/i });
  await userEvent.click(editButtons[0]);
  // Exact label: the create field is "Description (optional)"; the inline edit
  // field is exactly "Description" (regex would match both).
  const descInput = await screen.findByLabelText('Description');
  await userEvent.clear(descInput);
  await userEvent.type(descInput, 'updated');
  await userEvent.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() =>
    expect(tagApi.updateTagDescription).toHaveBeenCalledWith('coding', 'updated'),
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('delete shows a confirm dialog on 409 and force-deletes on confirm', async () => {
  const conflict = new tagApi.ApiError(409, 'in use');
  tagApi.deleteTagDef.mockRejectedValueOnce(conflict);
  tagApi.modelIdsFromError.mockReturnValue(['llama3.1']);
  tagApi.deleteTagDef.mockResolvedValueOnce(undefined);
  const { onChanged } = renderEditor();
  const deleteButtons = await screen.findAllByRole('button', { name: /^delete$/i });
  await userEvent.click(deleteButtons[0]);
  expect(await screen.findByText(/in use by 1 model/i)).toBeTruthy();
  await userEvent.click(screen.getByRole('button', { name: /delete anyway/i }));
  await waitFor(() => expect(tagApi.deleteTagDef).toHaveBeenCalledWith('coding', true));
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('non-owner sees disabled write controls', async () => {
  renderEditor({ isOwner: false });
  await screen.findByText('coding');
  const add = screen.getByRole('button', { name: /^add$/i }) as HTMLButtonElement;
  expect(add.disabled).toBe(true);
});
