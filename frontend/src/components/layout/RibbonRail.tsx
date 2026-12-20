// RibbonRail — pinned pages hang off the page edge (Notebook UI). Desktop:
// vertical ribbons at the right margin of the page column. ≤760px: the same
// pins become a horizontal chip strip (CSS handles the switch). Refetches on
// route changes and on the 'octave:pinned' window event (fired by the pin
// button in the page header).
import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { fetchSessions, type SessionSummary } from '../../lib/api/sessions';
import styles from './RibbonRail.module.css';

export const PINNED_EVENT = 'octave:pinned';
const RIBBON_COLORS = ['ribbonRed', 'ribbonBlue', 'ribbonGreen'] as const;
const MAX_RIBBONS = 4;

export default function RibbonRail() {
  const [pinned, setPinned] = useState<SessionSummary[]>([]);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const navigate = useNavigate();

  const load = useCallback(() => {
    fetchSessions(100)
      .then((page) => setPinned(page.items.filter((s) => s.pinned)))
      .catch(() => undefined); // the rail is decoration until it answers
  }, []);

  useEffect(() => {
    load();
  }, [load, pathname]);

  useEffect(() => {
    const refresh = () => load();
    window.addEventListener(PINNED_EVENT, refresh);
    return () => window.removeEventListener(PINNED_EVENT, refresh);
  }, [load]);

  if (pinned.length === 0) return null;
  const shown = pinned.slice(0, MAX_RIBBONS);

  const go = (id: string) =>
    void navigate({ to: '/sessions/$sessionId', params: { sessionId: id } });

  return (
    <>
      <nav className={styles.rail} aria-label="Pinned pages">
        {shown.map((s, i) => (
          <button
            key={s.id}
            type="button"
            className={`${styles.ribbon} ${styles[RIBBON_COLORS[i % RIBBON_COLORS.length]]}`}
            title={s.title ?? 'Untitled page'}
            onClick={() => go(s.id)}
          >
            {(s.title ?? 'Untitled').slice(0, 12)}
          </button>
        ))}
      </nav>
      <nav className={styles.chips} aria-label="Pinned pages">
        {shown.map((s, i) => (
          <button
            key={s.id}
            type="button"
            className={`${styles.chip} ${styles[RIBBON_COLORS[i % RIBBON_COLORS.length]]}`}
            onClick={() => go(s.id)}
          >
            {(s.title ?? 'Untitled').slice(0, 18)}
          </button>
        ))}
      </nav>
    </>
  );
}
