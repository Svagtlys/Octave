import { useCallback, useEffect, useState } from 'react';
import {
  createMargin,
  deleteMargin,
  fetchMargins,
  type MarginNoteT,
} from '../../lib/api/margins';
import styles from './MarginNotesPanel.module.css';

/**
 * The reading margin for one page (D5): jottings + pinned responses; a
 * "cite" toggle puts a note in the current prompt's ref tray (the parent
 * owns the tray and composes citations into the sent text).
 */
export default function MarginNotesPanel({
  sessionId,
  open,
  onClose,
  citedIds,
  onToggleCite,
}: {
  sessionId: string;
  /** Drawer state below 1760px (ignored when docked in-flow). */
  open: boolean;
  onClose: () => void;
  citedIds: Set<string>;
  onToggleCite: (note: MarginNoteT) => void;
}) {
  const [notes, setNotes] = useState<MarginNoteT[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    fetchMargins(sessionId).then(setNotes).catch(() => setNotes([]));
  }, [sessionId]);

  useEffect(() => {
    setNotes([]);
    load();
  }, [load]);

  const add = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setBusy(true);
    createMargin(sessionId, text)
      .then((row) => {
        setNotes((prev) => [...prev, row]);
        setDraft('');
      })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };

  return (
    <aside
      className={`${styles.panel} ${open ? styles.panelOpen : ''}`}
      aria-label="Page margin"
    >
      <div className={styles.sect}>
        Margin{' '}
        <button type="button" className={`${styles.delBtn} ${styles.drawerClose}`} onClick={onClose} aria-label="Close margin">
          ✕
        </button>
      </div>

      {notes.length === 0 && <p className={styles.empty}>Pin answers you keep needing — hover a response.</p>}

      {notes.map((n) => (
        <div key={n.id} className={`${styles.note} ${n.kind === 'pin' ? styles.notePin : ''}`}>
          {n.body}
          <div className={styles.noteMeta}>
            <span>{n.kind === 'pin' ? '📌 pinned' : '✎ note'}</span>
            <button
              type="button"
              className={`${styles.citeBtn} ${citedIds.has(n.id) ? styles.cited : ''}`}
              aria-pressed={citedIds.has(n.id)}
              onClick={() => onToggleCite(n)}
            >
              {citedIds.has(n.id) ? '✓ citing' : 'cite →'}
            </button>
            <button
              type="button"
              className={styles.delBtn}
              aria-label="Delete note"
              onClick={() => {
                setNotes((prev) => prev.filter((x) => x.id !== n.id));
                void deleteMargin(sessionId, n.id).catch(load);
              }}
            >
              ✕
            </button>
          </div>
        </div>
      ))}

      <div className={styles.addRow}>
        <input
          className={styles.addInput}
          value={draft}
          placeholder="jot something in the margin…"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') add();
          }}
        />
        <button type="button" className={styles.addBtn} onClick={add} disabled={busy || !draft.trim()}>
          +
        </button>
      </div>
    </aside>
  );
}
