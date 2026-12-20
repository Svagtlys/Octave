import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { ApiError } from '../lib/api/client';
import { fetchLatestMessages, fetchOlderMessages } from '../lib/api/sessions';
import type { TranscriptMessage } from '../lib/api/sessions';
import {
  useSessionSocket,
  type FrameSink,
  type ImageAttachment,
  type SocketFrame,
} from '../lib/api/useSessionSocket';
import {
  applyPiEnvelope,
  EMPTY_PI_TURN,
  type PiEnvelope,
  type PiTurnState,
} from '../lib/chat/piTranscript';
import { MessageList } from '../components/chat/MessageList';
import {
  composeWithCitations,
  createMargin,
  type MarginNoteT,
} from '../lib/api/margins';
import MarginNotesPanel from '../components/chat/MarginNotesPanel';
import ContextDock from '../components/chat/ContextDock';
import SideRail from '../components/layout/SideRail';
import { ChatInput } from '../components/chat/ChatInput';
import { ToolCallCard } from '../components/chat/ToolCallCard';
import { PiDialog } from '../components/chat/PiDialog';
import { useConversations } from '../lib/api/useConversations';
import { fetchNotebooks } from '../lib/api/notebooks';
import { PINNED_EVENT } from '../components/layout/RibbonRail';
import { Button, Select } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import { fetchDevices, type Device } from '../lib/api/devices';
import { setSessionRuntimeHost, setSessionPinned } from '../lib/api/sessions';
import styles from './SessionChatView.module.css';

type LoadState = 'loading' | 'ready' | 'error';

interface ToolCardState {
  callId: string;
  name: string;
  round: number;
  index: number;
  arguments: string;
  content: string | null;
  is_error: boolean;
  done: boolean;
}

interface ProvisionalState {
  thinking: string;
  text: string;
  cards: ToolCardState[];
}

const EMPTY_PROVISIONAL: ProvisionalState = { thinking: '', text: '', cards: [] };

// Locally-committed pi transcript rows sort after every server seq; the
// Phase-3 ingest hook backfills authoritative rows (then a reload replaces
// these with server truth).
const LOCAL_SEQ_BASE = 1_000_000_000;

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "This session doesn't exist.";
    if (error.status === 403) return "You don't have access to this session.";
    return `Couldn't load messages (${error.status}).`;
  }
  return "Couldn't reach the server.";
}

export interface SessionChatViewProps {
  sessionId: string;
}

/**
 * Chat transcript view with a live composer (issues #43 + #44). Opens at the
 * NEWEST page and pages backward; sends go over the session WebSocket and
 * render via the hub echo (every rendered row carries a server seq — no
 * optimistic state). "Agent is thinking…" shows between send and reply.
 */
export default function SessionChatView({ sessionId }: SessionChatViewProps) {
  const [state, setState] = useState<LoadState>('loading');
  const [error, setError] = useState<string | null>(null);
  const [messages, setMessages] = useState<TranscriptMessage[]>([]);
  const [prevCursor, setPrevCursor] = useState<number | null>(null);
  const [prepending, setPrepending] = useState(false);
  const [awaitingReply, setAwaitingReply] = useState(false);
  const [provisional, setProvisional] = useState<ProvisionalState>(EMPTY_PROVISIONAL);
  // pi runtime dialect (swap P1-8): runtime mode learned from the joined
  // ack; ephemeral turn state lives in the pure reducer's PiTurnState.
  const [piMode, setPiMode] = useState(false);
  const [piTurn, setPiTurn] = useState<PiTurnState>(EMPTY_PI_TURN);
  const piTurnRef = useRef<PiTurnState>(EMPTY_PI_TURN);
  const localSeqRef = useRef(LOCAL_SEQ_BASE);
  // Guards against out-of-order responses and setState-after-unmount when
  // the sessionId changes mid-flight.
  const requestRef = useRef(0);
  // Ref mirror of the transcript so the WS frame sink never sees a stale
  // closure (the hook installs the sink once per connection).
  const messagesRef = useRef<TranscriptMessage[]>([]);

  const applyMessages = useCallback(
    (updater: (prev: TranscriptMessage[]) => TranscriptMessage[]) => {
      messagesRef.current = updater(messagesRef.current);
      setMessages(messagesRef.current);
    },
    []
  );

  // Newest page (mount / session switch / retry / reconnect): replaces the list.
  const loadLatest = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setError(null);
    fetchLatestMessages(sessionId)
      .then((page) => {
        if (requestRef.current !== requestId) return;
        applyMessages(() => page.items);
        setPrevCursor(page.prev_cursor);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setError(describeError(err));
        setState('error');
      });
  }, [sessionId, applyMessages]);

  useEffect(() => {
    messagesRef.current = [];
    setMessages([]);
    setPrevCursor(null);
    setAwaitingReply(false);
    setProvisional(EMPTY_PROVISIONAL);
    piTurnRef.current = EMPTY_PI_TURN;
    setPiTurn(EMPTY_PI_TURN);
    localSeqRef.current = LOCAL_SEQ_BASE;
    hasOpenedRef.current = false;
    loadLatest();
  }, [loadLatest]);

  // Older page: prepends above the current window; the newest messages
  // stay anchored at the bottom.
  const loadOlder = useCallback(async () => {
    if (prevCursor === null || prepending) return;
    setPrepending(true);
    const requestId = requestRef.current;
    try {
      const page = await fetchOlderMessages(sessionId, prevCursor);
      // sessionId changed (or a reload started) while the page was in
      // flight — dropping it keeps the list consistent with its cursor.
      if (requestRef.current !== requestId) return;
      applyMessages((prev) => [...page.items, ...prev]);
      setPrevCursor(page.prev_cursor);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setPrepending(false);
    }
  }, [sessionId, prevCursor, prepending, applyMessages]);

  // Latest-callback pattern: the sink lives in a ref the hook reads per
  // frame, so re-renders never re-open the socket.
  const handleFrame = useCallback(
    (frame: SocketFrame) => {
      if (frame.type === 'joined') {
        setPiMode(frame.runtime === 'pi');
        return;
      }
      if (frame.type === 'pi_status') {
        piTurnRef.current = {
          ...piTurnRef.current,
          harness: (frame.state as PiTurnState['harness']) ?? 'idle',
          crashInfo: frame.crash_info ?? null,
        };
        setPiTurn(piTurnRef.current);
        if (frame.state === 'crashed' || frame.state === 'failed') {
          setAwaitingReply(false);
        }
        return;
      }
      if (frame.type === 'pi_event') {
        const env = frame.event as unknown as PiEnvelope;
        if (env.t === 'settled') {
          // Commit the streamed text as a local transcript row (no server
          // echo exists in pi mode until the Phase-3 ingest hook).
          const text = piTurnRef.current.text;
          piTurnRef.current = { ...piTurnRef.current, thinking: '', text: '', dialog: null };
          setPiTurn(piTurnRef.current);
          setAwaitingReply(false);
          if (text.trim()) {
            const seq = ++localSeqRef.current;
            applyMessages((prev) => [
              ...prev,
              {
                seq,
                kind: 'assistant_message',
                author: 'Agent',
                content: text,
                timestamp: new Date().toISOString(),
              },
            ]);
          }
          return;
        }
        if (env.t === 'ui_request') {
          setAwaitingReply(false); // the run is blocked on the user anyway
        }
        piTurnRef.current = applyPiEnvelope(piTurnRef.current, env);
        setPiTurn(piTurnRef.current);
        return;
      }
      if (frame.type === 'error') {
        setError(frame.error || 'The agent run failed.');
        setAwaitingReply(false);
        setProvisional(EMPTY_PROVISIONAL);
        return;
      }
      if (frame.type === 'stream_thinking') {
        setProvisional((p) => ({ ...p, thinking: p.thinking + frame.delta }));
        return;
      }
      if (frame.type === 'stream_text') {
        setProvisional((p) => ({ ...p, text: p.text + frame.delta }));
        return;
      }
      if (frame.type === 'stream_tool_start') {
        setProvisional((p) => ({
          ...p,
          cards: [
            ...p.cards,
            {
              callId: frame.call_id,
              name: frame.name,
              round: frame.round,
              index: frame.index,
              arguments: '',
              content: null,
              is_error: false,
              done: false,
            },
          ],
        }));
        return;
      }
      if (frame.type === 'stream_tool_args') {
        setProvisional((p) => ({
          ...p,
          cards: p.cards.map((card) =>
            card.round === frame.round && card.index === frame.index
              ? { ...card, arguments: card.arguments + frame.arguments }
              : card
          ),
        }));
        return;
      }
      if (frame.type === 'stream_tool_result') {
        setProvisional((p) => ({
          ...p,
          cards: p.cards.map((card) =>
            card.callId === frame.call_id
              ? { ...card, content: frame.content, is_error: frame.is_error, done: true }
              : card
          ),
        }));
        return;
      }
      if (frame.type !== 'event') return;
      const isChat =
        frame.kind === 'user_message' ||
        frame.kind === 'assistant_message' ||
        frame.kind === 'tool_call' ||
        frame.kind === 'tool_result';
      if (!isChat) return; // system frames are not transcript rows.
      if (frame.kind === 'assistant_message') {
        setAwaitingReply(false);
        setProvisional((p) => ({ ...p, thinking: '', text: '' })); // reconcile: committed row wins (Decision 5)
      }
      if (messagesRef.current.some((m) => m.seq === frame.seq)) return; // dedupe
      applyMessages((prev) =>
        [
          ...prev,
          {
            seq: frame.seq,
            kind: frame.kind,
            author: frame.author,
            content: frame.content,
            ...(frame.kind === 'tool_result'
              ? {
                  call_id: frame.call_id,
                  server_id: frame.server_id,
                  tool: frame.tool,
                  arguments: frame.arguments,
                  is_error: frame.is_error,
                }
              : {}),
            // Echo frames carry no timestamp (design Decision 6); reload
            // restores authoritative values from the transcript API.
            timestamp: new Date().toISOString(),
          },
        ].sort((a, b) => a.seq - b.seq)
      );
    },
    [applyMessages]
  );
  const frameSinkRef = useRef<FrameSink | null>(null);
  useEffect(() => {
    frameSinkRef.current = handleFrame;
  }, [handleFrame]);

  const { status, sendUserMessage, sendPiAbort, respondPiUi } = useSessionSocket(
    sessionId,
    frameSinkRef
  );

  // Reconnect resync (Decision 7): a non-open -> open transition after the
  // first open re-fetches the newest page to recover events missed offline.
  const prevStatusRef = useRef(status);
  const hasOpenedRef = useRef(false);
  useEffect(() => {
    const was = prevStatusRef.current;
    prevStatusRef.current = status;
    if (status === 'open') {
      if (hasOpenedRef.current && was !== 'open') loadLatest();
      hasOpenedRef.current = true;
    }
  }, [status, loadLatest]);

  // D5 desktop chrome: margin notes + ref tray + drawers (edge tabs below
  // the docking breakpoints; panels are in-flow above them via CSS).
  const [marginRefs, setMarginRefs] = useState<MarginNoteT[]>([]);
  const [marginOpen, setMarginOpen] = useState(false);
  const [dockOpen, setDockOpen] = useState(false);
  // Only mount the docked panels when their breakpoint is active, so
  // narrow viewports (and jsdom) don't carry duplicate page chrome.
  const [wide, setWide] = useState(() =>
    typeof window.matchMedia === 'function'
      ? window.matchMedia('(min-width: 1400px)').matches
      : false
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(min-width: 1400px)');
    const onChange = (e: MediaQueryListEvent) => setWide(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const toggleCite = useCallback((note: MarginNoteT) => {
    setMarginRefs((prev) =>
      prev.some((r) => r.id === note.id)
        ? prev.filter((r) => r.id !== note.id)
        : [...prev, note]
    );
  }, []);

  const handlePinToMargin = useCallback(
    (m: TranscriptMessage) => {
      if (!m.content) return;
      createMargin(sessionId, m.content, 'pin', m.seq)
        .then((row) => setMarginRefs((prev) => (prev.some((r) => r.id === row.id) ? prev : [...prev, row])))
        .catch(() => undefined);
      setMarginOpen(true);
    },
    [sessionId]
  );

  const handleSend = useCallback(
    (rawText: string, images: ImageAttachment[] = []) => {
      setError(null);
      const text = composeWithCitations(marginRefs, rawText);
      sendUserMessage(text, images);
      setMarginRefs([]);
      setProvisional(EMPTY_PROVISIONAL);
      piTurnRef.current = { ...EMPTY_PI_TURN, harness: piTurnRef.current.harness };
      setPiTurn(piTurnRef.current);
      setAwaitingReply(true);
      if (piMode) {
        // No server echo in pi mode: render the user's row immediately
        // (Phase-3 ingest replaces the transcript source later).
        const seq = ++localSeqRef.current;
        applyMessages((prev) => [
          ...prev,
          {
            seq,
            kind: 'user_message',
            author: 'You',
            content: text,
            timestamp: new Date().toISOString(),
            images: images.length > 0 ? images.map((img) => img.previewUrl) : undefined,
          },
        ]);
      }
    },
    [sendUserMessage, piMode, applyMessages, marginRefs]
  );

  // Page header data (Notebook UI): the summary carries title/notebook/pin;
  // notebook names come once for the breadcrumb. The list hook survives the
  // transcript's loading/error states and refreshes after pin changes.
  const navigate = useNavigate();
  const conversations = useConversations();
  const auth = useAuth();
  const summary = conversations.sessions.find((c) => c.id === sessionId);
  const [notebookNames, setNotebookNames] = useState<Record<string, string>>({});

  useEffect(() => {
    fetchNotebooks()
      .then((list) =>
        setNotebookNames(Object.fromEntries(list.map((n) => [n.id, n.name]))),
      )
      .catch(() => undefined); // breadcrumb degrades to just "page"
  }, []);

  const [pinBusy, setPinBusy] = useState(false);
  const handlePinToggle = useCallback(() => {
    if (!summary || pinBusy) return;
    setPinBusy(true);
    setSessionPinned(summary.id, !summary.pinned)
      .then(() => {
        window.dispatchEvent(new Event(PINNED_EVENT));
        conversations.refresh();
      })
      .catch(() => undefined)
      .finally(() => setPinBusy(false));
  }, [summary, pinBusy, conversations]);

  // "Runs on" picker: where THIS chat's pi executes. Only meaningful
  // while the chat is unused (its transcript lives on the chosen
  // machine); the backend 409s any move after the first message.
  const [myDevices, setMyDevices] = useState<Device[]>([]);
  const [hostOverride, setHostOverride] = useState<string | null | undefined>(undefined);
  const hostValue = hostOverride !== undefined ? hostOverride : summary?.runtime_host ?? null;

  useEffect(() => {
    void (async () => {
      const me = auth.user;
      if (!me) return;
      try {
        const all = await fetchDevices();
        setMyDevices(all.filter((d) => d.user_id === me.id));
      } catch {
        /* devices are optional infrastructure */
      }
    })();
  }, [auth.user]);

  const handleHostChange = useCallback(
    (value: string) => {
      const next = value === 'server' ? null : value;
      setHostOverride(next);
      void setSessionRuntimeHost(sessionId, next).catch(() => {
        /* already running or used: keep the old badge truthful */
        conversations.refresh();
      });
    },
    [sessionId, conversations]
  );

  const pinnedPages = conversations.sessions.filter((c) => c.pinned);

  return (
    <div className={styles.layout}>
      <button
        type="button"
        className={styles.edgeTabMargin}
        aria-label="Open margin"
        onClick={() => setMarginOpen(true)}
      >
        ✎ margin
      </button>
      <MarginNotesPanel
        sessionId={sessionId}
        open={marginOpen}
        onClose={() => setMarginOpen(false)}
        citedIds={new Set(marginRefs.map((r) => r.id))}
        onToggleCite={toggleCite}
      />
      <div className={styles.chatColumn}>
        <header className={styles.pageHeader}>
          <button
            type="button"
            className={styles.crumbsBack}
            onClick={() =>
              void navigate(
                summary?.notebook_id
                  ? { to: '/n/$notebookId', params: { notebookId: summary.notebook_id } }
                  : { to: '/' },
              )
            }
          >
            ← {summary?.notebook_id
              ? (notebookNames[summary.notebook_id] ?? 'notebook')
              : 'contents'}
          </button>
          <div className={styles.titleRow}>
            <h1 className={styles.pageTitle}>{summary?.title ?? 'Untitled page'}</h1>
            <button
              type="button"
              className={`${styles.pinBtn} ${summary?.pinned ? styles.pinBtnOn : ''}`}
              aria-pressed={Boolean(summary?.pinned)}
              disabled={pinBusy || !summary}
              onClick={handlePinToggle}
            >
              {summary?.pinned ? '★ pinned' : '☆ pin page'}
            </button>
          </div>
        </header>
        {state === 'loading' && (
          <p className={styles.status} role="status">
            Loading transcript…
          </p>
        )}
        {state === 'error' && messages.length === 0 && (
          <div className={styles.errorBox}>
            <p role="alert">{error}</p>
            <Button variant="secondary" size="sm" onClick={loadLatest}>
              Retry
            </Button>
          </div>
        )}
        {state === 'ready' && (
          <>
            {prevCursor !== null && (
              <div className={styles.loadMore}>
                <Button variant="ghost" size="sm" onClick={loadOlder} disabled={prepending}>
                  {prepending ? 'Loading…' : 'Load older messages'}
                </Button>
              </div>
            )}
            {error && (
              <p className={styles.inlineError} role="alert">
                {error}
              </p>
            )}
            {piMode && piTurn.harness === 'crashed' && (
              <p className={styles.inlineError} role="alert">
                Harness offline — send a message to resume.
                {piTurn.crashInfo ? ` (${piTurn.crashInfo})` : ''}
              </p>
            )}
            {piMode && piTurn.harness === 'spawning' && (
              <p className={styles.status} role="status">
                Starting harness…
              </p>
            )}
            {piMode && piTurn.retryNote && (
              <p className={styles.status} role="status">
                {piTurn.retryNote}
              </p>
            )}
            {piMode && piTurn.compactionNote && (
              <p className={styles.status} role="status">
                {piTurn.compactionNote}
              </p>
            )}
            <MessageList messages={messages} onPin={handlePinToMargin} />
            {awaitingReply &&
              !provisional.thinking &&
              !provisional.text &&
              !piTurn.thinking &&
              !piTurn.text && (
              <p className={styles.thinking} role="status">
                Agent is thinking…
              </p>
            )}
            {(provisional.thinking || provisional.text || piTurn.thinking || piTurn.text) && (
              <div className={styles.streaming} role="status" aria-live="polite">
                {(provisional.thinking || piTurn.thinking) && (
                  <details
                    className={styles.thinkingBlock}
                    open={!provisional.text && !piTurn.text}
                  >
                    <summary>Thinking…</summary>
                    <div className={styles.thinkingContent}>{provisional.thinking || piTurn.thinking}</div>
                  </details>
                )}
                <div className={styles.streamingText}>{provisional.text || piTurn.text}</div>
              </div>
            )}
            {(provisional.cards.length > 0 || piTurn.cards.length > 0) && (
              <div className={styles.toolCards}>
                {provisional.cards.map((card) => (
                  <ToolCallCard
                    key={card.callId}
                    name={card.name}
                    status={card.done ? (card.is_error ? 'error' : 'done') : 'calling'}
                    arguments={card.arguments}
                    output={card.content}
                  />
                ))}
                {piTurn.cards.map((card) => (
                  <ToolCallCard
                    key={`pi-${card.callId}`}
                    name={card.name}
                    status={card.done ? (card.isError ? 'error' : 'done') : 'calling'}
                    arguments={card.args}
                    output={card.done || card.output ? card.output + (card.outputTruncated ? '\n…truncated' : '') : null}
                  />
                ))}
              </div>
            )}
            <div className={styles.composerArea}>
              {myDevices.length > 0 && messages.length === 0 && !awaitingReply && (
                <div className={styles.hostRow}>
                  <span className={styles.hostLabel}>Runs on</span>
                  <Select
                    options={[
                      { value: 'server', label: 'This server' },
                      ...myDevices.map((d) => ({
                        value: d.name,
                        label: d.online ? d.name : `${d.name} (offline)`,
                      })),
                    ]}
                    value={hostValue ?? 'server'}
                    onValueChange={handleHostChange}
                  />
                  <span className={styles.hostHint}>Pick before the first message</span>
                </div>
              )}
              {marginRefs.length > 0 && (
                <div className={styles.refTray} aria-label="Citing from the margin">
                  {marginRefs.map((r) => (
                    <span key={r.id} className={styles.refChip}>
                      ❝ {r.body.slice(0, 46)}
                      <button
                        type="button"
                        aria-label="Stop citing"
                        onClick={() => toggleCite(r)}
                      >
                        ✕
                      </button>
                    </span>
                  ))}
                </div>
              )}
              <div className={styles.composerRow}>
                {piMode && awaitingReply && (
                  <Button variant="ghost" size="sm" onClick={() => sendPiAbort()}>
                    Stop
                  </Button>
                )}
                <ChatInput onSend={handleSend} disabled={status !== 'open'} />
              </div>
              <PiDialog
                dialog={piTurn.dialog}
                onAnswer={(answer) => {
                  if (piTurn.dialog) void respondPiUi(piTurn.dialog.id, answer);
                }}
              />
              {status !== 'open' && (
                <p className={styles.disconnected} role="status">
                  Disconnected — retrying…
                </p>
              )}
            </div>
          </>
        )}
      </div>
      <button
        type="button"
        className={styles.edgeTabDock}
        aria-label="Open page context"
        onClick={() => setDockOpen(true)}
      >
        ⋯ page
      </button>
      {(wide || dockOpen) && (
        <>
          <ContextDock
            session={summary}
            running={awaitingReply}
            connected={status === 'open'}
            open={dockOpen}
            onClose={() => setDockOpen(false)}
          />
          <SideRail pinnedPages={pinnedPages} />
        </>
      )}
    </div>
  );
}
