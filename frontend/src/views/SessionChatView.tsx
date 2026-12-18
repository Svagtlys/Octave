import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { ApiError } from '../lib/api/client';
import { fetchLatestMessages, fetchOlderMessages } from '../lib/api/sessions';
import type { TranscriptMessage, ToolCallResult } from '../lib/api/sessions';
import {
  fetchSessionAgents,
  listAgents,
  setSessionAgent,
  type AgentDefinition,
  type SessionAgent,
} from '../lib/api/agents';
import { fetchFleetTools } from '../lib/api/mcpTools';
import type { FleetTool } from '../lib/api/mcpTools';
import { useSessionSocket, type FrameSink, type SocketFrame } from '../lib/api/useSessionSocket';
import {
  applyPiEnvelope,
  EMPTY_PI_TURN,
  type PiEnvelope,
  type PiTurnState,
} from '../lib/chat/piTranscript';
import { MessageList } from '../components/chat/MessageList';
import { ChatInput } from '../components/chat/ChatInput';
import { ToolCallCard } from '../components/chat/ToolCallCard';
import { PiDialog } from '../components/chat/PiDialog';
import { ToolCallModal } from '../components/chat/ToolCallModal';
import { ConversationList } from '../components/chat/ConversationList';
import { useConversations } from '../lib/api/useConversations';
import { Badge, Button, Select } from '../components/ui';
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
  // !tool autocomplete fleet snapshot + open modal (issue #113).
  const [fleetTools, setFleetTools] = useState<FleetTool[]>([]);
  const [modalTool, setModalTool] = useState<FleetTool | null>(null);
  // Agent selection (issue #187): the picker is active while the transcript
  // is empty AND the roster has no instances; once one exists the chat is
  // locked to its roster and a read-only chip names the serving agent.
  const [agentDefs, setAgentDefs] = useState<AgentDefinition[]>([]);
  const [roster, setRoster] = useState<SessionAgent[]>([]);
  const [chosenAgentId, setChosenAgentId] = useState<string | null>(null);
  const [agentChoiceError, setAgentChoiceError] = useState<string | null>(null);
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

  // Agent picker data (issue #187): definitions once; the roster refetches
  // on open and after each turn settles, closing the join-spawn race (the
  // roster was previously fetched once on open, before spawn-on-first-
  // message). Failure degrades to an empty list rather than blocking chat.
  const refreshRoster = useCallback(() => {
    fetchSessionAgents(sessionId)
      .then(setRoster)
      .catch(() => setRoster([]));
  }, [sessionId]);
  useEffect(() => {
    setChosenAgentId(null);
    setAgentChoiceError(null);
    let cancelled = false;
    listAgents()
      .then((defs) => {
        if (!cancelled) setAgentDefs(defs.filter((d) => d.status === 'active'));
      })
      .catch(() => {
        if (!cancelled) setAgentDefs([]);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, refreshRoster]);

  // Fleet snapshot for the composer autocomplete (issue #113): one request
  // per chat open; failure degrades to no suggestions rather than blocking.
  useEffect(() => {
    let cancelled = false;
    fetchFleetTools()
      .then((tools) => {
        if (!cancelled) setFleetTools(tools);
      })
      .catch(() => {
        if (!cancelled) setFleetTools([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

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
        // The turn spawned the roster (join-spawn race, issue #187): settle
        // the locked chip now that the spawn has definitely happened.
        refreshRosterRef.current?.();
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
  const refreshRosterRef = useRef(refreshRoster);
  useEffect(() => {
    refreshRosterRef.current = refreshRoster;
  }, [refreshRoster]);

  // POST response appends the committed card immediately; the hub echo
  // dedupes by seq (issue #113).
  const handleToolResult = useCallback(
    (result: ToolCallResult) => {
      if (messagesRef.current.some((m) => m.seq === result.seq)) return;
      applyMessages((prev) =>
        [
          ...prev,
          {
            seq: result.seq,
            kind: 'tool_result',
            author: 'You',
            content: result.content,
            call_id: result.call_id,
            server_id: result.server_id,
            tool: result.tool,
            arguments: result.arguments,
            is_error: result.is_error,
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
      // (Re)settle the agent roster on every open (issue #187).
      refreshRoster();
    }
  }, [status, loadLatest, refreshRoster]);

  const handleAgentChange = useCallback(
    (value: string) => {
      setAgentChoiceError(null);
      setChosenAgentId(value);
      void setSessionAgent(sessionId, value).catch(() => {
        setAgentChoiceError("Couldn't set the agent. Try again.");
      });
    },
    [sessionId]
  );

  const handleSend = useCallback(
    (text: string) => {
      setError(null);
      sendUserMessage(text);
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
          },
        ]);
      }
    },
    [sendUserMessage, piMode, applyMessages]
  );

  // Conversation-history panel (issue #46): the list survives the
  // transcript's loading/error states, so the early returns moved inside
  // the chat column below.
  const navigate = useNavigate();
  const conversations = useConversations();

  const handleSelect = useCallback(
    (id: string) => {
      if (id !== sessionId) {
        void navigate({ to: '/sessions/$sessionId', params: { sessionId: id } });
      }
    },
    [navigate, sessionId]
  );

  // Prefill the picker from the session's stored choice (issue #187): the
  // conversation list carries sessions.agent_id once loaded.
  useEffect(() => {
    const stored = conversations.sessions.find((s) => s.id === sessionId)?.agent_id;
    if (stored) setChosenAgentId(stored);
  }, [sessionId, conversations.sessions]);

  const handleNew = useCallback(() => {
    void conversations.create().then((id) => {
      if (id) void navigate({ to: '/sessions/$sessionId', params: { sessionId: id } });
    });
  }, [conversations, navigate]);

  const handleConfirmDelete = useCallback(
    async (id: string) => {
      try {
        const next = await conversations.remove(id);
        // Only the open conversation navigates; deleting another row is a
        // pure list edit. remove() throws on failure, so we never navigate
        // a failed delete.
        if (id === sessionId) {
          void navigate(
            next
              ? { to: '/sessions/$sessionId', params: { sessionId: next.id } }
              : { to: '/sessions' }
          );
        }
      } catch {
        // Inline error already set by the hook.
      }
    },
    [conversations, navigate, sessionId]
  );

  return (
    <div className={styles.layout}>
      <div className={styles.panelColumn}>
        <ConversationList
          conversations={conversations}
          activeId={sessionId}
          onSelect={handleSelect}
          onNew={handleNew}
          onConfirmDelete={(id) => void handleConfirmDelete(id)}
        />
      </div>
      <div className={styles.chatColumn}>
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
            {roster.length > 0 && (
              <div className={styles.agentHeader} role="status">
                <Badge tone="accent">🤖 {roster[0].agent_name}</Badge>
              </div>
            )}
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
            <MessageList messages={messages} />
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
              {messages.length === 0 && roster.length === 0 && (
                <div className={styles.agentPicker}>
                  <label htmlFor="chat-agent-select">Agent</label>
                  <Select
                    id="chat-agent-select"
                    value={chosenAgentId ?? undefined}
                    placeholder="Default (Octave)"
                    options={agentDefs.map((d) => ({ value: d.id, label: d.name }))}
                    onValueChange={handleAgentChange}
                  />
                  {agentChoiceError && (
                    <p className={styles.inlineError} role="alert">
                      {agentChoiceError}
                    </p>
                  )}
                </div>
              )}
              <ChatInput
                onSend={handleSend}
                disabled={status !== 'open'}
                tools={fleetTools}
                onToolSelected={setModalTool}
              />
              {piMode && awaitingReply && (
                <Button variant="ghost" size="sm" onClick={() => sendPiAbort()}>
                  Stop
                </Button>
              )}
              <ToolCallModal
                open={modalTool !== null}
                sessionId={sessionId}
                tool={modalTool}
                onClose={() => setModalTool(null)}
                onResult={handleToolResult}
              />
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
    </div>
  );
}
