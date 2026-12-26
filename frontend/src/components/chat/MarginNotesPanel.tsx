import { useCallback, useEffect, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  createMargin,
  deleteMargin,
  fetchMargins,
  type MarginNoteT,
} from '../../lib/api/margins';
import { useShellChrome } from '../layout/ShellChrome';
import styles from './MarginNotesPanel.module.css';

/**
 * The reading margin for one page (D5). Mounted by the AppShell on every
 * route at the dock breakpoint: with a session it holds that page's
 * notes; without one it reads as the empty column it is (the desk keeps
 * its shape). Cite state lives in the shell so the chat composer's ref
 * tray and this panel agree.
 */
export default function MarginNotesPanel({
  sessionId,
  open,
  onClose,
}: {
  sessionId: string | null;
  /** Drawer state below the docking breakpoint (ignored when docked). */
  open: boolean;
  onClose: () => void;
}) {
  const { cited, toggleCite, marginVersion, requestJump } = useShellChrome();
  const [notes, setNotes] = useState<MarginNoteT[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    if (!sessionId) {
      setNotes([]);
      return;
    }
    fetchMargins(sessionId).then(setNotes).catch(() => setNotes([]));
  }, [sessionId]);

  useEffect(() => {
    setNotes([]);
    load();
  }, [load, marginVersion]);

  const add = () => {
    const text = draft.trim();
    if (!text || busy || !sessionId) return;
    setBusy(true);
    createMargin(sessionId, text)
      .then((row) => {
        setNotes((prev) => [...prev, row]);
        setDraft('');
      })
      .catch(() => undefined)
      .finally(() => setBusy(false));
  };

  const citedIds = new Set(cited.map((r) => r.id));

  // Not a page (ToC, notebook, appendix…): the column stands empty —
  // furniture, not decoration. No header, no hints.
  if (!sessionId) {
    return <aside className={styles.panel} aria-hidden="true" />;
  }

  return (
    <aside
      className={`${styles.panel} ${open ? styles.panelOpen : ''}`}
      aria-label="Page margin"
    >
      <div className={styles.sect}>
        Margin{' '}
        <button
          type="button"
          className={`${styles.delBtn} ${styles.drawerClose}`}
          onClick={onClose}
          aria-label="Close margin"
        >
          ✕
        </button>
      </div>

      <>
        {notes.length === 0 && (
          <p className={styles.empty}>
            Pin answers you keep needing — hover a response.
          </p>
        )}

        {notes.map((n) => (
            <div
              key={n.id}
              className={`${styles.note} ${n.kind === 'pin' ? styles.notePin : ''}`}
            >
              {/* Note body is markdown — same safe defaults as the chat
                  transcript (raw HTML escaped, links open in a new tab). */}
              <div className={styles.md}>
                <Markdown
                  remarkPlugins={[remarkGfm]}
                  components={{
                    a: ({ children, ...rest }) => (
                      <a {...rest} target="_blank" rel="noreferrer">
                        {children}
                      </a>
                    ),
                  }}
                >
                  {n.body}
                </Markdown>
              </div>
              <div className={styles.noteMeta}>
                <span>{n.kind === 'pin' ? '📌 pinned' : '✎ note'}</span>
                <button
                  type="button"
                  className={`${styles.citeBtn} ${citedIds.has(n.id) ? styles.cited : ''}`}
                  aria-pressed={citedIds.has(n.id)}
                  onClick={() => toggleCite(n)}
                >
                  {citedIds.has(n.id) ? '✓ citing' : 'cite →'}
                </button>
                {n.kind === 'pin' && n.source_seq != null && (
                  <button
                    type="button"
                    className={styles.citeBtn}
                    title="Jump to the message this was pinned from"
                    onClick={() => {
                      requestJump(n.source_seq as number);
                      if (open) onClose();
                    }}
                  >
                    ↖ jump
                  </button>
                )}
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
              placeholder="jot in the margin"
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') add();
              }}
            />
            <button
              type="button"
              className={styles.addBtn}
              onClick={add}
              disabled={busy || !draft.trim()}
            >
              +
            </button>
          </div>
      </>
    </aside>
  );
}
