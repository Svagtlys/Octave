import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ChatInput } from '../../src/components/chat/ChatInput';
import type { FleetTool } from '../../src/lib/api/mcpTools';

describe('ChatInput', () => {
  it('renders a labelled textarea and a Send button', () => {
    render(<ChatInput onSend={() => {}} disabled={false} />);
    expect(screen.getByRole('textbox', { name: /message input/i })).toBeDefined();
    expect(screen.getByRole('button', { name: /^send$/i })).toBeDefined();
  });

  it('Enter sends the trimmed text and clears the input', async () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, '  hello there  {Enter}');
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend).toHaveBeenCalledWith('hello there');
    expect((box as HTMLTextAreaElement).value).toBe('');
  });

  it('Shift+Enter does not send', async () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, 'multi{Shift>}{Enter}{/Shift}line');
    expect(onSend).not.toHaveBeenCalled();
    expect((box as HTMLTextAreaElement).value).toBe('multi\nline');
  });

  it('empty or whitespace-only input is never sent', async () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, '   {Enter}');
    expect(onSend).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: /^send$/i }) as HTMLButtonElement).disabled).toBe(
      true
    );
  });

  it('clicking Send submits the text', async () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    await userEvent.type(screen.getByRole('textbox', { name: /message input/i }), 'hi');
    await userEvent.click(screen.getByRole('button', { name: /^send$/i }));
    expect(onSend).toHaveBeenCalledWith('hi');
  });

  it('disabled blocks typing paths: button disabled, Enter suppressed', async () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={true} />);
    const box = screen.getByRole('textbox', { name: /message input/i });
    expect((box as HTMLTextAreaElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: /^send$/i }) as HTMLButtonElement).disabled).toBe(
      true
    );
    await userEvent.type(box, 'suppressed{Enter}');
    expect(onSend).not.toHaveBeenCalled();
  });
});

const TOOLS: FleetTool[] = [
  { server_id: 's1', server_name: 'filesystem', state: 'connected', name: 'read', description: 'Read a file', input_schema: {} },
  { server_id: 's2', server_name: 'web', state: 'connected', name: 'search', description: 'Search the web', input_schema: {} },
  { server_id: 's3', server_name: 'dead', state: 'crashed', name: 'ping', description: null, input_schema: {} },
];

function renderInput(props: Partial<Parameters<typeof ChatInput>[0]> = {}) {
  const onSend = vi.fn();
  const onToolSelected = vi.fn();
  render(
    <ChatInput
      onSend={onSend}
      onToolSelected={onToolSelected}
      tools={TOOLS}
      disabled={false}
      {...props}
    />
  );
  return { onSend, onToolSelected };
}

describe('ChatInput !tool autocomplete', () => {
  it('shows matching tools once ! is typed', async () => {
    renderInput();
    await userEvent.type(screen.getByRole('textbox', { name: /message input/i }), '!read');
    const options = await screen.findAllByRole('option');
    expect(options.some((o) => o.textContent?.includes('filesystem/read'))).toBe(true);
    expect(options.find((o) => o.textContent?.includes('dead/ping'))).toBeUndefined();
  });

  it('Enter on a highlighted option selects the tool, not sends', async () => {
    const { onSend, onToolSelected } = renderInput();
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, '!filesystem/re{enter}');
    expect(onToolSelected).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'read', server_name: 'filesystem' })
    );
    expect(onSend).not.toHaveBeenCalled();
    expect((box as HTMLTextAreaElement).value).toBe('');
  });

  it('Escape dismisses the dropdown; plain send still works', async () => {
    const { onSend } = renderInput();
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, '!');
    await userEvent.keyboard('{escape}');
    expect(screen.queryByRole('listbox')).toBeNull();
    await userEvent.clear(box);
    await userEvent.type(box, 'just talking{enter}');
    expect(onSend).toHaveBeenCalledWith('just talking');
  });

  it('no-match hint shows and send falls through as a message', async () => {
    const { onSend } = renderInput();
    const box = screen.getByRole('textbox', { name: /message input/i });
    await userEvent.type(box, '!zzz');
    expect(screen.getByText(/no matching tools/i)).toBeDefined();
    await userEvent.keyboard('{enter}');
    expect(onSend).toHaveBeenCalledWith('!zzz');
  });
});
