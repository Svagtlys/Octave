import { useEffect, useState } from 'react';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { fetchNotebooks, type NotebookSummary } from '../../lib/api/notebooks';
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
      ? window.matchMedia('(min-width: 1024px)').matches
      : false
  );
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(min-width: 1024px)');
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

      <div className={styles.foot}>
        <span className={styles.kbd}>{mod}</span> <span className={styles.kbd}>K</span> pins ·{' '}
        <span className={styles.kbd}>Esc</span> tucks
      </div>
    </nav>
  );
}
