import { Outlet, useRouterState } from '@tanstack/react-router';
import { DotsIcon, HashIcon, PencilIcon, XIcon } from '../ui/icons';import { useEffect, useState, type ReactNode } from 'react';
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
/**
 * One wrapper for every desk furniture piece: fading + width-collapsing
 * instead of unmounting, so focus mode is a ~500ms move, not a jump.
 * `flow` pieces participate in the desk row (their width animates);
 * fixed pieces (spine, rail, tabs, stickies) just fade. Gone pieces are
 * aria-hidden and inert; visibility flips after the fade for a11y.
 */
function Furniture({
  gone,
  flow = false,
  slide = 'none',
  width,
  children,
}: {
  gone: boolean;
  flow?: boolean;
  /** exit direction for the S3 slide-out: panel glides this way as focus
   * swallows it (left/right furniture) or just fades (none: stickies) */
  slide?: 'left' | 'right' | 'none';
  width?: string;
  children?: ReactNode;
}) {
  return (
    <div
      aria-hidden={gone || undefined}
      className={[
        styles.furn,
        flow ? styles.furnFlow : '',
        slide === 'left' ? styles.furnL : '',
        slide === 'right' ? styles.furnR : '',
        gone ? styles.furnGone : '',
      ]
        .filter(Boolean)
        .join(' ')}
      style={flow && !gone ? { width } : undefined}
    >
      {children}
    </div>
  );
}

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
      <Furniture gone={focus} slide="left">
        <SpineNav />
      </Furniture>
      <Furniture gone={focus} slide="right">
        <RibbonRail />
      </Furniture>

      <Furniture
        gone={focus || !(wide || marginOpen)}
        flow={wide}
        slide="left"
        width="clamp(210px, calc(17vw / var(--ui-zoom, 1)), 340px)"
      >
        <MarginNotesPanel
          sessionId={sessionId}
          open={marginOpen}
          onClose={() => setMarginOpen(false)}
        />
      </Furniture>
      {sessionId && (
        <Furniture gone={focus || wide} slide="left">
          <button
            type="button"
            className={styles.edgeTabMargin}
            aria-label="Open margin"
            onClick={() => setMarginOpen(true)}
            tabIndex={focus || wide ? -1 : undefined}
          >
            <PencilIcon /> margin
          </button>
        </Furniture>
      )}

      <div className={styles.pageColumn}>
        <TopBar />
        <main id="main-content" className={styles.content}>
          {children ?? <Outlet />}
        </main>
      </div>

      {sessionId && (
        <Furniture
          gone={focus || !(wide || dockOpen)}
          flow={wide}
          slide="right"
          width="clamp(210px, calc(17vw / var(--ui-zoom, 1)), 340px)"
        >
          <ContextDock sessionId={sessionId} open={dockOpen} onClose={() => setDockOpen(false)} />
        </Furniture>
      )}
      {/* The dock slot is reserved on every wide page (same width the
          ContextDock occupies on chat) so the middle column is pixel-
          identical everywhere. Must match ContextDock.module.css .panel. */}
      {wide && !sessionId && (
        <Furniture gone={focus} flow slide="right" width="clamp(210px, calc(17vw / var(--ui-zoom, 1)), 340px)">
          <div className={styles.dockSlot} aria-hidden="true" />
        </Furniture>
      )}
      {sessionId && !wide && (
        <Furniture gone={focus} slide="right">
          <button
            type="button"
            className={styles.edgeTabDock}
            aria-label="Open page context"
            onClick={() => setDockOpen(true)}
            tabIndex={focus ? -1 : undefined}
          >
            <DotsIcon /> page
          </button>
        </Furniture>
      )}

      {wide && (
        <Furniture gone={focus} flow slide="right" width="clamp(190px, calc(15vw / var(--ui-zoom, 1)), 230px)">
          <SideRail />
        </Furniture>
      )}
      <Furniture gone={focus}>
        <StickiesLayer />
      </Furniture>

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
