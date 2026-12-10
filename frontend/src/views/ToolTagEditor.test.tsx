import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ToolTagEditor from './ToolTagEditor';

it('renders assigned tags as removable chips', () => {
  render(
    <ToolTagEditor
      toolName="deploy"
      assigned={['ops']}
      allTagNames={['ops', 'safe']}
      isOwner
      onAssign={vi.fn()}
    />
  );
  expect(screen.getByText('ops')).toBeTruthy();
});

it('remove chip sends the remaining tags (full replacement)', async () => {
  const onAssign = vi.fn();
  render(
    <ToolTagEditor
      toolName="deploy"
      assigned={['ops', 'safe']}
      allTagNames={['ops', 'safe']}
      isOwner
      onAssign={onAssign}
    />
  );
  await userEvent.click(screen.getByRole('button', { name: 'remove ops from deploy' }));
  expect(onAssign).toHaveBeenCalledWith(['safe']);
});

it('select adds a tag as sorted full replacement', async () => {
  const onAssign = vi.fn();
  render(
    <ToolTagEditor
      toolName="deploy"
      assigned={['ops']}
      allTagNames={['ops', 'safe']}
      isOwner
      onAssign={onAssign}
    />
  );
  await userEvent.click(screen.getByRole('combobox'));
  await userEvent.click(await screen.findByRole('option', { name: 'safe' }));
  expect(onAssign).toHaveBeenCalledWith(['ops', 'safe']);
});

it('members see disabled controls', () => {
  render(
    <ToolTagEditor
      toolName="deploy"
      assigned={['ops']}
      allTagNames={['ops']}
      isOwner={false}
      onAssign={vi.fn()}
    />
  );
  const remove = screen.getByRole('button', {
    name: 'remove ops from deploy',
  }) as HTMLButtonElement;
  expect(remove.disabled).toBe(true);
  const combo = screen.getByRole('combobox') as HTMLButtonElement;
  expect(combo.disabled).toBe(true);
});
