import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { PaletteIcon, PinIcon, QuoteIcon, XIcon } from '../components/ui/icons';import { useNavigate } from '@tanstack/react-router';
import { ApiError } from '../lib/api/client';
import { fetchLatestMessages, fetchOlderMessages, updateSession } from '../lib/api/sessions';
import type { TranscriptMessage } from '../lib/api/sessions';
import {
  DocAttachment,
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
} from '../lib/api/margins';
import { useShellChrome } from '../components/layout/ShellChrome';
import { ChatInput } from '../components/chat/ChatInput';
import { ToolTrace } from '../components/chat/ToolTrace';
import { PiDialog } from '../components/chat/PiDialog';
import { CollabStyleModal } from '../components/notebook/CollabStyleModal';
import { useConversations } from '../lib/api/useConversations';
import { useReadAloud } from '../lib/useReadAloud';
import { listVoices, type VoiceOption } from '../lib/api/speech';
import { fetchNotebooks } from '../lib/api/notebooks';
import { listAgents, type AgentDefinition } from '../lib/api/agents';
import { setSessionAgent } from '../lib/api/sessions';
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

/** A steering message sent while a run is in flight. Rendered BELOW the
 *  in-flight reply until pi's queue_update confirms delivery, then promoted
 *  to a committed user row. */
interface PendingUserRow {
  id: string;
  content: string;
  images?: string[];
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
  const [titleEdit, setTitleEdit] = useState<string | null>(null);
  // pi runtime dialect (swap P1-8): runtime mode learned from the joined
  // ack; ephemeral turn state lives in the pure reducer's PiTurnState.
  const [piMode, setPiMode] = useState(false);
  const [piTurn, setPiTurn] = useState<PiTurnState>(EMPTY_PI_TURN);
  const piTurnRef = useRef<PiTurnState>(EMPTY_PI_TURN);
  // When the current turn started (for the elapsed-time clock on the
  // streaming row) — "how long has the agent been working?".
  const turnStartedAtRef = useRef<number | null>(null);
  // Steering messages queued mid-run (see PendingUserRow). The ref is the
  // source of truth — frame handlers must not depend on render timing.
  const [pendingSteers, setPendingSteers] = useState<PendingUserRow[]>([]);
  const pendingRef = useRef<PendingUserRow[]>([]);
  const localSeqRef = useRef(LOCAL_SEQ_BASE);
  // Guards against out-of-order responses and setState-after-unmount when
  // the sessionId changes mid-flight.
  const requestRef = useRef(0);
  // Ref mirror of the transcript so the WS frame sink never sees a stale
  // closure (the hook installs the sink once per connection).
  const messagesRef = useRef<TranscriptMessage[]>([]);
  // Pending "load older" anchor: preserve the visible position when rows
  // are prepended above the viewport (see loadOlder + the layout effect).
  const pendingAnchorRef = useRef<{ top: number; height: number } | null>(null);
  // Live assistant bubbles need the bound agent's name before any
  // transcript reload; kept fresh below where agentValue resolves.
  const agentNameRef = useRef('Octave');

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
    // A reload of an already-mounted transcript (the socket reopens after
    // the mobile browser backgrounded us) remounts the scroller — remember
    // where we were so the anchor effect below can restore the position.
    const el = scrollRegionRef.current;
    if (el) {
      pendingAnchorRef.current = { top: el.scrollTop, height: el.scrollHeight };
    }
    setState('loading');
    setError(null);
    fetchLatestMessages(sessionId)
      .then((page) => {
        if (requestRef.current !== requestId) return;
        applyMessages(() => page.items);
        // Focus triggers only apply to events after the page we load —
        // reopening an old chat must not resurrect yesterday's focus.
        // (Assignment, not max: this replaces the transcript, and the
        // ref must follow session switches.)
        lastFocusSeqRef.current = page.items.at(-1)?.seq ?? 0;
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
    pendingRef.current = [];
    setPendingSteers([]);
    piTurnRef.current = EMPTY_PI_TURN;
    turnStartedAtRef.current = null;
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
      // Anchor for the prepend: remember where the user is looking so the
      // layout effect can shift by exactly the prepended height.
      const anchorEl = scrollRegionRef.current;
      if (anchorEl) {
        pendingAnchorRef.current = { top: anchorEl.scrollTop, height: anchorEl.scrollHeight };
      }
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
          // The run is dead: any queued steer never got delivered. Promote
          // it anyway — it IS a committed user row (recorded server-side),
          // and the error banner already says the run failed.
          const stragglers = pendingRef.current;
          if (stragglers.length > 0) {
            pendingRef.current = [];
            setPendingSteers([]);
            applyMessages((prev) => [
              ...prev,
              ...stragglers.map((p) => ({
                seq: ++localSeqRef.current,
                kind: 'user_message' as const,
                author: 'You',
                content: p.content,
                timestamp: new Date().toISOString(),
                ...(p.images ? { images: p.images } : {}),
              })),
            ]);
          }
        } else if (frame.state === 'spawning') {
          // A spawn only happens in service of a prompt — the run is on its
          // way even if this client didn't send it (another tab, refresh).
          setAwaitingReply(true);
        }
        return;
      }
      if (frame.type === 'pi_event') {
        const env = frame.event as unknown as PiEnvelope;
        if (env.t === 'queue') {
          // pi's pending-message queue is the delivery receipt for steers:
          // when a queued message is injected into context, pi emits a
          // queue_update with it REMOVED. That is the moment the steer row
          // becomes a committed row (placed exactly where it was delivered).
          const queued = (Array.isArray(env.steering) ? env.steering : []).map(
            String
          );
          const prev = pendingRef.current;
          const remaining: PendingUserRow[] = [];
          const delivered: PendingUserRow[] = [];
          for (const p of prev) {
            // pi may have stamped the message (e.g. [ctx: …] datetime
            // prefix), so match exact-or-suffix, consuming each queue entry
            // once (duplicate texts are possible).
            const idx = queued.findIndex(
              (q) => q === p.content || q.endsWith(p.content)
            );
            if (idx >= 0) {
              remaining.push(p);
              queued.splice(idx, 1);
            } else {
              delivered.push(p);
            }
          }
          if (delivered.length > 0) {
            pendingRef.current = remaining;
            setPendingSteers(remaining);
            applyMessages((rows) => [
              ...rows,
              ...delivered.map((p) => ({
                seq: ++localSeqRef.current,
                kind: 'user_message' as const,
                author: 'You',
                content: p.content,
                timestamp: new Date().toISOString(),
                ...(p.images ? { images: p.images } : {}),
              })),
            ]);
          }
          return;
        }
        if (env.t === 'settled') {
          // Defensive: a queued steer that never got its delivery receipt
          // must not linger under the composer — promote it before the
          // run's final row lands (correct order: steer, then response).
          const stragglers = pendingRef.current;
          if (stragglers.length > 0) {
            pendingRef.current = [];
            setPendingSteers([]);
            applyMessages((prev) => [
              ...prev,
              ...stragglers.map((p) => ({
                seq: ++localSeqRef.current,
                kind: 'user_message' as const,
                author: 'You',
                content: p.content,
                timestamp: new Date().toISOString(),
                ...(p.images ? { images: p.images } : {}),
              })),
            ]);
          }
          // Commit the streamed text as a local transcript row (no server
          // echo exists in pi mode until the Phase-3 ingest hook).
          const text = piTurnRef.current.text;
          // Clear ALL ephemeral turn state: cards/archived thinking must go
          // too, or the live row survives settle and re-states the tool
          // count that the committed heartbeat line already shows (user:
          // "one of these, not two").
          piTurnRef.current = {
            ...piTurnRef.current,
            thinking: '',
            thinkingArchived: [],
            text: '',
            cards: [],
            dialog: null,
          };
          setPiTurn(piTurnRef.current);
          setAwaitingReply(false);
          if (text.trim()) {
            const seq = ++localSeqRef.current;
            applyMessages((prev) => [
              ...prev,
              {
                seq,
                kind: 'assistant_message',
                author: agentNameRef.current,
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
        // The dock's "running" must track ACTUAL pi activity, not just this
        // client's send intent: runs started elsewhere (another tab, a page
        // refresh mid-run) stream in here too — and the state line used to
        // sit at "idle" while the model thought. settled/crash/error clear
        // it; these frames are authoritative proof the run is live.
        if (
          env.t === 'thinking' ||
          env.t === 'delta' ||
          env.t === 'tool_start' ||
          env.t === 'tool_update'
        ) {
          setAwaitingReply(true);
        }
        return;
      }
      if (frame.type === 'error') {
        setError(frame.error || 'The agent run failed.');
        setAwaitingReply(false);
        setProvisional(EMPTY_PROVISIONAL);
        const stragglers = pendingRef.current;
        if (stragglers.length > 0) {
          pendingRef.current = [];
          setPendingSteers([]);
          applyMessages((prev) => [
            ...prev,
            ...stragglers.map((p) => ({
              seq: ++localSeqRef.current,
              kind: 'user_message' as const,
              author: 'You',
              content: p.content,
              timestamp: new Date().toISOString(),
              ...(p.images ? { images: p.images } : {}),
            })),
          ]);
        }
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
            ...(frame.kind === 'tool_result' || frame.kind === 'tool_call'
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

  // D5: the margin panel itself lives in the AppShell (all routes); this
  // view keeps the composer ref tray and the page-context drawer.
  const chrome = useShellChrome();

  // The dock's ledger reads this; empty list keeps old rows out after
  // settle/session switches (ephemeral by design — pi never replays them).
  const toolTraceKey = JSON.stringify([
    ...provisional.cards.map((c) => [c.callId, c.done ? (c.is_error ? 'e' : 'd') : 'c']),
    ...piTurn.cards.map((c) => [c.callId, c.done ? (c.isError ? 'e' : 'd') : 'c']),
  ]);
  useEffect(() => {
    const items = [
      ...provisional.cards.map((c) => ({
        id: `prov-${c.callId}`,
        name: c.name,
        status: (c.done ? (c.is_error ? 'error' : 'done') : 'calling') as
          'calling' | 'done' | 'error',
      })),
      ...piTurn.cards.map((c) => ({
        id: `pi-${c.callId}`,
        name: c.name,
        status: (c.done ? (c.isError ? 'error' : 'done') : 'calling') as
          'calling' | 'done' | 'error',
      })),
    ];
    chrome.setToolLedger(items);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toolTraceKey]);

  // Focus-mode trigger: the model may call the set_focus_mode MCP tool;
  // its tool_call row lands in the transcript like any other. Obey the
  // request — the user keeps the veto (chip, f, Esc, and any manual
  // toggle outrank later model calls just as easily).
  const lastFocusSeqRef = useRef(0);
  // Focus trigger, path A: committed transcript frames (the server echoes
  // tool rows as typed events; tool fields now ride both kinds). Rows at
  // load are seeded away in loadLatest, so only fresh calls trigger.
  useEffect(() => {
    for (const m of messages) {
      if (
        m.kind === 'tool_call' &&
        m.seq > lastFocusSeqRef.current &&
        (m.tool ?? m.exposed_tool ?? '').endsWith('set_focus_mode')
      ) {
        lastFocusSeqRef.current = m.seq;
        let on = true;
        let reason: string | undefined;
        try {
          const args = JSON.parse(m.arguments ?? '{}') as {
            on?: boolean;
            reason?: string;
          };
          on = args.on !== false;
          reason = typeof args.reason === 'string' ? args.reason.slice(0, 200) : undefined;
        } catch {
          /* malformed args: treat as focus-on, no reason */
        }
        chrome.setFocus(on, reason);
      }
    }
  }, [messages, chrome]);
  // Focus trigger, path B: provisional cards during a live turn (name at
  // start, args streamed, done at result). Dedup'd per call_id so the
  // two paths cannot double-toggle.  (setFocus is idempotent anyway.)
  // Focus trigger: the model's set_focus_mode tool. During a live turn,
  // tool activity surfaces as provisional cards (name at start, args
  // streamed, done at result) — those are the signal; committed
  // transcript rows only settle later.
  // Focus trigger, path B: pi-mode live turns — tool cards live in the
  // pi-turn reducer state (never as transcript rows until ingest
  // settles, and settled turns re-render from the server). Dedup'd per
  // call_id; setFocus is idempotent anyway.
  const handledFocusCalls = useRef(new Set<string>());
  useEffect(() => {
    for (const card of piTurn.cards) {
      if (
        card.done &&
        card.name.endsWith('set_focus_mode') &&
        !handledFocusCalls.current.has(card.callId)
      ) {
        handledFocusCalls.current.add(card.callId);
        let on = true;
        let reason: string | undefined;
        try {
          const args = JSON.parse(card.args || '{}') as {
            on?: boolean;
            reason?: string;
          };
          on = args.on !== false;
          reason = typeof args.reason === 'string' ? args.reason.slice(0, 200) : undefined;
        } catch {
          /* malformed args: treat as focus-on, no reason */
        }
        chrome.setFocus(on, reason);
      }
    }
  }, [piTurn, chrome]);
  const { cited: marginRefs, toggleCite, clearCites, bumpMargin, setMarginOpen, setPageRun } =
    chrome;
  // The shell's context dock can't see this view's socket — publish the
  // run state up so it can show working/idle honestly.
  useEffect(() => {
    setPageRun(awaitingReply, status === 'open');
  }, [awaitingReply, status, setPageRun]);

  // Margin-pin "jump": the shell panel asks for a transcript seq; scroll
  // it into view and flash it. If the message is older than the loaded
  // window, page backwards (bounded) and retry.
  const { jumpSeq, clearJump } = chrome;
  const transcriptRef = useRef<HTMLDivElement | null>(null);
  const [jumpTarget, setJumpTarget] = useState<number | null>(null);
  // Latest values for the retry loop without re-arming the effect.
  const pagerRef = useRef({ prevCursor, prepending, loadOlder });
  pagerRef.current = { prevCursor, prepending, loadOlder };
  useEffect(() => {
    if (jumpSeq == null) return;
    let cancelled = false;
    let tries = 0;
    const attempt = () => {
      if (cancelled) return;
      const el = transcriptRef.current?.querySelector(`[data-seq="${jumpSeq}"]`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setJumpTarget(jumpSeq);
        clearJump();
        window.setTimeout(() => !cancelled && setJumpTarget(null), 2200);
        return;
      }
      const pager = pagerRef.current;
      if (tries < 4 && pager.prevCursor !== null && !pager.prepending) {
        tries += 1;
        void pager.loadOlder().then(() => window.setTimeout(attempt, 250));
      } else {
        clearJump(); // never on this page (or paged out beyond the cap)
      }
    };
    attempt();
    return () => {
      cancelled = true;
    };
  }, [jumpSeq, clearJump]);


  // Restore reading position after a remount ("load older" prepend, or a
  // reconnect reload of an open session). Prepend: the new rows land ABOVE
  // the viewport, so shift scrollTop by the added height. Reconnect reload:
  // the scroller is a fresh node at top — pin back to the bottom if we were
  // following the conversation (the common case), otherwise restore the
  // exact mid-history position with the same delta math.
  useLayoutEffect(() => {
    const anchor = pendingAnchorRef.current;
    if (!anchor) return;
    pendingAnchorRef.current = null;
    const el = scrollRegionRef.current;
    if (!el) return;
    if (pinnedRef.current) {
      el.scrollTop = el.scrollHeight;
      return;
    }
    el.scrollTop = anchor.top + (el.scrollHeight - anchor.height);
  }, [messages]);

  // ---- auto-follow (stick-to-bottom) ------------------------------------
  // Chat convention: while the user sits at the bottom, the view follows
  // new content as it lands — streaming deltas, new rows, image loads,
  // tool cards. Scroll up to read history and we never yank them back;
  // a "↓ latest" pill offers the return trip instead.
  const scrollRegionRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const pinnedRef = useRef(true); // near-bottom — read on every growth frame
  const [pinned, setPinned] = useState(true);
  const [newWhileAway, setNewWhileAway] = useState(false);
  const openedForRef = useRef<string | null>(null); // session opened at bottom
  const NEAR_BOTTOM_PX = 96;

  const scrollToBottom = useCallback((smooth: boolean) => {
    const el = scrollRegionRef.current;
    if (!el) return;
    if (smooth) void el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    else el.scrollTop = el.scrollHeight;
  }, []);

  // Track the user's position inside the transcript scroller. The handler
  // only flips React state when the near-bottom threshold is crossed.
  useEffect(() => {
    if (state !== 'ready') return;
    const el = scrollRegionRef.current;
    if (!el) return;
    const sync = () => {
      const near =
        el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX;
      pinnedRef.current = near;
      setPinned((prev) => (prev === near ? prev : near));
      if (near) setNewWhileAway(false);
    };
    sync();
    el.addEventListener('scroll', sync, { passive: true });
    return () => el.removeEventListener('scroll', sync);
  }, [state]);

  // Open each session at its newest message.
  useEffect(() => {
    if (state !== 'ready' || openedForRef.current === sessionId) return;
    openedForRef.current = sessionId;
    requestAnimationFrame(() => scrollToBottom(false));
  }, [state, sessionId, scrollToBottom]);

  // Follow content growth while pinned. ResizeObserver fires after layout,
  // so the snap lands in the same frame the height changed — one mechanism
  // covers streaming text, appended rows, image loads and tool cards.
  useEffect(() => {
    if (state !== 'ready') return;
    const scroller = scrollRegionRef.current;
    const content = contentRef.current;
    if (!scroller || !content) return;
    let lastHeight = content.offsetHeight;
    const ro = new ResizeObserver(() => {
      const h = content.offsetHeight;
      const grew = h > lastHeight;
      lastHeight = h;
      if (!grew) return;
      if (pinnedRef.current) {
        scroller.scrollTop = scroller.scrollHeight;
      } else if (openedForRef.current === sessionId) {
        setNewWhileAway(true); // history is being read; offer the pill
      }
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [state, sessionId]);

  // A session switch starts fresh: pinned at bottom, no pending pill.
  useEffect(() => {
    pinnedRef.current = true;
    setPinned(true);
    setNewWhileAway(false);
  }, [sessionId]);

  const handlePinToMargin = useCallback(
    (m: TranscriptMessage) => {
      if (!m.content) return;
      createMargin(sessionId, m.content, 'pin', m.seq)
        .then(bumpMargin)
        .catch(() => undefined);
      setMarginOpen(true);
    },
    [sessionId, bumpMargin, setMarginOpen]
  );

  const handleSend = useCallback(
    (rawText: string, images: ImageAttachment[] = [], docs: DocAttachment[] = []) => {
      setError(null);
      const text = composeWithCitations(marginRefs, rawText);
      // A send while we're awaiting a reply is a STEER. Pi delivers it after
      // the current tool calls, before the next LLM call — WITHOUT aborting
      // what's streaming (agent-loop drains the queue between LLM calls). So
      // the live turn must survive the send: wiping piTurn here is how a
      // steered reply lost its head and popped an open Thinking block over
      // an in-flight answer. Only a genuinely fresh run starts clean.
      const isSteer = awaitingReply;
      sendUserMessage(text, images, docs);
      clearCites();
      if (!isSteer) {
        setProvisional(EMPTY_PROVISIONAL);
        piTurnRef.current = { ...EMPTY_PI_TURN, harness: piTurnRef.current.harness };
        setPiTurn(piTurnRef.current);
      }
      setAwaitingReply(true);
      if (turnStartedAtRef.current == null) turnStartedAtRef.current = Date.now();
      if (piMode) {
        // No server echo in pi mode: render the user's row locally
        // (Phase-3 ingest replaces the transcript source later).
        if (isSteer) {
          // Steer: hold it as a pending row rendered BELOW the in-flight
          // reply; the queue_update handler promotes it to a committed row
          // at the exact moment pi injects it.
          // Split point: thinking accumulated so far becomes a finished
          // block; post-steer thinking renders as a NEW block after this
          // user row (user: 2026-12-26, steering should separate blocks).
          piTurnRef.current = applyPiEnvelope(piTurnRef.current, {
            t: 'thinking_archive',
          });
          setPiTurn(piTurnRef.current);
          const row: PendingUserRow = {
            id: `pend-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
            content: text,
            images:
              images.length > 0 ? images.map((img) => img.previewUrl) : undefined,
          };
          pendingRef.current = [...pendingRef.current, row];
          setPendingSteers(pendingRef.current);
        } else {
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
              // optimistic doc chips (no ledger id yet — the click arms once
              // the row reloads with its mirror)
              attachments:
                docs.length > 0
                  ? docs.map((d) => ({
                      id: '',
                      filename: d.name,
                      mime: d.mimeType,
                      kind: 'doc' as const,
                    }))
                  : undefined,
            },
          ]);
        }
      }
    },
    [sendUserMessage, piMode, applyMessages, marginRefs, clearCites, awaitingReply]
  );

  // Page header data (Notebook UI): the summary carries title/notebook/pin;
  // notebook names come once for the breadcrumb. The list hook survives the
  // transcript's loading/error states and refreshes after pin changes.
  const navigate = useNavigate();
  const conversations = useConversations();
  const auth = useAuth();
  const readAloud = useReadAloud();
  const summary = conversations.sessions.find((c) => c.id === sessionId);
  const saveTitle = useCallback(async () => {
    const next = (titleEdit ?? '').trim();
    setTitleEdit(null);
    if (!next || next === (summaryRef.current?.title ?? '')) return;
    try {
      await updateSession(sessionId, { title: next });
      void conversations.refresh();
    } catch {
      /* optimistic; reload reconciles */
    }
  }, [titleEdit, sessionId, conversations]);

  // summary is derived from the list query; ref keeps saveTitle stable
  const summaryRef = useRef(summary);
  summaryRef.current = summary;

  // --- read aloud (kokoro TTS) ---
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  useEffect(() => {
    listVoices()
      .then((v) => setVoices(v.voices))
      .catch(() => setVoices([])); // picker just stays empty; per-message play still works
  }, []);

  // auto-read the newest agent reply (Off / last message). Guarded by seq
  // so a re-render never replays; 'all' is a deliberate later rung.
  const lastAutoSeqRef = useRef<number | null>(null);
  useEffect(() => {
    if (readAloud.autoRead !== 'last') return;
    const last = [...messages].reverse().find((m) => m.kind === 'assistant_message');
    if (!last || !last.content) return;
    if (lastAutoSeqRef.current === last.seq) return;
    lastAutoSeqRef.current = last.seq;
    void readAloud.speak(String(last.seq), last.content);
  }, [messages, readAloud]);


  const [notebookNames, setNotebookNames] = useState<Record<string, string>>({});

  useEffect(() => {
    fetchNotebooks()
      .then((list) =>
        setNotebookNames(Object.fromEntries(list.map((n) => [n.id, n.name]))),
      )
      .catch(() => undefined); // breadcrumb degrades to just "page"
  }, []);

  const [pinBusy, setPinBusy] = useState(false);
  const [styleOpen, setStyleOpen] = useState(false);
  // Page agent picker: the list is tiny & static-per-session; the choice
  // lands on next spawn (pi bakes the prompt at launch, documented).
  const [agents, setAgents] = useState<AgentDefinition[]>([]);
  useEffect(() => {
    listAgents().then(setAgents).catch(() => setAgents([]));
  }, []);
  // Optimistic picker value until the refreshed summary lands (see
  // onValueChange); undefined = trust the server's summary.
  const [agentOverride, setAgentOverride] = useState<string | undefined>(undefined);
  const agentValue = agentOverride ?? summary?.agent_id ?? '';
  agentNameRef.current =
    agents.find((a) => a.id === agentValue)?.name ??
    (agentValue ? 'Unknown agent' : 'Octave');
  // Navigating to another page must not carry the previous page's
  // optimistic choice over.
  useEffect(() => setAgentOverride(undefined), [sessionId]);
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
  useEffect(() => setHostOverride(undefined), [sessionId]);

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

  return (
    <div className={styles.layout}>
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
            {titleEdit !== null ? (
              <input
                autoFocus
                className={styles.titleInput}
                value={titleEdit}
                maxLength={120}
                aria-label="Page title"
                onChange={(e) => setTitleEdit(e.target.value)}
                onBlur={() => void saveTitle()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void saveTitle();
                  if (e.key === 'Escape') setTitleEdit(null);
                }}
              />
            ) : (
              <h1
                className={styles.pageTitle}
                title="Rename page"
                onClick={() => setTitleEdit(summary?.title ?? '')}
              >
                {summary?.title ?? 'Untitled page'}
              </h1>
            )}
            <button
              type="button"
              className={`${styles.pinBtn} ${summary?.pinned ? styles.pinBtnOn : ''}`}
              aria-pressed={Boolean(summary?.pinned)}
              disabled={pinBusy || !summary}
              onClick={handlePinToggle}
            >
              <PinIcon filled={Boolean(summary?.pinned)} />
              {summary?.pinned ? 'pinned' : 'pin page'}
            </button>
            <button
              type="button"
              className={styles.pinBtn}
              disabled={!summary}
              onClick={() => setStyleOpen(true)}
              title="How I should ask and explain on this page"
            >
              <PaletteIcon />
              style
            </button>
            {agents.length > 0 && (
              <span
                className={styles.agentPicker}
                title="Which agent works this page — takes effect on the next run"
              >
              <Select
                options={[
                  { value: '', label: 'Default persona' },
                  ...agents.map((a) => ({ value: a.id, label: a.name })),
                ]}
                value={agentValue}
                onValueChange={(v) => {
                  // Optimistic: the header flips instantly (the cached
                  // summary can't know yet), the refresh reconciles, and
                  // a failed PUT walks the choice back.
                  const previous = agentValue;
                  setAgentOverride(v);
                  void setSessionAgent(sessionId, v || null)
                    .then(() => conversations.refresh())
                    .catch(() => setAgentOverride(previous));
                }}
              />
              </span>
            )}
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
            <div className={styles.scrollRegion} ref={scrollRegionRef}>
              <div ref={contentRef}>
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
                                    <div ref={transcriptRef}>
              <MessageList
                messages={messages}
                onPin={handlePinToMargin}
                targetSeq={jumpTarget}
                onOpenLedger={() => chrome.setDockOpen(true)}
                streaming={
                  provisional.text ||
                  provisional.thinking ||
                  piTurn.text ||
                  piTurn.thinking ||
                  piTurn.cards.length > 0 ||
                  piTurn.thinkingArchived.length > 0
                    ? {
                        text: provisional.text || piTurn.text,
                        thinking: provisional.thinking || piTurn.thinking,
                        thinkingArchived: piTurn.thinkingArchived,
                        startedAt:
                          turnStartedAtRef.current ?? undefined,
                        cards: piTurn.cards.map((c) => ({
                          name: c.name,
                          done: c.done,
                          isError: c.isError,
                        })),
                      }
                    : null
                }
                streamingAuthor={
                  // label of the most recent committed agent row wins;
                  // MessageList falls back to Octave on a cold page
                  [...messages]
                    .reverse()
                    .find((m) => m.kind === 'assistant_message')?.author ?? null
                }
                pendingUser={pendingSteers.length > 0 ? pendingSteers : undefined}
                onSpeak={(key, content) => void readAloud.speak(key, content)}
                speakingKey={readAloud.speakingKey}
              />
            </div>
            {awaitingReply &&
              !provisional.thinking &&
              !provisional.text &&
              !piTurn.thinking &&
              !piTurn.text &&
              piTurn.cards.length === 0 && (
              <p className={styles.thinking} role="status">
                Agent is thinking…
              </p>
            )}

            {(provisional.cards.length > 0 || piTurn.cards.length > 0) && (
              <ToolTrace
                items={[
                  ...provisional.cards.map((c) => ({
                    id: `prov-${c.callId}`,
                    name: c.name,
                    status: (c.done ? (c.is_error ? 'error' : 'done') : 'calling') as
                      'calling' | 'done' | 'error',
                  })),
                  ...piTurn.cards.map((c) => ({
                    id: `pi-${c.callId}`,
                    name: c.name,
                    status: (c.done ? (c.isError ? 'error' : 'done') : 'calling') as
                      'calling' | 'done' | 'error',
                  })),
                ]}
                onOpenLedger={() => chrome.setDockOpen(true)}
              />
            )}
              </div>
            </div>
            {!pinned && newWhileAway && (
              <button
                type="button"
                className={styles.latestPill}
                aria-label="Jump to the latest messages"
                title="New content while you were reading — jump to latest"
                onClick={() => {
                  setNewWhileAway(false);
                  scrollToBottom(true);
                }}
              >
                ↓ latest
              </button>
            )}
            <div className={styles.composerArea}>
              <div className={styles.voiceRow}>
                <span className={styles.hostLabel}>Read aloud</span>
                <button
                  type="button"
                  className={[styles.voiceChip, readAloud.autoRead === 'last' ? styles.voiceOn : '']
                    .filter(Boolean)
                    .join(' ')}
                  aria-pressed={readAloud.autoRead === 'last'}
                  title="Auto-read the newest reply"
                  onClick={() =>
                    readAloud.setAutoRead(readAloud.autoRead === 'last' ? 'off' : 'last')
                  }
                >
                  auto
                </button>
                {voices.length > 0 && (
                  <Select
                    options={voices.map((v) => ({ value: v.id, label: v.label }))}
                    value={readAloud.voice ?? voices[0].id}
                    onValueChange={(v: string) => readAloud.setVoice(v)}
                  />
                )}
                {readAloud.error && (
                  <span className={styles.voiceErr} role="status">
                    {readAloud.error}
                  </span>
                )}
              </div>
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
                      <QuoteIcon /> {r.body.slice(0, 46)}
                      <button
                        type="button"
                        aria-label="Stop citing"
                        onClick={() => toggleCite(r)}
                      >
                        <XIcon />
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
      {summary && (
        <CollabStyleModal
          sessionId={sessionId}
          open={styleOpen}
          onOpenChange={setStyleOpen}
        />
      )}
    </div>
  );
}
