// One notebook's own table of contents: every page, newest first (E³: the
import { PinIcon, PlusIcon } from '../components/ui/icons';// top level shows only the 3 recent; here they all live).
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import {
  fetchNotebook,
  renameNotebook,
  type NotebookDetail,
} from '../lib/api/notebooks';
import { createSession } from '../lib/api/sessions';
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
  const navigate = useNavigate();

  const load = useCallback(() => {
    fetchNotebook(notebookId)
      .then((d) => {
        setDetail(d);
        setState('ready');
      })
      .catch(() => setState('error'));
  }, [notebookId]);

  useEffect(load, [load]);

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
              void navigate({ to: '/sessions/$sessionId', params: { sessionId: p.id } })
            }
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
        ))}
      </div>
    </div>
  );
}
