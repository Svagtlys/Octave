import { useEffect, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { LedgerAttachment, TranscriptMessage } from '../../lib/api/sessions';
import { fileUrl } from '../../lib/api/files';
import { Badge } from '../ui';
import FileLightbox from './FileLightbox';
import styles from './MessageList.module.css';

/* Outline action icons (currentColor stroke — read-aloud is an outline,
   not an emoji). */
function SpeakIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M4 9v6h4l5 4V5L8 9H4z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <path d="M16.5 8.5a4.5 4.5 0 0 1 0 7M19 6a8 8 0 0 1 0 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

function StopIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="6" y="6" width="12" height="12" rx="2.5" stroke="currentColor" strokeWidth="1.8" />
    </svg>
  );
}


/** Agent prose is markdown (issue: chat md display); links leave the
 *  app in a new tab, everything else is react-markdown's safe default
 *  (raw HTML is escaped, no rehype-raw). */
function Md({ text }: { text: string }) {
  return (
    <div className={styles.md}>
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...rest }) => (
            <a {...rest} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}

export interface StreamingState {
  text: string;
  thinking?: string;
  /** Completed thinking segments split at steering messages — each renders
   * as its own block with the queued steer row between them. */
  thinkingArchived?: string[];
  /** Turn start (ms epoch) — drives the elapsed-time clock in the header. */
  startedAt?: number;
  /** Live tool activity for this turn (name + done/error flags) — drives
   * the in-row "⚙ running…" / "✓ N tools called" progress line. */
  cards?: { name: string; done: boolean; isError: boolean }[];
}

/** Ticking "how long has the agent been working?" clock for the live row. */
function ElapsedClock({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const secs = Math.max(0, Math.round((now - startedAt) / 1000));
  const label =
    secs < 60
      ? `${secs}s`
      : `${Math.floor(secs / 60)}m ${String(secs % 60).padStart(2, '0')}s`;
  return (
    <span
      className={styles.elapsed}
      title={`Working since ${new Date(startedAt).toLocaleTimeString()}`}
    >
      {label}
    </span>
  );
}

/** A queued steering row (rendered between thinking blocks while in-flight). */
function PendingUserRow({ p }: { p: { id: string; content: string; images?: string[] } }) {
  return (
    <li className={[styles.row, styles.userRow].join(' ')}>
      <span className={[styles.avatar, styles.avatarUser].join(' ')} aria-hidden="true">
        {initials('You')}
      </span>
      <div className={styles.body}>
        <div className={styles.header}>
          <span className={styles.author}>You</span>
          <Badge tone="neutral" className={styles.roleBadge}>
            You
          </Badge>
          <span
            className={styles.pendingTag}
            title="Queued — the agent picks this up after its current reply finishes"
          >
            queued…
          </span>
        </div>
        <div className={styles.content}>
          {p.content || null}
          {p.images && p.images.length > 0 && (
            <span className={styles.imageRow}>
              {p.images.map((src, i) => (
                <a
                  key={i}
                  href={src}
                  target="_blank"
                  rel="noreferrer"
                  className={styles.imageLink}
                >
                  <img src={src} alt="Attached image" className={styles.image} />
                </a>
              ))}
            </span>
          )}
        </div>
      </div>
    </li>
  );
}

export interface MessageListProps {
  messages: TranscriptMessage[];
  /** Hover "pin to margin" (D5 margin notes). Absent = button not shown. */
  onPin?: (message: TranscriptMessage) => void;
  /** Row to flash after a margin-pin jump request. */
  targetSeq?: number | null;
  /** Tiny tool pill clicked → open the context dock ledger. */
  onOpenLedger?: () => void;
  /** Live in-flight agent reply: renders as a proper agent row *inside*
   *  the transcript (was a bare floating div that reflowed on finish). */
  streaming?: StreamingState | null;
  /** Author label for the streaming row (agent name; default Octave). */
  streamingAuthor?: string | null;
  /** Steering messages queued while the current reply is still being
   *  written: rendered BELOW the in-flight response so they stay at the
   *  bottom of what's visible (and don't scroll off above the growing
   *  text). Promoted to committed rows on delivery. */
  pendingUser?: { id: string; content: string; images?: string[] }[];
  /** 🔊 read-aloud (assistant rows only). Absent = no button. */
  onSpeak?: (key: string, content: string) => void;
  /** Which row is currently speaking (shows a stop affordance). */
  speakingKey?: string | null;
}

/**
 * Transcript time-ordering helper: ascending `seq` (the endpoint's contract),
 * defensive sort so a mis-ordered page never renders out of order.
 */
function sortBySeq(messages: TranscriptMessage[]): TranscriptMessage[] {
  return [...messages].sort((a, b) => a.seq - b.seq);
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/** Whole seconds -> "42 s" / "1 m 05 s" for the thought-duration line. */
function formatDuration(secs: number): string {
  if (secs < 60) return `${secs} s`;
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return s ? `${m} m ${String(s).padStart(2, '0')} s` : `${m} min`;
}

function formatFullTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString([], {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Up-to-two-character initials from a participant label; fallback marker. */
function initials(author: string | null): string {
  if (!author) return '?';
  const parts = author.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/**
 * Read-only chat transcript (issue #43): one row per message with avatar,
 * author, explicit role badge (You / Agent), timestamp, and content.
 * `kind` from the backend is verbatim (`user_message` / `assistant_message`);
 * anything unexpected degrades to the neutral (user) rendering rather than
 * crashing — the endpoint is the filter authority.
 */
export function MessageList({ messages, onPin, targetSeq, onOpenLedger, streaming, streamingAuthor, pendingUser, onSpeak, speakingKey }: MessageListProps) {
  const [viewing, setViewing] = useState<LedgerAttachment | null>(null);
  if (messages.length === 0 && !streaming && !(pendingUser && pendingUser.length > 0)) {
    return (
      <p className={styles.empty} role="status">
        No messages yet — the conversation will appear here.
      </p>
    );
  }

  // Pair tool rows by call_id (issue #113) and collapse each consecutive
  // run of tool rows into ONE heartbeat line in the transcript ("✓ N tools
  // called") — the details live in the context dock's ledger, not the
  // prose (user, 2026-12-26: no individual tool cards in the chat).
  const sorted = sortBySeq(messages);
  const callByCallId = new Map<string, TranscriptMessage>();
  const pairedCallSeqs = new Set<number>();
  for (const message of sorted) {
    if (message.kind === 'tool_call' && message.call_id) {
      callByCallId.set(message.call_id, message);
    }
  }
  for (const message of sorted) {
    if (message.kind === 'tool_result' && message.call_id) {
      const call = callByCallId.get(message.call_id);
      if (call) pairedCallSeqs.add(call.seq);
    }
  }

  type RenderItem =
    | { type: 'message'; message: TranscriptMessage }
    | { type: 'toolGroup'; key: string; calls: number; failed: number; name: string };
  const items: RenderItem[] = [];
  let group: TranscriptMessage[] = [];
  const flushGroup = () => {
    if (group.length === 0) return;
    const callIds = new Set<string>();
    let failed = 0;
    let name = 'tool';
    for (const m of group) {
      if (m.call_id) callIds.add(m.call_id);
      const isFail =
        (m.kind === 'tool_result' && m.is_error) ||
        (m.kind === 'tool_call' && !pairedCallSeqs.has(m.seq));
      if (isFail) failed += 1;
      const n = m.tool ?? m.exposed_tool;
      if (n && name === 'tool') name = n;
    }
    items.push({
      type: 'toolGroup',
      key: `tools-${group[0].seq}`,
      calls: Math.max(callIds.size, group.length),
      failed,
      name,
    });
    group = [];
  };
  for (const message of sorted) {
    if (message.kind === 'tool_call' || message.kind === 'tool_result') {
      group.push(message);
    } else {
      flushGroup();
      items.push({ type: 'message', message });
    }
  }
  flushGroup();

  return (
    <ol className={styles.list} aria-label="Chat messages">
      {items.map((item) => {
        if (item.type === 'toolGroup') {
          const label =
            item.failed > 0
              ? `✕ ${item.calls} tool${item.calls === 1 ? '' : 's'} called · ${item.failed} failed`
              : item.calls === 1
                ? `✓ tool “${item.name}” called`
                : `✓ ${item.calls} tools called`;
          return (
            <li key={item.key} className={styles.toolRow}>
              <button
                type="button"
                className={[styles.toolPill, item.failed > 0 ? styles.toolPillErr : '']
                  .filter(Boolean)
                  .join(' ')}
                onClick={onOpenLedger}
                title="Tool details — open the page context ledger"
              >
                {label}
              </button>
            </li>
          );
        }
        const message = item.message;
        const isAgent = message.kind === 'assistant_message';
        const time = formatTime(message.timestamp);
        return (
          <li
            key={message.seq}
            className={[
              styles.row,
              isAgent ? styles.agentRow : styles.userRow,
              message.seq === targetSeq ? styles.rowTarget : '',
            ]
              .filter(Boolean)
              .join(' ')}
            data-seq={message.seq}
          >
            {(onPin && message.content) || (onSpeak && isAgent && message.content) ? (
              <div className={styles.actions}>
                {onPin && message.content && (
                  <button
                    type="button"
                    className={styles.actBtn}
                    title="Pin to margin"
                    aria-label={`Pin this ${isAgent ? 'response' : 'message'} to the margin`}
                    onClick={() => onPin(message)}
                  >
                    ✎ pin
                  </button>
                )}
                {onSpeak && isAgent && message.content && (
                  <button
                    type="button"
                    className={[styles.actBtn, styles.actIcon, speakingKey === String(message.seq) ? styles.speaking : '']
                      .filter(Boolean)
                      .join(' ')}
                    title={speakingKey === String(message.seq) ? 'Stop reading' : 'Read aloud'}
                    aria-label={speakingKey === String(message.seq) ? 'Stop reading' : 'Read aloud'}
                    onClick={() => onSpeak(String(message.seq), message.content ?? '')}
                  >
                    {speakingKey === String(message.seq) ? <StopIcon /> : <SpeakIcon />}
                  </button>
                )}
              </div>
            ) : null}
            <span
              className={[styles.avatar, isAgent ? styles.avatarAgent : styles.avatarUser].join(
                ' '
              )}
              aria-hidden="true"
            >
              {initials(message.author)}
            </span>
            <div className={styles.body}>
              <div className={styles.header}>
                <span className={styles.author}>{message.author ?? 'Unknown'}</span>
                <Badge tone={isAgent ? 'accent' : 'neutral'} className={styles.roleBadge}>
                  {isAgent ? 'Agent' : 'You'}
                </Badge>
                {time && (
                  <time
                    className={styles.timestamp}
                    dateTime={message.timestamp}
                    title={formatFullTimestamp(message.timestamp)}
                  >
                    {time}
                  </time>
                )}
              </div>
              <div className={styles.content}>
                {message.thinking && (
                  <details className={styles.thinkingBlock}>
                    <summary className={styles.toolPill}>
                      {typeof message.thinking_secs === 'number'
                        ? `Thought for ${formatDuration(message.thinking_secs)}`
                        : 'Thinking'}
                    </summary>
                    <div className={styles.thinkingContent}>{message.thinking}</div>
                  </details>
                )}
                {message.content
                  ? isAgent
                    ? <Md text={message.content} />
                    : message.content
                  : // Empty text with reasoning = a turn cut off before the
                    // model produced an answer (a mid-thinking steer/abort),
                    // not a corrupt row — label it honestly, keep the
                    // Thinking block above. Genuine corruption = no content
                    // AND no thinking.
                    message.thinking ? (
                      <span className={styles.thinkingHint}>
                        (interrupted before a reply — steer or send again)
                      </span>
                    ) : (
                      <span className={styles.corrupt}>[unavailable message content]</span>
                    )}
                {message.attachments && message.attachments.length > 0 && (
                  <span className={styles.imageRow}>
                    {message.attachments.map((a) => (
                      <button
                        key={a.id}
                        type="button"
                        className={a.kind === 'image' ? styles.attachThumb : styles.attachDoc}
                        title={a.filename}
                        onClick={() => a.id && setViewing(a)}
                      >
                        {a.kind === 'image' ? (
                          <img src={fileUrl(a.id)} alt={a.filename} loading="lazy" />
                        ) : (
                          <span>📄 {a.filename}</span>
                        )}
                      </button>
                    ))}
                  </span>
                )}
                {message.images && message.images.length > 0 && (
                  <span className={styles.imageRow}>
                    {message.images.map((src, i) => (
                      <a
                        key={i}
                        href={src}
                        target="_blank"
                        rel="noreferrer"
                        className={styles.imageLink}
                      >
                        <img src={src} alt="Attached image" className={styles.image} />
                      </a>
                    ))}
                  </span>
                )}
              </div>
            </div>
          </li>
        );
      })}
      {streaming && (
        <li className={[styles.row, styles.agentRow, styles.streamingRow].join(' ')} aria-live="polite">
          <span className={[styles.avatar, styles.avatarAgent].join(' ')} aria-hidden="true">
            {initials(streamingAuthor ?? 'Octave')}
          </span>
          <div className={styles.body}>
            <div className={styles.header}>
              <span className={styles.author}>{streamingAuthor ?? 'Octave'}</span>
              <Badge tone="accent" className={styles.roleBadge}>
                Agent
              </Badge>
              {streaming.startedAt && (
                <ElapsedClock startedAt={streaming.startedAt} />
              )}
            </div>
            {streaming.cards && streaming.cards.length > 0 && (
              <div className={styles.activity} aria-live="polite">
                {(() => {
                  const running = [...streaming.cards].reverse().find((c) => !c.done);
                  return running ? (
                    <span className={styles.toolPill}>⚙ {running.name}…</span>
                  ) : null;
                })()}
                {(() => {
                  const done = streaming.cards!.filter((c) => c.done).length;
                  if (!done) return null;
                  const failed = streaming.cards!.filter((c) => c.isError).length;
                  return (
                    <span
                      className={[
                        styles.toolPill,
                        failed ? styles.toolPillErr : '',
                      ]
                        .filter(Boolean)
                        .join(' ')}
                    >
                      {failed
                        ? `✕ ${done} tool${done === 1 ? '' : 's'} · ${failed} failed`
                        : `✓ ${done} tool${done === 1 ? '' : 's'} called`}
                    </span>
                  );
                })()}
              </div>
            )}
            {streaming.thinkingArchived &&
              streaming.thinkingArchived.length > 0 &&
              streaming.thinkingArchived.map((seg, i) => (
                <details key={i} className={styles.thinkingBlock}>
                  <summary>Thinking</summary>
                  <div className={styles.thinkingContent}>{seg}</div>
                </details>
              ))}
            {/* Steer rows land BETWEEN thinking blocks while the agent is
                still thinking — but BELOW the reply once text has started. */}
            {!streaming.text && pendingUser && pendingUser.length > 0 && pendingUser.map((p) => (
              <span key={p.id} style={{ display: 'contents' }}>
                <PendingUserRow p={p} />
              </span>
            ))}
            {streaming.thinking && !streaming.text && (
              <details className={styles.thinkingBlock} open>
                <summary>Thinking…</summary>
                <div className={styles.thinkingContent}>{streaming.thinking}</div>
              </details>
            )}
            {streaming.text ? (
              <Md text={streaming.text} />
            ) : (
              !streaming.thinking && <span className={styles.thinkingHint}>thinking…</span>
            )}
            {streaming.text && pendingUser && pendingUser.length > 0 && pendingUser.map((p) => (
              <span key={`post-${p.id}`} style={{ display: 'contents' }}>
                <PendingUserRow p={p} />
              </span>
            ))}
          </div>
        </li>
      )}
      {viewing && <FileLightbox file={viewing} onClose={() => setViewing(null)} />}
      {!streaming && pendingUser?.map((p) => <PendingUserRow key={p.id} p={p} />)}
    </ol>
  );
}
