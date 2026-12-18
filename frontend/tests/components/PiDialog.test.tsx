import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { PiDialog } from '../../src/components/chat/PiDialog';
import type { PendingDialog } from '../../src/lib/chat/piTranscript';

const formDialog: PendingDialog = {
  id: 'd1',
  method: 'form',
  title: 'Coffee order',
  form: {
    title: 'Coffee order',
    description: 'for tomorrow morning',
    fields: [
      { name: 'drink', label: 'Drink', type: 'select', options: ['Latte', 'Drip'] },
      { name: 'notes', label: 'Notes', type: 'textarea', required: false },
      { name: 'extra_hot', label: 'Extra hot', type: 'checkbox' },
    ],
    submit_label: 'Brew',
  },
};

describe('PiDialog form mode', () => {
  it('renders labeled fields and keeps submit disabled until required filled', () => {
    render(<PiDialog dialog={formDialog} onAnswer={vi.fn()} />);
    expect(screen.getByText('Coffee order')).toBeDefined();
    expect(screen.getByText('for tomorrow morning')).toBeDefined();
    const submit = screen.getByRole('button', { name: 'Brew' }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
  });

  it('submits values as one JSON answer string', () => {
    const onAnswer = vi.fn();
    render(<PiDialog dialog={formDialog} onAnswer={onAnswer} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Latte' } });
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: 'Brew' }));
    expect(onAnswer).toHaveBeenCalledTimes(1);
    const payload = onAnswer.mock.calls[0][0];
    expect(payload.value).toBeDefined();
    expect(JSON.parse(payload.value)).toEqual({
      drink: 'Latte',
      notes: '',
      extra_hot: true,
    });
  });

  it('cancel sends cancelled', () => {
    const onAnswer = vi.fn();
    render(<PiDialog dialog={formDialog} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onAnswer).toHaveBeenCalledWith({ cancelled: true });
  });

  it('plain confirm dialog still works', () => {
    const onAnswer = vi.fn();
    render(
      <PiDialog dialog={{ id: 'x', method: 'confirm', title: 'Sure?' }} onAnswer={onAnswer} />
    );
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }));
    expect(onAnswer).toHaveBeenCalledWith({ confirmed: true });
  });
});
