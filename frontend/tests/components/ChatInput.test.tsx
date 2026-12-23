import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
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
    expect(onSend).toHaveBeenCalledWith('hello there', [], []);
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
    expect(onSend).toHaveBeenCalledWith('hi', [], []);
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


describe('ChatInput image attachments', () => {
  const png = () =>
    new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'shot.png', {
      type: 'image/png',
    });

  it('attaches via the file button and sends text + images', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    const file = png();
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });
    await screen.findByAltText('Attachment: shot.png');
    await user.type(screen.getByLabelText('Message input'), 'look');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(onSend).toHaveBeenCalledTimes(1);
    const [text, images] = onSend.mock.calls[0];
    expect(text).toBe('look');
    expect(images).toHaveLength(1);
    expect(images[0].mimeType).toBe('image/png');
    expect(images[0].data).toBeTruthy();
  });

  it('rejects non-image files with a notice and sends nothing extra', async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} disabled={false} />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    const txt = new File(['nope'], 'notes.txt', { type: 'text/plain' });
    fireEvent.change(input, { target: { files: [txt] } });
    await screen.findByRole('status');
    expect(await screen.findByText(/images or PDF only/)).toBeTruthy();
    expect(screen.queryAllByAltText(/Attachment/)).toHaveLength(0);
  });
});
