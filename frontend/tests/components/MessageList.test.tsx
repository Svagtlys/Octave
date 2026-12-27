import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MessageList } from '../../src/components/chat/MessageList';
import type { TranscriptMessage } from '../../src/lib/api/sessions';

function msg(overrides: Partial<TranscriptMessage> = {}): TranscriptMessage {
  return {
    seq: 1,
    kind: 'user_message',
    author: 'Alice',
    content: 'Hello there',
    timestamp: '2026-11-22T14:02:00Z',
    ...overrides,
  };
}

function toolCall(seq: number, callId: string): TranscriptMessage {
  return msg({
    seq, kind: 'tool_call', author: 'You', content: null,
    timestamp: '2026-12-01T10:00:00Z', call_id: callId, server_id: 's1',
    tool: 'read', exposed_tool: 'mcp__s1__read', arguments: '{"path":"a"}',
  });
}

function toolResult(seq: number, callId: string, isError = false): TranscriptMessage {
  return msg({
    seq, kind: 'tool_result', author: 'You', content: 'body',
    timestamp: '2026-12-01T10:00:01Z', call_id: callId, server_id: 's1',
    tool: 'read', exposed_tool: 'mcp__s1__read', is_error: isError,
  });
}

describe('MessageList', () => {

  it('renders agent prose as markdown (bold, lists, code)', () => {
    render(
      <MessageList
        messages={[
          msg({
            kind: 'assistant_message',
            author: 'Octave',
            content: '**bold claim**\n\n- item one\n- item two\n\n`code`',
          }),
        ]}
      />
    );
    const strong = screen.getByText('bold claim');
    expect(strong.tagName).toBe('STRONG');
    // the transcript row is itself an <li> — count only markdown items
    expect(document.querySelectorAll('[class*=md] li')).toHaveLength(2);
    expect((screen.getByText('code') as HTMLElement).tagName).toBe('CODE');
  });

  it('renders a live streaming agent row inside the transcript', () => {
    render(<MessageList messages={[msg()]} streaming={{ text: 'partial a**nswer' }} />);
    const live = document.querySelector('[aria-live="polite"]');
    expect(live).toBeTruthy();
    expect(live?.textContent).toContain('partial a');
    expect(live?.textContent).toContain('Agent');
  });

  it('renders ledger attachment history inline (image thumbnails + doc chips)', () => {
    render(
      <MessageList
        messages={[
          msg({
            attachments: [
              { id: 'f1', filename: 'mood.png', mime: 'image/png', kind: 'image' },
              { id: 'f2', filename: 'lease.pdf', mime: 'application/pdf', kind: 'doc' },
            ],
          }),
        ]}
      />
    );
    const img = screen.getByAltText('mood.png') as HTMLImageElement;
    expect(img.src).toContain('/api/files/f1');
    // emoji + name are sibling text nodes — match the chip by its title
    expect(screen.getByTitle('lease.pdf')).toBeTruthy();
  });
  it('renders author, content and role badge for user and agent messages', () => {
    render(
      <MessageList
        messages={[
          msg(),
          msg({
            seq: 2,
            kind: 'assistant_message',
            author: 'Octave',
            content: 'Hi Alice!',
          }),
        ]}
      />
    );

    expect(screen.getByText('Alice')).toBeDefined();
    expect(screen.getByText('Hello there')).toBeDefined();
    expect(screen.getByText('Octave')).toBeDefined();
    expect(screen.getByText('Hi Alice!')).toBeDefined();
    expect(screen.getByText('You')).toBeDefined();
    expect(screen.getByText('Agent')).toBeDefined();
  });

  it('renders a timestamp element with the machine-readable datetime', () => {
    render(<MessageList messages={[msg()]} />);
    const time = document.querySelector('time');
    expect(time).not.toBeNull();
    expect(time?.getAttribute('datetime')).toBe('2026-11-22T14:02:00Z');
  });

  it('renders messages in seq order even when the input is unordered', () => {
    render(
      <MessageList
        messages={[
          msg({ seq: 3, content: 'third' }),
          msg({ seq: 1, content: 'first' }),
          msg({ seq: 2, content: 'second' }),
        ]}
      />
    );
    const items = screen.getByRole('list').children;
    const texts = Array.from(items).map((li) => li.textContent ?? '');
    expect(texts[0]).toContain('first');
    expect(texts[1]).toContain('second');
    expect(texts[2]).toContain('third');
  });

  it('shows an empty-state message when there are no messages', () => {
    render(<MessageList messages={[]} />);
    expect(screen.getByRole('status').textContent).toContain('No messages yet');
  });

  it('degrades gracefully for null author and null content', () => {
    render(<MessageList messages={[msg({ author: null, content: null })]} />);
    expect(screen.getByText('Unknown')).toBeDefined();
    expect(screen.getByText('[unavailable message content]')).toBeDefined();
  });

  it('labels an interrupted (thinking-only) agent turn honestly, not as corrupt', () => {
    render(
      <MessageList
        messages={[
          msg({
            author: 'Octave',
            kind: 'agent_message',
            content: null,
            thinking: 'The user gave me a task list (a few to-dos):',
          }),
        ]}
      />
    );
    // Reasoning is preserved, and the empty answer reads as interrupted.
    expect(screen.getByText('The user gave me a task list (a few to-dos):')).toBeDefined();
    expect(screen.getByText(/interrupted before a reply/)).toBeDefined();
    expect(screen.queryByText('[unavailable message content]')).toBeNull();
  });

  it('builds avatar initials from first and last name parts', () => {
    const { rerender } = render(<MessageList messages={[msg({ author: 'Alice Lee' })]} />);
    expect(screen.getByText('AL')).toBeDefined();
    rerender(<MessageList messages={[msg({ author: 'Bob' })]} />);
    expect(screen.getByText('BO')).toBeDefined();
  });

  it('treats unknown kinds as non-agent (neutral role rendering)', () => {
    render(<MessageList messages={[msg({ kind: 'system' })]} />);
    expect(screen.getByText('You')).toBeDefined();
    expect(screen.queryByText('Agent')).toBeNull();
  });

  it('renders committed thinking as a collapsed details block', () => {
    render(
      <MessageList
        messages={[
          msg({
            kind: 'assistant_message',
            author: 'Octave',
            content: 'answer',
            thinking: 'because reasons',
          }),
        ]}
      />
    );
    const details = screen.getByText('Thinking').closest('details');
    expect(details).toBeDefined();
    expect(details?.textContent).toContain('because reasons');
    expect(screen.getByText('answer')).toBeDefined();
  });

  it('omits the thinking block when thinking is absent', () => {
    render(<MessageList messages={[msg({ kind: 'assistant_message', content: 'plain' })]} />);
    expect(screen.queryByText('Thinking')).toBeNull();
  });

  it('pairs tool_call + tool_result into ONE tiny pill, no body or args', () => {
    render(<MessageList messages={[toolCall(1, 'c1'), toolResult(2, 'c1')]} />);
    expect(screen.getAllByText(/✓ 2 tools called/)).toHaveLength(1);
    // the minimal trace keeps args and output OUT of the prose column
    expect(screen.queryByText('body')).toBeNull();
    expect(screen.queryByText('{"path":"a"}')).toBeNull();
  });

  it('marks a failed tool_result pill', () => {
    render(<MessageList messages={[toolCall(1, 'c1'), toolResult(2, 'c1', true)]} />);
    expect(screen.getByText(/✕ 2 tools called · 1 failed/)).toBeDefined();
  });

  it('marks an unpaired tool_call pill as no result', () => {
    render(<MessageList messages={[toolCall(1, 'c1')]} />);
    // an unpaired call counts as a failure in the group summary
    expect(screen.getByText(/✕ 1 tool called · 1 failed/)).toBeDefined();
  });

  it('opens the ledger when a tool pill is clicked', () => {
    const open = vi.fn();
    render(<MessageList messages={[toolResult(2, 'c1')]} onOpenLedger={open} />);
    screen.getByText(/✓ tool “read” called/).click();
    expect(open).toHaveBeenCalled();
  });
});
