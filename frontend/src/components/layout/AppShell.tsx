import { Outlet, useRouterState } from '@tanstack/react-router';
import { HashIcon, PencilIcon, XIcon } from '../ui/icons';import { useEffect, useState, type ReactNode } from 'react';
import ContextDock from '../chat/ContextDock';
import MarginNotesPanel from '../chat/MarginNotesPanel';
import RibbonRail from './RibbonRail';
import SideRail from './SideRail';
import { ShellChromeProvider, useShellChrome } from './ShellChrome';
import SpineNav from './SpineNav';
import StickiesLayer from './StickiesLayer';
import TopBar from './TopBar';
import styles from './AppShell.module.css';

function sessionIdFromPath(path: string): string | null {
  const m = /^\/sessions\/([^/]+)/.exec(path);
  return m ? m[1] : null;
}

function useMedia(query: string, fallback = false): boolean {
  const [on, setOn] = useState(() =>
    typeof window.matchMedia === 'function' ? window.matchMedia(query).matches : fallback
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia(query);
    const onChange = (e: MediaQueryListEvent) => setOn(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, [query]);
  return on;
}

/**
 * Root layout for the Notebook UI (D5). Desktop is a three-column desk:
 * margin notes | page | pinned + Now. The margin holds the CURRENT
 * session's notes on a chat page and reads empty everywhere else — the
 * columns are the furniture, not per-page decorations. Below the dock
 * breakpoint the same panels demote to drawers/floats (CSS + gating).
 */
function Desk({ children }: { children?: ReactNode }) {
  const path = useRouterState({ select: (s) => s.location.pathname });
  const sessionId = sessionIdFromPath(path);
  const wide = useMedia('(min-width: 1460px)');
  const {
    marginOpen,
    setMarginOpen,
    dockOpen,
    setDockOpen,
    focus,
    setFocus,
    focusReason,
  } = useShellChrome();

  return (
    <div className={[styles.desk, focus ? styles.focus : ''].filter(Boolean).join(' ')}>
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      {!focus && <SpineNav />}
      {!focus && <RibbonRail />}

      {!focus && (wide || marginOpen) && (
        <MarginNotesPanel
          sessionId={sessionId}
          open={marginOpen}
          onClose={() => setMarginOpen(false)}
        />
      )}
      {!focus && !wide && sessionId && (
        <button
          type="button"
          className={styles.edgeTabMargin}
          aria-label="Open margin"
          onClick={() => setMarginOpen(true)}
        >
          <PencilIcon /> margin
        </button>
      )}

      <div className={styles.pageColumn}>
        <TopBar />
        <main id="main-content" className={styles.content}>
          {children ?? <Outlet />}
        </main>
      </div>

      {!focus && sessionId && (wide || dockOpen) && (
        <ContextDock sessionId={sessionId} open={dockOpen} onClose={() => setDockOpen(false)} />
      )}
      {/* The dock slot is reserved on every wide page (same width the
          ContextDock occupies on chat) so the middle column is pixel-
          identical everywhere. Must match ContextDock.module.css .panel. */}
      {!focus && wide && !sessionId && <div className={styles.dockSlot} aria-hidden="true" />}
      {!focus && sessionId && !wide && (
        <button
          type="button"
          className={styles.edgeTabDock}
          aria-label="Open page context"
          onClick={() => setDockOpen(true)}
        >
          ⋯ page
        </button>
      )}

      {!focus && wide && <SideRail />}
      {!focus && <StickiesLayer />}

      {/* Focus chip: always reachable, always escapable — the model may
          ask for focus, only the user can hold or release it. */}
      <button
        type="button"
        className={[styles.focusChip, focus ? styles.focusChipOn : ''].filter(Boolean).join(' ')}
        onClick={() => setFocus(!focus)}
        title={focus ? 'Leave focus mode (Esc)' : 'Focus mode (f) — hide the furniture'}
      >
        {focus ? <><XIcon /> focus</> : <HashIcon />}
      </button>
      {focus && focusReason && (
        <div className={styles.focusHint}>the model asked to focus: {focusReason}</div>
      )}
    </div>
  );
}

export default function AppShell({ children }: { children?: ReactNode }) {
  return (
    <ShellChromeProvider>
      <Desk>{children}</Desk>
    </ShellChromeProvider>
  );
}
