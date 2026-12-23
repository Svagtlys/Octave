// The table of contents — Octave's front page (Notebook UI, E³). Notebooks
import { DotsIcon, PencilIcon, PinIcon, PlusIcon } from '../components/ui/icons';// newest-activity-first with their 3 most-recent pages each; the Appendix
// lives at the bottom as a quiet line item (settings are once-a-year pages).
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import {
  createNotebook,
  fetchNotebooks,
  renameNotebook,
  type NotebookSummary,
} from '../lib/api/notebooks';
import { createSession, deleteSession, restoreSession, updateSession } from '../lib/api/sessions';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import HealthStatus from '../components/HealthStatus';
import styles from './TableOfContentsView.module.css';

function todayLabel(): string {
  return new Date().toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'short',
    day: 'numeric',
  });
}

function whenLabel(iso: string): string {
  const then = new Date(iso);
  const days = Math.floor((Date.now() - then.getTime()) / 86_400_000);
  if (days <= 0) return then.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  if (days === 1) return 'yesterday';
  if (days < 7) return then.toLocaleDateString(undefined, { weekday: 'short' });
  return then.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export default function TableOfContentsView() {
  const [notebooks, setNotebooks] = useState<NotebookSummary[]>([]);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState('');
  // Housekeeping (rename/move): one open notebook rename, one open page
  // menu, and at most one page in edit mode. Transparent backdrop closes.
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [menu, setMenu] = useState<string | null>(null);
  const [pageEdit, setPageEdit] = useState<{ id: string; value: string } | null>(null);
  const [moveDraft, setMoveDraft] = useState<{ id: string; to: string } | null>(null);
  // G delete: one row in inline-confirm state + one undoable tombstone.
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [undoSlot, setUndoSlot] = useState<{ id: string; title: string } | null>(null);
  const [notice, setNotice] = useState('');
  const navigate = useNavigate();
  const auth = useAuth();

  const load = useCallback(() => {
    fetchNotebooks()
      .then((list) => {
        setNotebooks(list);
        setState('ready');
      })
      .catch(() => setState('error'));
  }, []);

  useEffect(load, [load]);

  const addNotebook = useCallback(async () => {
    const name = draft.trim();
    if (!name) return;
    try {
      const created = await createNotebook(name);
      setDraft('');
      setAdding(false);
      void navigate({ to: '/n/$notebookId', params: { notebookId: created.id } });
    } catch {
      /* keep the draft */
    }
  }, [draft, navigate]);

  const openPage = useCallback(
    (id: string) =>
      void navigate({ to: '/sessions/$sessionId', params: { sessionId: id } }),
    [navigate],
  );

  const closeMenu = useCallback(() => {
    setMenu(null);
    setPageEdit(null);
    setMoveDraft(null);
    setConfirmDelete(null);
  }, []);

  const deletePage = useCallback(
    async (id: string, title: string) => {
      try {
        await deleteSession(id);
        setMenu(null);
        setConfirmDelete(null);
        load();
        setUndoSlot({ id, title: title || 'Untitled page' });
        window.setTimeout(() => setUndoSlot(null), 8000);
      } catch (err) {
        setNotice(
          err instanceof ApiError && err.status === 409
            ? 'That page is still running — stop its agent first.'
            : 'Could not delete that page.',
        );
        window.setTimeout(() => setNotice(''), 5000);
      }
    },
    [load],
  );

  const undoDelete = useCallback(() => {
    if (!undoSlot) return;
    void restoreSession(undoSlot.id).then(() => {
      setUndoSlot(null);
      load();
    });
  }, [undoSlot, load]);

  const saveNotebookRename = useCallback(async () => {
    if (!renaming) return;
    const name = renaming.name.trim();
    if (!name) return;
    try {
      await renameNotebook(renaming.id, name);
      setRenaming(null);
      load();
    } catch {
      /* keep the editor open with the draft */
    }
  }, [renaming, load]);

  const savePageRename = useCallback(async () => {
    if (!pageEdit) return;
    const title = pageEdit.value.trim();
    if (!title) return;
    try {
      await updateSession(pageEdit.id, { title });
      closeMenu();
      load();
    } catch {
      /* keep the editor open */
    }
  }, [pageEdit, closeMenu, load]);

  const savePageMove = useCallback(async () => {
    if (!moveDraft || !moveDraft.to) return;
    try {
      await updateSession(moveDraft.id, { notebook_id: moveDraft.to });
      closeMenu();
      load();
    } catch {
      /* keep the picker open */
    }
  }, [moveDraft, closeMenu, load]);

  const newPage = useCallback(
    async (notebookId: string) => {
      try {
        const session = await createSession(undefined, notebookId);
        void navigate({
          to: '/sessions/$sessionId',
          params: { sessionId: session.id },
        });
      } catch {
        /* ToC retry: the button just does nothing; rare enough */
      }
    },
    [navigate],
  );

  return (
    <div className={styles.page}>
      <header className={styles.masthead}>
        <div className={styles.wordmark}>Octave</div>
        <div className={styles.where}>
          <span title={todayLabel()}>{todayLabel()}</span>
          {auth.user ? (
            <button
              type="button"
              className={styles.signOut}
              onClick={() => void auth.logout()}
            >
              {auth.user.display_name} · sign out
            </button>
          ) : null}
        </div>
      </header>

      {state === 'loading' && (
        <p className={styles.faint} role="status">
          Opening the book…
        </p>
      )}
      {state === 'error' && (
        <p className={styles.faint} role="alert">
          Couldn&apos;t reach the bookshelf.{' '}
          <button type="button" className={styles.linkish} onClick={load}>
            Retry
          </button>
        </p>
      )}

      {state === 'ready' && notebooks.length === 0 && (
        <p className={styles.faint}>
          Nothing written yet. Start a notebook — a project, a room, a worry.
        </p>
      )}

      {menu !== null && (
        <button
          type="button"
          className={styles.menuBackdrop}
          aria-label="Close actions"
          onClick={closeMenu}
        />
      )}

      {notebooks.map((nb) => (
        <section key={nb.id} className={styles.notebook}>
          <div className={styles.notebookHeadRow}>
            {renaming?.id === nb.id ? (
              <span className={styles.inlineRename}>
                <input
                  autoFocus
                  className={styles.addInput}
                  value={renaming.name}
                  maxLength={120}
                  aria-label="Notebook name"
                  onChange={(e) => setRenaming({ id: nb.id, name: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void saveNotebookRename();
                    if (e.key === 'Escape') setRenaming(null);
                  }}
                />
                <button
                  type="button"
                  className={styles.linkish}
                  onClick={() => void saveNotebookRename()}
                >
                  save
                </button>
              </span>
            ) : (
              <>
                <button
                  type="button"
                  className={styles.notebookHead}
                  onClick={() =>
                    void navigate({ to: '/n/$notebookId', params: { notebookId: nb.id } })
                  }
                >
                  <span className={styles.notebookName}>{nb.name}</span>
                  <span className={styles.leaders} />
                  <span className={styles.pgcount}>{nb.page_count} pp.</span>
                </button>
                <button
                  type="button"
                  className={styles.actionBtn}
                  aria-label={`Rename ${nb.name}`}
                  title="Rename notebook"
                  onClick={() => setRenaming({ id: nb.id, name: nb.name })}
                >
                  <PencilIcon />
                </button>
                <button
                  type="button"
                  className={styles.newPageBtn}
                  aria-label={`New page in ${nb.name}`}
                  onClick={() => void newPage(nb.id)}
                >
                  <PlusIcon /> page
                </button>
              </>
            )}
          </div>
          {nb.recent_pages.length > 0 && (
            <div className={styles.pageList}>
              {nb.recent_pages.map((p) => (
                <span key={p.id} className={styles.pageItem}>
                  {pageEdit?.id === p.id ? (
                    <span className={styles.inlineRename}>
                      <input
                        autoFocus
                        className={styles.addInput}
                        value={pageEdit.value}
                        maxLength={200}
                        aria-label="Page title"
                        onChange={(e) => setPageEdit({ id: p.id, value: e.target.value })}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void savePageRename();
                          if (e.key === 'Escape') closeMenu();
                        }}
                      />
                      <button
                        type="button"
                        className={styles.linkish}
                        onClick={() => void savePageRename()}
                      >
                        save
                      </button>
                    </span>
                  ) : (
                    <>
                      <button
                        type="button"
                        className={styles.pageRow}
                        onClick={() => openPage(p.id)}
                      >
                        {p.pinned && (
                          <span className={styles.pinMark}>
                            <PinIcon filled />
                          </span>
                        )}
                        <span>{p.title ?? 'Untitled page'}</span>
                        <span className={styles.leaders} />
                        <span className={styles.pgcount}>{whenLabel(p.last_activity)}</span>
                      </button>
                      <button
                        type="button"
                        className={styles.actionBtn}
                        aria-label={`Actions for ${p.title ?? 'Untitled page'}`}
                        onClick={() => setMenu(menu === p.id ? null : p.id)}
                      >
                        <DotsIcon />
                      </button>
                      {menu === p.id && (
                        <span className={styles.pageMenu}>
                          {moveDraft?.id === p.id ? (
                            <span className={styles.moveRow}>
                              <select
                                autoFocus
                                className={styles.moveSelect}
                                aria-label="Move page to notebook"
                                value={moveDraft.to}
                                onChange={(e) =>
                                  setMoveDraft({ id: p.id, to: e.target.value })
                                }
                              >
                                <option value="" disabled>
                                  Move to…
                                </option>
                                {notebooks
                                  .filter((other) => other.id !== nb.id)
                                  .map((other) => (
                                    <option key={other.id} value={other.id}>
                                      {other.name}
                                    </option>
                                  ))}
                              </select>
                              <button
                                type="button"
                                className={styles.linkish}
                                disabled={!moveDraft.to}
                                onClick={() => void savePageMove()}
                              >
                                go
                              </button>
                            </span>
                          ) : (
                            <>
                              <button
                                type="button"
                                className={styles.menuBtn}
                                onClick={() => {
                                  setMoveDraft(null);
                                  setPageEdit({ id: p.id, value: p.title ?? '' });
                                }}
                              >
                                <PencilIcon /> rename
                              </button>
                              <button
                                type="button"
                                className={styles.menuBtn}
                                disabled={notebooks.length < 2}
                                title={
                                  notebooks.length < 2
                                    ? 'Bind another notebook first'
                                    : undefined
                                }
                                onClick={() => setMoveDraft({ id: p.id, to: '' })}
                              >
                                ⇄ move to…
                              </button>
                            </>
                          )}
                          {confirmDelete === p.id ? (
                            <span className={styles.confirmRow}>
                              delete “{(p.title ?? 'Untitled page').slice(0, 30)}”?
                              <button
                                type="button"
                                className={styles.dangerBtn}
                                onClick={() => void deletePage(p.id, p.title ?? '')}
                              >
                                delete
                              </button>
                              <button
                                type="button"
                                className={styles.menuBtn}
                                onClick={() => setConfirmDelete(null)}
                              >
                                keep
                              </button>
                            </span>
                          ) : (
                            <button
                              type="button"
                              className={styles.menuBtn}
                              onClick={() => setConfirmDelete(p.id)}
                            >
                              🗑 delete
                            </button>
                          )}
                        </span>
                      )}
                    </>
                  )}
                </span>
              ))}
            </div>
          )}
        </section>
      ))}

      {notice && <p className={styles.noticeRow}>{notice}</p>}
      {undoSlot && (
        <div className={styles.snackbar} role="status">
          deleted “{undoSlot.title}”
          <button type="button" className={styles.menuBtn} onClick={undoDelete}>
            Undo
          </button>
        </div>
      )}

      <div className={styles.addRow}>
        {adding ? (
          <span className={styles.addForm}>
            <input
              autoFocus
              className={styles.addInput}
              placeholder="Notebook name…"
              value={draft}
              maxLength={120}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void addNotebook();
                if (e.key === 'Escape') {
                  setAdding(false);
                  setDraft('');
                }
              }}
            />
            <button type="button" className={styles.linkish} onClick={() => void addNotebook()}>
              Bind it
            </button>
          </span>
        ) : (
          <button type="button" className={styles.addNotebook} onClick={() => setAdding(true)}>
            <PlusIcon /> new notebook
          </button>
        )}
      </div>

      <button
        type="button"
        className={styles.appendix}
        onClick={() => void navigate({ to: '/apx' })}
      >
        <span className={styles.appendixName}>Appendix</span>
        <span className={styles.appendixHint}>machines · pens · household</span>
        <span className={styles.leaders} />
        <span className={styles.pgcount}>back of the book</span>
      </button>

      <footer className={styles.tocFooter}>
        <HealthStatus />
      </footer>
    </div>
  );
}
