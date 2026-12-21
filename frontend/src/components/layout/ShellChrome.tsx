import {
  createContext,
  useCallback,
  useContext,
  useMemo,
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
}

const ShellChromeCtx = createContext<ShellChrome | null>(null);

export function ShellChromeProvider({ children }: { children: ReactNode }) {
  const [cited, setCited] = useState<MarginNoteT[]>([]);
  const [marginOpen, setMarginOpen] = useState(false);
  const [marginVersion, setMarginVersion] = useState(0);

  const toggleCite = useCallback((note: MarginNoteT) => {
    setCited((prev) =>
      prev.some((r) => r.id === note.id)
        ? prev.filter((r) => r.id !== note.id)
        : [...prev, note]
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
    }),
    [cited, toggleCite, marginOpen, marginVersion]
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
    };
  }
  return ctx;
}
