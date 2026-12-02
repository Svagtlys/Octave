import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ToolCallModal } from '../../src/components/chat/ToolCallModal';
import * as sessionsApi from '../../src/lib/api/sessions';
import { ApiError } from '../../src/lib/api/client';

const sessionsMocks = vi.hoisted(() => ({ callSessionTool: vi.fn() }));
vi.mock('../../src/lib/api/sessions', () => sessionsMocks);

const TOOL = {
  server_id: 's1', server_name: 'filesystem', state: 'connected' as const,
  name: 'read', description: 'Read a file',
  input_schema: {
    type: 'object',
    properties: {
      path: { type: 'string', description: 'File path' },
      lines: { type: 'integer' },
      raw: { type: 'boolean' },
      mode: { type: 'string', enum: ['plain', 'html'] },
      filter: { type: 'object' },
    },
    required: ['path'],
  },
};

describe('ToolCallModal', () => {
  beforeEach(() => vi.clearAllMocks());

  it('renders typed fields for each schema property', () => {
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    expect(screen.getByText('filesystem/read')).toBeDefined();
    expect(screen.getByLabelText(/path/i)).toBeDefined();
    expect(screen.getByLabelText(/lines/i)).toBeDefined();
    expect(screen.getByLabelText(/mode/i)).toBeDefined();
    expect(screen.getByLabelText(/filter/i)).toBeDefined();
  });

  it('blocks submit and shows errors until required fields are valid', async () => {
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(screen.getByText(/required/i)).toBeDefined();
    expect(sessionsApi.callSessionTool).not.toHaveBeenCalled();
  });

  it('submits built arguments and reports the result', async () => {
    vi.mocked(sessionsApi.callSessionTool).mockResolvedValue({
      call_id: 'c1', seq: 5, tool_call_seq: 4, tool: 'read', server_id: 's1',
      arguments: '{"path":"a.md"}', content: 'body', is_error: false,
    });
    const onResult = vi.fn();
    const onClose = vi.fn();
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={onClose} onResult={onResult} />);
    await userEvent.type(screen.getByLabelText(/path/i), 'a.md');
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(sessionsApi.callSessionTool).toHaveBeenCalledWith('sess-1', {
      server_id: 's1', tool_name: 'read', arguments: { path: 'a.md' },
    });
    expect(onResult).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('surfaces HTTP failures inline and stays open', async () => {
    vi.mocked(sessionsApi.callSessionTool).mockImplementation(async () => {
      throw new ApiError(409, 'server is not connected');
    });
    render(<ToolCallModal open sessionId="sess-1" tool={TOOL} onClose={() => {}} onResult={() => {}} />);
    await userEvent.type(screen.getByLabelText(/path/i), 'a.md');
    await userEvent.click(screen.getByRole('button', { name: /run/i }));
    expect(await screen.findByText(/server is not connected/i)).toBeDefined();
  });
});
