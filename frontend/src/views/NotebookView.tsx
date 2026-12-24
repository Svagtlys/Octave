// One notebook's own table of contents: every page, newest first (E³: the
import { PinIcon, PlusIcon } from '../components/ui/icons';// top level shows only the 3 recent; here they all live).
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import {
  fetchNotebook,
  renameNotebook,
  type NotebookDetail,
} from '../lib/api/notebooks';
import { createSession, deleteSession, restoreSession, updateSession } from '../lib/api/sessions';
import { ApiError } from '../lib/api/client';
import { useConversations } from '../lib/api/useConversations';
import styles from './TableOfContentsView.module.css';

interface NotebookViewProps {
  notebookId: string;
}

function whenLabel(iso: string): string {
  const then = new Date(iso);
  const days = Math.floor((Date.now() - then.getTime()) / 86_400_000);
  if (days <= 0)
    return then.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  if (days === 1) return 'yesterday';
  if (days < 7) return then.toLocaleDateString(undefined, { weekday: 'short' });
  return then.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export default function NotebookView({ notebookId }: NotebookViewProps) {
  const [detail, setDetail] = useState<NotebookDetail | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState('');
  // inline page rename (user: rename from the notebook ToC too)
  const [pageEdit, setPageEdit] = useState<{ id: string; value: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [undoSlot, setUndoSlot] = useState<{ id: string; title: string } | null>(null);
  const [notice, setNotice] = useState('');

  const conversations = useConversations();
  const navigate = useNavigate();


  const savePageName = useCallback(async () => {
    if (!pageEdit || !detail) return;
    const title = pageEdit.value.trim();
    const target = pageEdit.id;
    setPageEdit(null);
    const current = detail.pages.find((x) => x.id === target)?.title ?? '';
    if (!title || title === current) return;
    try {
      await updateSession(target, { title });
      setDetail({ ...detail, pages: detail.pages.map((x) => (x.id === target ? { ...x, title } : x)) });
      void conversations.refresh();
    } catch {
      /* keep the optimistic edit; a reload reconciles */
    }
  }, [pageEdit, detail, conversations]);

  const load = useCallback(() => {
    fetchNotebook(notebookId)
      .then((d) => {
        setDetail(d);
        setState('ready');
      })
      .catch(() => setState('error'));
  }, [notebookId]);

  useEffect(load, [load]);

  const deletePage = useCallback(
    async (id: string, title: string) => {
      try {
        await deleteSession(id);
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

  const saveName = useCallback(async () => {
    const name = draft.trim();
    setRenaming(false);
    if (!name || !detail || name === detail.name) return;
    try {
      await renameNotebook(detail.id, name);
      setDetail({ ...detail, name });
    } catch {
      /* revert to server truth */
      load();
    }
  }, [draft, detail, load]);

  const newPage = useCallback(async () => {
    try {
      const session = await createSession(undefined, notebookId);
      void navigate({ to: '/sessions/$sessionId', params: { sessionId: session.id } });
    } catch {
      /* button no-ops; the user retries */
    }
  }, [notebookId, navigate]);

  if (state === 'loading') {
    return (
      <div className={styles.page}>
        <p className={styles.faint} role="status">Turning to the section…</p>
      </div>
    );
  }
  if (state === 'error' || !detail) {
    return (
      <div className={styles.page}>
        <p className={styles.faint} role="alert">This notebook isn&apos;t here.</p>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.masthead}>
        <button
          type="button"
          className={styles.linkish}
          onClick={() => void navigate({ to: '/' })}
        >
          ← contents
        </button>
        <div className={styles.where}>
          <button type="button" className={styles.newPageBtn} onClick={() => void newPage()}>
            <PlusIcon /> new page
          </button>
        </div>
      </header>

      {renaming ? (
        <h1 style={{ margin: '14px 0 2px' }}>
          <input
            autoFocus
            className={styles.addInput}
            value={draft}
            maxLength={120}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => void saveName()}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void saveName();
              if (e.key === 'Escape') setRenaming(false);
            }}
          />
        </h1>
      ) : (
        <h1
          style={{ margin: '14px 0 2px', cursor: 'pointer' }}
          title="Rename"
          onClick={() => {
            setDraft(detail.name);
            setRenaming(true);
          }}
        >
          {detail.name}
        </h1>
      )}
      <p className={styles.faint}>
        {detail.pages.length} pages · newest first
      </p>

      <div className={styles.pageList} style={{ marginLeft: 0, marginTop: 10 }}>
        {detail.pages.map((p) => (
          <button
            key={p.id}
            type="button"
            className={styles.pageRow}
            onClick={() =>
              confirmDelete === p.id
                ? undefined
                : void navigate({ to: '/sessions/$sessionId', params: { sessionId: p.id } })
            }
          >
            {p.pinned && (
              <span className={styles.pinMark}>
                <PinIcon filled />
              </span>
            )}
            {pageEdit?.id === p.id ? (
              <input
                autoFocus
                className={styles.addInput}
                value={pageEdit.value}
                maxLength={120}
                onClick={(e) => e.stopPropagation()}
                onChange={(e) => setPageEdit({ id: p.id, value: e.target.value })}
                onBlur={() => void savePageName()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void savePageName();
                  if (e.key === 'Escape') setPageEdit(null);
                }}
              />
            ) : (
              <span className={styles.pageTitle}>{p.title ?? 'Untitled page'}</span>
            )}
            {pageEdit?.id !== p.id && confirmDelete !== p.id && (
              <span
                className={styles.editMark}
                role="button"
                tabIndex={-1}
                title="Rename page"
                onClick={(e) => {
                  e.stopPropagation();
                  setPageEdit({ id: p.id, value: p.title ?? '' });
                }}
              >
                ✎
              </span>
            )}
            {pageEdit?.id !== p.id && confirmDelete !== p.id && (
              <span
                className={styles.editMark}
                role="button"
                tabIndex={-1}
                title="Delete page"
                onClick={(e) => {
                  e.stopPropagation();
                  setConfirmDelete(p.id);
                }}
              >
                🗑
              </span>
            )}
            {confirmDelete === p.id && (
              <span
                className={styles.confirmRow}
                onClick={(e) => e.stopPropagation()}
              >
                delete “{(p.title ?? 'Untitled page').slice(0, 24)}”?
                <span
                  role="button"
                  tabIndex={0}
                  className={styles.dangerBtn}
                  onClick={() => void deletePage(p.id, p.title ?? '')}
                >
                  delete
                </span>
                <span
                  role="button"
                  tabIndex={0}
                  className={styles.menuBtn}
                  onClick={() => setConfirmDelete(null)}
                >
                  keep
                </span>
              </span>
            )}
            <span className={styles.leaders} />
            <span className={styles.pgcount}>{whenLabel(p.last_activity)}</span>
          </button>
        ))}
      </div>

      {notice && <p className={styles.noticeRow}>{notice}</p>}
      {undoSlot && (
        <div className={styles.snackbar} role="status">
          deleted “{undoSlot.title}”
          <button type="button" className={styles.menuBtn} onClick={undoDelete}>
            Undo
          </button>
        </div>
      )}
    </div>
  );
}
