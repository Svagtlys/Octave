import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { MarginNoteT } from '../../lib/api/margins';

/**
 * Shared state for the D5 shell columns (AppShell owns the margin panel
 * across ALL routes; SessionChatView owns the transcript). The composer's
 * citation tray, the panel's cite toggles, and a "reload" bump for pins
 * created from transcript rows all speak through here.
 */
interface ShellChrome {
  /** Notes currently riding into the next prompt. */
  cited: MarginNoteT[];
  toggleCite: (note: MarginNoteT) => void;
  clearCites: () => void;
  /** Drawer state below the docking breakpoint. */
  marginOpen: boolean;
  setMarginOpen: (open: boolean) => void;
  /** Bump to tell a mounted margin panel to refetch (new pin landed). */
  marginVersion: number;
  bumpMargin: () => void;
  /** Page-context drawer (<1400). */
  dockOpen: boolean;
  setDockOpen: (open: boolean) => void;
  /** Live tool-call trace for THIS session, published by the chat view
   * (ephemeral: pi only, this page load). The context dock's ledger and
   * the chat's "tools called" pill both read it. */
  toolLedger: ToolLedgerItem[];
  setToolLedger: (items: ToolLedgerItem[]) => void;
  /** [working, connected] published by the chat view; the dock reads it. */
  pageRun: [boolean, boolean];
  setPageRun: (running: boolean, connected: boolean) => void;
  /** Margin pin -> "show me the message": seq the chat view should
   * scroll to and flash (cleared once consumed or abandoned). */
  jumpSeq: number | null;
  requestJump: (seq: number) => void;
  clearJump: () => void;
  /** Focus mode: transcript only, chrome folded away (persisted). The
   * model can request it via the set_focus_mode tool; the user always
   * wins — manual toggle, Esc, and the chip. */
  focus: boolean;
  setFocus: (on: boolean, reason?: string) => void;
  /** Why the model asked (shown in the chip), user-initiated = null. */
  focusReason: string | null;
}

export interface ToolLedgerItem {
  id: string;
  name: string;
  status: 'calling' | 'done' | 'error';
}

const ShellChromeCtx = createContext<ShellChrome | null>(null);

const FOCUS_KEY = 'octave.focus';

function initialFocus(): boolean {
  try {
    return localStorage.getItem(FOCUS_KEY) === '1';
  } catch {
    return false;
  }
}

function isTypingTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  return (
    t.tagName === 'INPUT' ||
    t.tagName === 'TEXTAREA' ||
    t.tagName === 'SELECT' ||
    t.isContentEditable
  );
}

export function ShellChromeProvider({ children }: { children: ReactNode }) {
  const [cited, setCited] = useState<MarginNoteT[]>([]);
  const [marginOpen, setMarginOpen] = useState(false);
  const [marginVersion, setMarginVersion] = useState(0);
  const [dockOpen, setDockOpen] = useState(false);
  const [toolLedger, setToolLedger] = useState<ToolLedgerItem[]>([]);
  const [pageRun, setPageRunState] = useState<[boolean, boolean]>([false, false]);
  const [jumpSeq, setJumpSeq] = useState<number | null>(null);
  const [focus, setFocusState] = useState<boolean>(initialFocus);
  const [focusReason, setFocusReason] = useState<string | null>(null);
  const focusRef = useRef(focus);
  focusRef.current = focus;

  const setFocus = useCallback((on: boolean, reason?: string) => {
    setFocusState(on);
    focusRef.current = on;
    setFocusReason(on ? (reason ?? null) : null);
    try {
      if (on) localStorage.setItem(FOCUS_KEY, '1');
      else localStorage.removeItem(FOCUS_KEY);
    } catch {
      /* private mode: session-only focus is fine */
    }
  }, []);

  // Global keys: f toggles (never while typing), Esc leaves focus.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // Only claim Esc while focused; panels keep it otherwise.
        if (focusRef.current) setFocus(false);
        return;
      }
      if (
        e.key === 'f' &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey &&
        !isTypingTarget(e.target)
      ) {
        setFocus(!focusRef.current);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setFocus]);

  const toggleCite = useCallback((note: MarginNoteT) => {
    setCited((prev) =>
      prev.some((r) => r.id === note.id)
        ? prev.filter((r) => r.id !== note.id)
        : [...prev, note]
    );
  }, []);

  // Same values must not churn the identity, or the chat view's publish
  // effect would re-render the desk every tick.
  const setPageRun = useCallback((running: boolean, connected: boolean) => {
    setPageRunState((prev) =>
      prev[0] === running && prev[1] === connected ? prev : [running, connected]
    );
  }, []);

  const value = useMemo<ShellChrome>(
    () => ({
      cited,
      toggleCite,
      clearCites: () => setCited([]),
      marginOpen,
      setMarginOpen,
      marginVersion,
      bumpMargin: () => setMarginVersion((v) => v + 1),
      dockOpen,
      setDockOpen,
      toolLedger,
      setToolLedger,
      pageRun,
      setPageRun,
      jumpSeq,
      requestJump: (seq: number) => setJumpSeq(seq),
      clearJump: () => setJumpSeq(null),
      focus,
      setFocus,
      focusReason,
    }),
    [cited, toggleCite, marginOpen, marginVersion, dockOpen, pageRun, setPageRun, jumpSeq, focus, setFocus, focusReason]
  );

  return <ShellChromeCtx.Provider value={value}>{children}</ShellChromeCtx.Provider>;
}

export function useShellChrome(): ShellChrome {
  const ctx = useContext(ShellChromeCtx);
  if (!ctx) {
    // Views only ever render under AppShell; a missing provider is a bug.
    // Degrade to inert state rather than crashing the page.
    return {
      cited: [],
      toggleCite: () => undefined,
      clearCites: () => undefined,
      marginOpen: false,
      setMarginOpen: () => undefined,
      marginVersion: 0,
      bumpMargin: () => undefined,
      dockOpen: false,
      setDockOpen: () => undefined,
      toolLedger: [],
      setToolLedger: () => undefined,
      pageRun: [false, false],
      setPageRun: () => undefined,
      jumpSeq: null,
      requestJump: () => undefined,
      clearJump: () => undefined,
      focus: false,
      setFocus: () => undefined,
      focusReason: null,
    };
  }
  return ctx;
}
