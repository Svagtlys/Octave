import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Session-scoped WebSocket transport (issue #44). Owns connection lifecycle
 * only — open, auto-join (mount + every reconnect), typed frame send/receive,
 * status, capped exponential-backoff reconnect, and a stale-session guard.
 * Transcript merging lives in the consuming view, not here.
 *
 * Frame contract (backend octave/websocket/connection.py, issues #60 + swap P1-7):
 *   out: {type:'join', session_id} | {type:'user_message', session_id, content}
 *        {type:'pi_steer'|'pi_follow_up', session_id, content} | {type:'pi_abort', session_id}
 *        {type:'pi_ui_response', session_id, request_id, confirmed?|value?|cancelled?}
 *   in:  {type:'event', session_id, seq, kind, author, content}
 *        {type:'error', error}   (no session_id — always surfaced)
 *        {type:'joined', session_id, runtime}  (runtime: 'pi' | 'legacy')
 *        {type:'stream_*', ...}  (legacy loop)
 *        {type:'pi_event', session_id, event}  (pi runtime; event = P1-6 envelope)
 *        {type:'pi_status', session_id, state, crash_info}
 */

export type SocketStatus = 'connecting' | 'open' | 'closed' | 'error';

export interface SocketEvent {
  type: 'event';
  session_id: string;
  seq: number;
  kind: string;
  author: string | null;
  content: string | null;
  /** Tool card fields (issue #113); merged tool_result frames only. */
  tool?: string | null;
  server_id?: string | null;
  call_id?: string | null;
  arguments?: string | null;
  is_error?: boolean | null;
}

export interface SocketError {
  type: 'error';
  error: string;
}

export interface StreamThinkingFrame {
  type: 'stream_thinking';
  session_id: string;
  round: number;
  delta: string;
}
export interface StreamTextFrame {
  type: 'stream_text';
  session_id: string;
  round: number;
  delta: string;
}
export interface StreamToolStartFrame {
  type: 'stream_tool_start';
  session_id: string;
  round: number;
  index: number;
  call_id: string;
  name: string;
}
export interface StreamToolArgsFrame {
  type: 'stream_tool_args';
  session_id: string;
  round: number;
  index: number;
  arguments: string;
}
export interface StreamToolResultFrame {
  type: 'stream_tool_result';
  session_id: string;
  round: number;
  call_id: string;
  name: string;
  content: string;
  is_error: boolean;
}

export interface PiEventFrame {
  type: 'pi_event';
  session_id: string;
  // Envelope shape owned by pi_bridge/translation.py; typed loosely here —
  // piTranscript.applyPiEnvelope does the exhaustive switch.
  event: Record<string, unknown>;
}

export interface PiStatusFrame {
  type: 'pi_status';
  session_id: string;
  state: string;
  crash_info: string | null;
}

export interface JoinedFrame {
  type: 'joined';
  session_id: string;
  runtime?: 'pi' | 'legacy';
}

export type SocketFrame =
  | SocketEvent
  | SocketError
  | JoinedFrame
  | PiEventFrame
  | PiStatusFrame
  | StreamThinkingFrame
  | StreamTextFrame
  | StreamToolStartFrame
  | StreamToolArgsFrame
  | StreamToolResultFrame;

const STREAM_TYPES = new Set([
  'stream_thinking',
  'stream_text',
  'stream_tool_start',
  'stream_tool_args',
  'stream_tool_result',
  'pi_event',
  'pi_status',
]);

/** Frame sink installed by the consumer; called for every matching frame. */
export type FrameSink = (frame: SocketFrame) => void;

export interface ImageAttachment {
  /** pi ImageContent wire shape. */
  data: string;
  mimeType: string;
  /** Data URL for local preview only (not sent). */
  previewUrl: string;
  name: string;
}

/** PDF attachment (doc_bridge path): raw base64, no preview. */
export interface DocAttachment {
  name: string;
  mimeType: string; // 'application/pdf'
  data: string; // base64
}

export interface UseSessionSocket {
  status: SocketStatus;
  /** Sends {"type":"user_message","session_id","content"[,"images"]};
   * no-op unless open. */
  sendUserMessage: (
    content: string,
    images?: ImageAttachment[],
    docs?: DocAttachment[],
  ) => void;
  /** pi runtime commands (P1-7 frame names); no-op unless open. */
  sendPiSteer: (content: string) => void;
  sendPiFollowUp: (content: string) => void;
  sendPiAbort: () => void;
  respondPiUi: (
    requestId: string,
    answer: { confirmed?: boolean; value?: string; cancelled?: true }
  ) => void;
}

function getWsUrl(): string {
  const apiUrl = import.meta.env.VITE_API_URL ?? '';
  if (!apiUrl) {
    // Same-origin: derive from the page (works behind any host/TLS).
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    return `${proto}://${window.location.host}/ws`;
  }
  const wsProtocol = apiUrl.startsWith('https') ? 'wss' : 'ws';
  const host = apiUrl.replace(/^https?:\/\//, '');
  return `${wsProtocol}://${host}/ws`;
}

export function useSessionSocket(
  sessionId: string,
  onFrameRef: { current: FrameSink | null }
): UseSessionSocket {
  const [status, setStatus] = useState<SocketStatus>('connecting');
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const backoffRef = useRef(1000);

  useEffect(() => {
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      setStatus('connecting');
      const ws = new WebSocket(getWsUrl());

      ws.onopen = () => {
        if (disposed) return;
        setStatus('open');
        backoffRef.current = 1000;
        ws.send(JSON.stringify({ type: 'join', session_id: sessionId }));
      };

      ws.onmessage = (event: MessageEvent) => {
        if (disposed) return;
        let frame: unknown;
        try {
          frame = JSON.parse(String(event.data));
        } catch {
          return; // Malformed frame at the transport edge — nothing to route.
        }
        const type = (frame as { type?: unknown }).type;
        const isStream = typeof type === 'string' && STREAM_TYPES.has(type);
        if (type !== 'event' && type !== 'error' && type !== 'joined' && !isStream) {
          return; // pong/unknown
        }
        const candidate = frame as
          | SocketEvent
          | (StreamThinkingFrame & { session_id: string })
          | (SocketError & { session_id?: string });
        if (type !== 'error' && (candidate as { session_id?: string }).session_id !== sessionId) {
          return; // Stale frame from a session we no longer view.
        }
        onFrameRef.current?.(candidate as SocketFrame);
      };

      ws.onerror = () => {
        if (!disposed) setStatus('error');
      };

      ws.onclose = () => {
        if (disposed) return;
        setStatus('closed');
        reconnectTimerRef.current = setTimeout(connect, Math.min(backoffRef.current, 8000));
        backoffRef.current *= 2;
      };

      wsRef.current = ws;
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      wsRef.current?.close();
    };
  }, [sessionId, onFrameRef]);

  const sendUserMessage = useCallback(
    (content: string, images?: ImageAttachment[], docs?: DocAttachment[]) => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        const payload: Record<string, unknown> = {
          type: 'user_message',
          session_id: sessionId,
          content,
        };
        if (images && images.length > 0) {
          payload.images = images.map((img) => ({
            type: 'image',
            data: img.data,
            mimeType: img.mimeType,
          }));
        }
        if (docs && docs.length > 0) {
          payload.files = docs.map((d) => ({
            name: d.name,
            mimeType: d.mimeType,
            data: d.data,
          }));
        }
        wsRef.current.send(JSON.stringify(payload));
      }
    },
    [sessionId]
  );

  const sendJson = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  const sendPiSteer = useCallback(
    (content: string) =>
      sendJson({ type: 'pi_steer', session_id: sessionId, content }),
    [sessionId, sendJson]
  );
  const sendPiFollowUp = useCallback(
    (content: string) =>
      sendJson({ type: 'pi_follow_up', session_id: sessionId, content }),
    [sessionId, sendJson]
  );
  const sendPiAbort = useCallback(
    () => sendJson({ type: 'pi_abort', session_id: sessionId }),
    [sessionId, sendJson]
  );
  const respondPiUi = useCallback(
    (
      requestId: string,
      answer: { confirmed?: boolean; value?: string; cancelled?: true }
    ) => sendJson({ type: 'pi_ui_response', session_id: sessionId, request_id: requestId, ...answer }),
    [sessionId, sendJson]
  );

  return {
    status,
    sendUserMessage,
    sendPiSteer,
    sendPiFollowUp,
    sendPiAbort,
    respondPiUi,
  };
}
