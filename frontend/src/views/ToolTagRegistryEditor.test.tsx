import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMocks = vi.hoisted(() => ({
  createToolTagDef: vi.fn(),
  updateToolTagDescription: vi.fn(),
  deleteToolTagDef: vi.fn(),
  serverIdsFromError: vi.fn(),
}));
vi.mock('../lib/api/mcpTags', () => apiMocks);

import ToolTagRegistryEditor from './ToolTagRegistryEditor';
import type { ToolTagDef } from '../lib/api/mcpTags';

const tags: ToolTagDef[] = [{ name: 'ops', description: 'Ops work' }];

beforeEach(() => vi.clearAllMocks());

describe('ToolTagRegistryEditor', () => {
  it('creates a tag and calls onChanged', async () => {
    apiMocks.createToolTagDef.mockResolvedValue({ name: 'file_ops', description: null });
    const onChanged = vi.fn();
    render(<ToolTagRegistryEditor tags={tags} isOwner onChanged={onChanged} />);
    await userEvent.type(screen.getByLabelText('New tag name'), 'file_ops');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() =>
      expect(apiMocks.createToolTagDef).toHaveBeenCalledWith('file_ops', null)
    );
    expect(onChanged).toHaveBeenCalled();
  });

  it('client-gates an invalid name without calling the API', async () => {
    render(<ToolTagRegistryEditor tags={tags} isOwner onChanged={vi.fn()} />);
    await userEvent.type(screen.getByLabelText('New tag name'), 'Bad Name');
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(apiMocks.createToolTagDef).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toBeTruthy();
  });

  it('edits description in place', async () => {
    apiMocks.updateToolTagDescription.mockResolvedValue(tags[0]);
    render(<ToolTagRegistryEditor tags={tags} isOwner onChanged={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }));
    await userEvent.type(screen.getByLabelText('Description'), ' more');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(apiMocks.updateToolTagDescription).toHaveBeenCalledWith('ops', 'Ops work more')
    );
  });

  it('delete conflict shows confirm dialog then forces', async () => {
    const conflict = { status: 409 };
    apiMocks.deleteToolTagDef
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(undefined);
    apiMocks.serverIdsFromError.mockReturnValueOnce(['s1', 's2']);
    const onChanged = vi.fn();
    render(<ToolTagRegistryEditor tags={tags} isOwner onChanged={onChanged} />);
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await screen.findByRole('alertdialog');
    await userEvent.click(screen.getByRole('button', { name: 'Delete anyway' }));
    await waitFor(() => expect(apiMocks.deleteToolTagDef).toHaveBeenCalledWith('ops', true));
    expect(onChanged).toHaveBeenCalled();
  });

  it('members see disabled controls', () => {
    render(<ToolTagRegistryEditor tags={tags} isOwner={false} onChanged={vi.fn()} />);
    const add = screen.getByRole('button', { name: 'Add' }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
  });
});
