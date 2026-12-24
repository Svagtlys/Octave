import { useEffect, useState } from 'react';
import { PencilIcon, XIcon } from '../ui/icons';
import { useNavigate } from '@tanstack/react-router';
import { useConversations } from '../../lib/api/useConversations';
import {
  announceStickiesChanged,
  createSticky,
  dismissSticky,
  fetchStickies,
  type Sticky,
} from '../../lib/api/stickies';
import styles from './SideRail.module.css';

/**
 * The docked right rail (D5): pinned pages as card-tabs + the Now layer.
 * Rendered next to the page column at ≥1400px (CSS-gated); the floating
 * RibbonRail/StickiesLayer cover smaller screens.
 */
export default function SideRail() {
  const [stickies, setStickies] = useState<Sticky[]>([]);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState('');
  const navigate = useNavigate();
  const conversations = useConversations();
  const pinnedPages = conversations.sessions.filter((c) => c.pinned);

  useEffect(() => {
    const load = () =>
      fetchStickies().then((all) => setStickies(all.slice(0, 8))).catch(() => setStickies([]));
    void load();
    // live refresh: a note created (or dismissed) anywhere re-lands here
    window.addEventListener('octave:stickies-changed', load);
    return () => window.removeEventListener('octave:stickies-changed', load);
  }, []);

  const handleAdd = async () => {
    const text = draft.trim();
    if (!text) return;
    setDraft('');
    try {
      await createSticky(text, 'You');
      // broadcast re-triggers this rail's own reload listener (+ other views)
      announceStickiesChanged();
    } catch {
      setDraft(text); // keep the draft so the note isn't lost
    }
  };

  return (
    <aside className={styles.rail} aria-label="Pinned pages and Now">
      <div className={styles.sect}>Pinned</div>
      {pinnedPages.length === 0 && <p className={styles.empty}>Nothing pinned yet.</p>}
      {pinnedPages.slice(0, 4).map((p) => (
        <button
          key={p.id}
          type="button"
          className={`${styles.tab} ${styles.tabNo}`}
          onClick={() =>
            void navigate({ to: '/sessions/$sessionId', params: { sessionId: p.id } })
          }
        >
          <span className={styles.tabName}>{p.title ?? 'Untitled'}</span>
          <span className={styles.tabNote}>opened {relativeTime(p.last_activity)}</span>
        </button>
      ))}

      <div className={styles.sect}>Now</div>
      {stickies.length === 0 && <p className={styles.empty}>Quiet right now.</p>}
      {stickies.map((s, i) => (
        <div
          key={s.id}
          className={`${styles.sticky} ${i % 3 === 1 ? styles.stickyGreen : i % 3 === 2 ? styles.stickyBlue : ''}`}
        >
          {s.body}
          <button
            type="button"
            className={styles.x}
            aria-label="Dismiss note"
            onClick={() => {
              setStickies((prev) => prev.filter((x) => x.id !== s.id));
              void dismissSticky(s.id)
                .then(announceStickiesChanged)
                .catch(() => undefined);
            }}
          >
            <XIcon />
          </button>
        </div>
      ))}

      <div className={styles.addRow}>
        {adding ? (
          <div className={styles.addForm}>
            <input
              autoFocus
              className={styles.addInput}
              placeholder="Pin a note…"
              value={draft}
              maxLength={500}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleAdd();
                if (e.key === 'Escape') {
                  setAdding(false);
                  setDraft('');
                }
              }}
            />
            <button type="button" className={styles.addInk} onClick={() => void handleAdd()}>
              Pin
            </button>
            <button
              type="button"
              className={styles.addCancel}
              aria-label="Cancel note"
              onClick={() => {
                setAdding(false);
                setDraft('');
              }}
            >
              ✕
            </button>
          </div>
        ) : (
          <button type="button" className={styles.addNote} onClick={() => setAdding(true)}>
            <PencilIcon /> note
          </button>
        )}
      </div>
    </aside>
  );
}

function relativeTime(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms)) return '?';
  const mins = Math.floor(ms / 60000);
  if (mins < 60) return `${Math.max(mins, 1)}m`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}
