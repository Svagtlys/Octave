import { Outlet, useRouterState } from '@tanstack/react-router';
import { useEffect, useState, type ReactNode } from 'react';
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
  const wide = useMedia('(min-width: 1400px)');
  const { marginOpen, setMarginOpen } = useShellChrome();

  return (
    <div className={styles.desk}>
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <SpineNav />
      <RibbonRail />

      {(wide || marginOpen) && (
        <MarginNotesPanel
          sessionId={sessionId}
          open={marginOpen}
          onClose={() => setMarginOpen(false)}
        />
      )}
      {!wide && sessionId && (
        <button
          type="button"
          className={styles.edgeTabMargin}
          aria-label="Open margin"
          onClick={() => setMarginOpen(true)}
        >
          ✎ margin
        </button>
      )}

      <div className={styles.pageColumn}>
        <TopBar />
        <main id="main-content" className={styles.content}>
          {children ?? <Outlet />}
        </main>
      </div>

      {wide && <SideRail />}
      <StickiesLayer />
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
