/**
 * pi runtime transcript state (swap P1-8) — pure reducer, no React.
 *
 * Owns the pi dialect of the ephemeral "provisional" turn: streamed text,
 * thinking, tool cards (args/output carried ALWAYS, collapsed in the
 * UI per product decision), harness liveness banner, retry/compaction
 * notes, and pending extension dialogs. The view commits text to the
 * transcript on `settled`; everything here is ephemeral by design (same
 * doctrine as the legacy stream frames, Decision 4).
 *
 * Envelope contract: backend octave/pi_bridge/translation.py (P1-6) —
 * one module upstream owns the pi->envelope shape; keep in sync there.
 */

export interface PiToolCard {
  callId: string;
  name: string;
  args: string;
  output: string;
  outputTruncated: boolean;
  isError: boolean;
  done: boolean;
  /** Structured renderer payload (octave.card/v1 etc); null -> generic. */
  details: unknown;
}

export type HarnessState =
  | 'idle'
  | 'spawning'
  | 'live'
  | 'crashed'
  | 'failed'
  | 'stopped';

export type FormFieldType = 'text' | 'textarea' | 'select' | 'checkbox';

export interface FormField {
  name: string;
  label: string;
  type: FormFieldType;
  options?: string[] | null;
  required?: boolean | null;
  placeholder?: string | null;
}

export interface FormSpec {
  title: string;
  description?: string | null;
  fields: FormField[];
  submit_label?: string | null;
}

export interface PendingDialog {
  id: string;
  method: 'select' | 'confirm' | 'input' | 'editor' | 'form';
  title?: string | null;
  message?: string | null;
  options?: string[] | null;
  timeoutMs?: number | null;
  form?: FormSpec | null;
}

export interface PiTurnState {
  thinking: string;
  /** Completed thinking segments, split at steering messages — each
   * renders as its own block with the steer row between them. */
  thinkingArchived: string[];
  text: string;
  cards: PiToolCard[];
  harness: HarnessState;
  crashInfo: string | null;
  retryNote: string | null;
  compactionNote: string | null;
  dialog: PendingDialog | null;
}

export const EMPTY_PI_TURN: PiTurnState = {
  thinking: '',
  thinkingArchived: [],
  text: '',
  cards: [],
  harness: 'idle',
  crashInfo: null,
  retryNote: null,
  compactionNote: null,
  dialog: null,
};

export interface PiEnvelope {
  t: string;
  data?: string;
  callId?: string;
  name?: string;
  args?: unknown;
  output?: string;
  outputTruncated?: boolean;
  isError?: boolean;
  details?: unknown;
  steering?: unknown[];
  followUp?: unknown[];
  phase?: string;
  reason?: string;
  tokensBefore?: number;
  estimatedTokensAfter?: number;
  kind?: string;
  attempt?: number;
  maxAttempts?: number;
  delayMs?: number;
  error?: string | null;
  success?: boolean;
  id?: string;
  dialog?: Omit<PendingDialog, 'id'>;
}

const prettyArgs = (args: unknown): string => {
  if (args == null) return '';
  try {
    return JSON.stringify(args, null, 1);
  } catch {
    return String(args);
  }
};

/** One envelope -> next turn state. Pure; unknown `t` values pass through. */
export function applyPiEnvelope(s: PiTurnState, e: PiEnvelope): PiTurnState {
  switch (e.t) {
    case 'delta':
      return { ...s, text: s.text + (e.data ?? '') };
    case 'thinking':
      return { ...s, thinking: s.thinking + (e.data ?? '') };
    case 'thinking_archive':
      // Steer boundary: the thinking so far becomes a finished block;
      // whatever pi thinks next starts a NEW one after the user's row.
      return {
        ...s,
        thinkingArchived: s.thinking
          ? [...s.thinkingArchived, s.thinking]
          : s.thinkingArchived,
        thinking: '',
      };
    case 'tool_start':
      return {
        ...s,
        cards: [
          ...s.cards,
          {
            callId: e.callId ?? '',
            name: e.name ?? '?',
            args: prettyArgs(e.args),
            output: '',
            outputTruncated: false,
            isError: false,
            done: false,
            details: null,
          },
        ],
      };
    case 'tool_update':
      return {
        ...s,
        cards: s.cards.map((c) =>
          c.callId === e.callId
            ? { ...c, output: e.output ?? '', outputTruncated: !!e.outputTruncated }
            : c
        ),
      };
    case 'tool_end':
      return {
        ...s,
        cards: s.cards.map((c) =>
          c.callId === e.callId
            ? {
                ...c,
                output: e.output ?? c.output,
                outputTruncated: !!e.outputTruncated,
                isError: !!e.isError,
                done: true,
                details: e.details ?? null,
              }
            : c
        ),
      };
    case 'compaction':
      return {
        ...s,
        compactionNote:
          e.phase === 'start'
            ? 'Compacting context…'
            : e.phase === 'end'
              ? null
              : s.compactionNote,
      };
    case 'retry': {
      if (e.phase === 'ended') {
        return { ...s, retryNote: e.success === false ? (e.error ?? 'Retry failed.') : null };
      }
      const which = e.kind === 'summarization' ? 'summarizing' : 'model';
      return {
        ...s,
        retryNote: `${which} unavailable — retry ${e.attempt ?? '?'}/${e.maxAttempts ?? '?'}…`,
      };
    }
    case 'settled':
      // The run is over; any open dialog's server-side twin was swept —
      // an orphan dialog here would trap the user behind a dead button.
      // Text/thinking are NOT cleared: the view commits them first.
      return { ...s, dialog: null };
    case 'ui_request':
      return {
        ...s,
        dialog: { id: e.id ?? '', ...(e.dialog as Omit<PendingDialog, 'id'>) },
      };
    default:
      return s;
  }
}
