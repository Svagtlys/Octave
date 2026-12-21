// D5: hover "pin to margin" affordance on transcript rows.
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MessageList } from '../../src/components/chat/MessageList';

const msg = {
  seq: 3,
  kind: 'assistant_message',
  author: 'Octave',
  content: 'The stove runs 18% over target.',
  timestamp: new Date().toISOString(),
};

describe('MessageList pin affordance', () => {
  it('shows a pin button per content-bearing row when onPin is given', () => {
    render(<MessageList messages={[msg]} onPin={vi.fn()} />);
    const btn = screen.getByRole('button', { name: /pin this response to the margin/i });
    expect(btn.textContent).toContain('pin');
  });

  it('renders no pin controls when onPin is absent', () => {
    render(<MessageList messages={[msg]} />);
    expect(screen.queryByRole('button', { name: /margin/i })).toBeNull();
  });
});

describe('MessageList jump target', () => {
  it('stamps rows with data-seq and flashes the target', () => {
    const { rerender } = render(<MessageList messages={[msg]} targetSeq={null} />);
    let li = document.querySelector('[data-seq="3"]');
    expect(li).toBeTruthy();
    expect(li?.className).not.toContain('rowTarget');
    rerender(<MessageList messages={[msg]} targetSeq={3} />);
    li = document.querySelector('[data-seq="3"]');
    expect(li?.className).toContain('rowTarget');
  });
});
