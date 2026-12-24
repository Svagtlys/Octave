import { useEffect, useState } from 'react';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { fetchNotebooks, type NotebookSummary } from '../../lib/api/notebooks';
import ThemeToggle from './ThemeToggle';
import styles from './SpineNav.module.css';

/**
 * The quiet ToC rail (D5). Collapsed = 52px book-spine strip (neutral ink
 * bars — no color, that belongs to pin flags); hover opens; Ctrl/⌘+K pins
 * open; Esc tucks. Overlay by design: opening never moves the page.
 */
export default function SpineNav() {
  const [notebooks, setNotebooks] = useState<NotebookSummary[] | null>(null);
  const [pinned, setPinned] = useState(false);
  const navigate = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });

  // Desktop-only: render nothing under 1024px (JS-gated so the DOM stays
  // single-sourced; jsdom without matchMedia = hidden).
  const [visible, setVisible] = useState(() =>
    typeof window.matchMedia === 'function'
      ? window.matchMedia('(min-width: 960px)').matches
      : false
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(min-width: 960px)');
    const onChange = (e: MediaQueryListEvent) => setVisible(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    if (!visible) return;
    fetchNotebooks().then(setNotebooks).catch(() => setNotebooks(null));
  }, [visible]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPinned((p) => !p);
      } else if (e.key === 'Escape') {
        setPinned(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const mod = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)
    ? '⌘'
    : 'Ctrl';

  if (!visible) return null;

  return (
    <nav
      className={`${styles.nav} ${pinned ? styles.navOpen : ''}`}
      aria-label="Table of contents"
    >
      <button
        type="button"
        className={styles.brand}
        onClick={() => void navigate({ to: '/' })}
        title="Octave — table of contents"
      >
        <span className={styles.brandMark} aria-hidden="true">O</span>
        <span className={styles.brandWord}>Octave</span>
      </button>

      {(notebooks ?? []).slice(0, 6).map((nb, i) => (
        <div key={nb.id}>
          <button
            type="button"
            className={`${styles.item} ${path === `/n/${nb.id}` ? styles.itemActive : ''}`}
            onClick={() => void navigate({ to: '/n/$notebookId', params: { notebookId: nb.id } })}
          >
            <span className={`${styles.bk} ${styles[`bk${(i % 3) + 2}`] ?? ''}`} aria-hidden="true" />
            <span className={styles.lab}>{nb.name}</span>
            <span className={`${styles.cnt} ${styles.lab}`}>{nb.page_count}</span>
          </button>
          <div className={styles.recent}>
            {nb.recent_pages.slice(0, 3).map((pg) => (
              <button
                key={pg.id}
                type="button"
                className={`${styles.recentBtn} ${path === `/sessions/${pg.id}` ? styles.live : ''}`}
                onClick={() =>
                  void navigate({ to: '/sessions/$sessionId', params: { sessionId: pg.id } })
                }
              >
                {pg.title ?? 'Untitled'}
              </button>
            ))}
          </div>
        </div>
      ))}

      <button
        type="button"
        className={`${styles.item} ${path === '/apx' ? styles.itemActive : ''}`}
        style={{ marginTop: 14, opacity: 0.7 }}
        onClick={() => void navigate({ to: '/apx' })}
      >
        <span className={styles.bk4} aria-hidden="true" />
        <span className={styles.lab}>Appendix</span>
      </button>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          marginTop: 8,
          padding: '0 10px',
        }}
      >
        <button
          type="button"
          onClick={() => void navigate({ to: '/settings' })}
          title="Settings"
          aria-label="Settings"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 7,
            fontSize: '0.8rem',
            color: 'var(--color-text-dim)',
            background: 'transparent',
            border: 'none',
            cursor: 'pointer',
            padding: '4px 2px',
          }}
        >
          <svg
            width="15"
            height="15"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
          <span className={styles.lab}>Settings</span>
        </button>
        <span style={{ flex: 1 }} />
        <ThemeToggle
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: 28,
            height: 28,
            color: 'var(--color-text-dim)',
            background: 'transparent',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-sm)',
            cursor: 'pointer',
          }}
        />
      </div>

      <div className={styles.foot}>
        <span className={styles.kbd}>{mod}</span> <span className={styles.kbd}>K</span> pins ·{' '}
        <span className={styles.kbd}>Esc</span> tucks
      </div>
    </nav>
  );
}
