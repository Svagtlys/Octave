import { useCallback, useMemo, useRef, useState } from 'react';
import type { ChangeEvent, KeyboardEvent } from 'react';
import { Button, Textarea } from '../ui';
import type { FleetTool } from '../../lib/api/mcpTools';
import styles from './ChatInput.module.css';

/** ~6 visible rows before the textarea stops growing and scrolls. */
const MAX_GROW_PX = 132;

export interface ChatInputProps {
  /** Called with the trimmed text on send; the input clears. */
  onSend: (text: string) => void;
  /** Disables the textarea and Send button (socket not open). */
  disabled: boolean;
  /** Fleet tools for `!server/tool` autocomplete (issue #113). */
  tools?: FleetTool[];
  /** Called when the user picks a tool from the dropdown. */
  onToolSelected?: (tool: FleetTool) => void;
}

export interface SlashToken {
  server: string;
  tool: string;
}

/** Parse the leading `!server/tool` token, or null when the text is not an
 * autocomplete token (no `!` prefix, or whitespace inside the token). */
export function parseToolToken(text: string): SlashToken | null {
  const token = text.split(/\s/)[0];
  if (!token.startsWith('!')) return null;
  const body = token.slice(1);
  if (!body) return { server: '', tool: '' };
  const slash = body.indexOf('/');
  if (slash === -1) return { server: body, tool: '' };
  return { server: body.slice(0, slash), tool: body.slice(slash + 1) };
}

/** Case-insensitive filter over `server/tool` + description; connected only.
 * Both the slash-joined (`filesystem/re`) and concatenated (`read`) query
 * forms match, so `!read` hits filesystem/read while `!filesystem/re` narrows. */
export function filterTools(tools: FleetTool[], token: SlashToken): FleetTool[] {
  const joined = `${token.server}/${token.tool}`.toLowerCase();
  const flat = `${token.server}${token.tool}`.toLowerCase();
  return tools
    .filter((t) => t.state === 'connected')
    .filter((t) => {
      const id = `${t.server_name}/${t.name}`.toLowerCase();
      return (
        id.includes(joined) ||
        id.includes(flat) ||
        (t.description ?? '').toLowerCase().includes(flat)
      );
    })
    .slice(0, 10);
}

/**
 * Chat composer (issue #44): auto-growing textarea + Send button, with the
 * `!server/tool` autocomplete dropdown (issue #113). Enter selects a
 * highlighted tool; with no dropdown (or no match) Enter sends normally.
 * Purely presentational — the fleet list and modal live in SessionChatView.
 */
export function ChatInput({ onSend, disabled, tools = [], onToolSelected }: ChatInputProps) {
  const [text, setText] = useState('');
  const [dismissed, setDismissed] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const token = parseToolToken(text);
  const matches = useMemo(
    () => (token ? filterTools(tools, token) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- token identity derives from text
    [tools, text]
  );
  const showDropdown = Boolean(token) && !dismissed && Boolean(onToolSelected);

  const clearText = useCallback(() => {
    setText('');
    setDismissed(false);
    const el = textareaRef.current;
    if (el) el.style.height = 'auto';
  }, []);

  const send = useCallback(() => {
    const trimmed = text.trim();
    if (!trimmed || disabled) return;
    clearText();
    onSend(trimmed);
  }, [text, disabled, onSend, clearText]);

  const select = useCallback(
    (tool: FleetTool) => {
      clearText();
      onToolSelected?.(tool);
    },
    [clearText, onToolSelected]
  );

  const handleChange = useCallback((event: ChangeEvent<HTMLTextAreaElement>) => {
    setText(event.target.value);
    setDismissed(false);
    setActiveIndex(0);
    // Auto-grow: reflow to content height, capped so the composer never
    // outgrows the transcript (scrolls beyond the cap).
    const el = event.currentTarget;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_GROW_PX)}px`;
  }, []);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (showDropdown && matches.length > 0) {
        if (event.key === 'ArrowDown') {
          event.preventDefault();
          setActiveIndex((i) => (i + 1) % matches.length);
          return;
        }
        if (event.key === 'ArrowUp') {
          event.preventDefault();
          setActiveIndex((i) => (i - 1 + matches.length) % matches.length);
          return;
        }
        if (event.key === 'Enter' && !event.shiftKey) {
          event.preventDefault();
          select(matches[activeIndex]);
          return;
        }
        if (event.key === 'Escape') {
          event.preventDefault();
          setDismissed(true);
          return;
        }
      } else if (showDropdown && token && matches.length === 0) {
        if (event.key === 'Escape') {
          event.preventDefault();
          setDismissed(true);
          return;
        }
      }
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    },
    [showDropdown, matches, activeIndex, select, send, token]
  );

  return (
    <div className={styles.wrapper}>
      {showDropdown && (
        <ul className={styles.dropdown} role="listbox" aria-label="MCP tools">
          {matches.length === 0 ? (
            <li className={styles.noMatch}>No matching tools</li>
          ) : (
            matches.map((tool, index) => (
              <li
                key={`${tool.server_id}/${tool.name}`}
                role="option"
                aria-selected={index === activeIndex}
                className={[styles.option, index === activeIndex ? styles.optionActive : ''].join(
                  ' '
                )}
                onMouseDown={(event) => {
                  event.preventDefault(); // keep textarea focus
                  select(tool);
                }}
              >
                <span className={styles.optionName}>
                  {tool.server_name}/{tool.name}
                </span>
                {tool.description && (
                  <span className={styles.optionDescription}>{tool.description}</span>
                )}
              </li>
            ))
          )}
        </ul>
      )}
      <form
        className={styles.composer}
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <Textarea
          ref={textareaRef}
          className={styles.textarea}
          rows={1}
          value={text}
          aria-label="Message input"
          placeholder="Write a message… (! lists tools)"
          disabled={disabled}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
        />
        <Button type="submit" disabled={disabled || text.trim().length === 0}>
          Send
        </Button>
      </form>
    </div>
  );
}
