// The page ledger: a merged view of "what this page is made of" — files
// (images/PDFs mirrored or uploaded) AND the agent's tool calls. Every row
// carries a transcript `seq` so a click can jump to the response it was
// introduced in / used by (provenance), via the shared chrome jump. Two view
// modes: grouped Sections (Files / Activity — default) or a merged Timeline.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  deleteSessionFile,
  fileUrl,
  LEDGER_EVENT,
  listSessionLedger,
  uploadSessionFile,
  type FileMeta,
  type LedgerItem,
} from '../../lib/api/files';
import { useShellChrome } from '../layout/ShellChrome';
import FileLightbox from './FileLightbox';
import styles from './LedgerStrip.module.css';

type Mode = 'sections' | 'timeline';
const MODE_KEY = 'octave.ledgerMode';

function fileMetaOf(it: LedgerItem, sessionId: string): FileMeta {
  return {
    id: it.id,
    session_id: sessionId,
    filename: it.filename ?? 'file',
    mime: it.mime ?? 'application/octet-stream',
    size_bytes: it.size_bytes ?? 0,
    source: (it.source as FileMeta['source']) ?? 'upload',
    created_at: it.created_at,
  };
}

function sizeLabel(bytes: number): string {
  const k = bytes / 1024;
  return k > 1024 ? `${(k / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(k))} KB`;
}

function shortTool(it: LedgerItem): string {
  const name = it.label ?? it.exposed_tool ?? it.tool ?? 'tool';
  // mcp__server__tool → server/tool; keep it short.
  return name.replace(/^mcp__/, '').replace(/__/g, ' / ');
}

export default function LedgerStrip({ sessionId }: { sessionId: string }) {
  const [items, setItems] = useState<LedgerItem[] | null>(null);
  const [mode, setMode] = useState<Mode>(() => {
    try {
      const v = localStorage.getItem(MODE_KEY);
      return v === 'timeline' ? 'timeline' : 'sections';
    } catch {
      return 'sections';
    }
  });
  const [open, setOpen] = useState<FileMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const { requestJump } = useShellChrome();

  const setViewMode = (m: Mode) => {
    setMode(m);
    try {
      localStorage.setItem(MODE_KEY, m);
    } catch {
      /* ignore */
    }
  };

  const load = useCallback(() => {
    listSessionLedger(sessionId)
      .then((list) => {
        setItems(list);
        setError(null);
      })
      .catch(() => setError('Could not read the page ledger.'));
  }, [sessionId]);

  // After a send, the server mirrors images/tool calls on the WS path while
  // this fetch rides HTTP — nudge twice with backoff so a fresh page settles.
  const loadSettled = useCallback(() => {
    load();
    let delay = 700;
    for (let i = 0; i < 2; i++) {
      delay += 900;
      window.setTimeout(load, delay);
    }
  }, [load]);

  useEffect(() => {
    setItems(null);
    setOpen(null);
    load();
  }, [load]);

  useEffect(() => {
    const refetch = () => loadSettled();
    window.addEventListener(LEDGER_EVENT, refetch);
    return () => window.removeEventListener(LEDGER_EVENT, refetch);
  }, [loadSettled]);

  const { files, touched, activity } = useMemo(() => {
    const list = items ?? [];
    return {
      files: list.filter((i) => i.kind === 'file'),
      touched: list.filter((i) => i.kind === 'touched'),
      activity: list.filter((i) => i.kind === 'tool_call'),
    };
  }, [items]);

  const jump = (seq: number | null) => {
    if (seq != null) requestJump(seq);
  };

  const isEmpty = items !== null && items.length === 0;

  // A file row: thumbnail (click → lightbox) + a jump badge (→ transcript).
  const FileThumb = ({ it }: { it: LedgerItem }) => {
    const meta = fileMetaOf(it, sessionId);
    const isImg = (it.mime ?? '').startsWith('image/');
    const nSeqs = it.seqs?.length ?? 0;
    return (
      <div className={styles.thumbWrap}>
        <button
          type="button"
          className={styles.thumb}
          title={`${it.filename} · ${sizeLabel(it.size_bytes ?? 0)} · ${
            it.source === 'chat' ? 'from chat' : 'uploaded'
          }`}
          onClick={() => setOpen(meta)}
        >
          {isImg ? (
            <img src={fileUrl(it.id)} alt={it.filename ?? 'file'} loading="lazy" />
          ) : (
            <span className={styles.pdfGlyph}>PDF</span>
          )}
          <span className={styles.cap}>{it.filename}</span>
        </button>
        {it.seq != null && (
          <button
            type="button"
            className={styles.jump}
            title={
              nSeqs > 1
                ? `Appears in ${nSeqs} places — jump to first`
                : `Jump to where “${it.filename}” entered the page`
            }
            aria-label={`Jump to source of ${it.filename}`}
            onClick={() => jump(it.seq)}
          >
            ↳{nSeqs > 1 ? nSeqs : ''}
          </button>
        )}
      </div>
    );
  };

  const ActivityRow = ({ it }: { it: LedgerItem }) => {
    const [open, setOpen] = useState(false);
    const hasDetail = Boolean(it.arguments) || it.output != null;
    return (
      <div className={styles.actBlock}>
        <div className={styles.actRow}>
          <span className={styles.glyph} aria-hidden="true">
            ⚙
          </span>
          <span className={`${styles.actName} ${it.is_error ? styles.errText : ''}`} title={shortTool(it)}>
            {shortTool(it)}
          </span>
          {it.is_error && <span className={styles.errTag}>failed</span>}
          {hasDetail && (
            <button
              type="button"
              className={styles.expandBtn}
              aria-expanded={open}
              title={open ? 'Hide input and output' : 'Show input and output'}
              onClick={() => setOpen((v) => !v)}
            >
              {open ? '▾' : '▸'}
            </button>
          )}
          {it.seq != null && (
            <button
              type="button"
              className={styles.jumpBtn}
              title="Jump to this tool call in the transcript"
              aria-label={`Jump to ${shortTool(it)} in the transcript`}
              onClick={() => jump(it.seq!)}
            >
              ↳ {it.seq}
            </button>
          )}
        </div>
        {open && hasDetail && (
          <div className={styles.detail}>
            {it.arguments ? (
              <div className={styles.detailBlock}>
                <div className={styles.detailLabel}>Input</div>
                <pre className={styles.detailPre}>
                  {it.arguments}
                  {it.arguments_truncated ? ' …(truncated)' : ''}
                </pre>
              </div>
            ) : null}
            {it.output != null ? (
              <div className={styles.detailBlock}>
                <div className={styles.detailLabel}>
                  Output{it.is_error ? ' · error' : ''}
                </div>
                <pre
                  className={`${styles.detailPre} ${it.is_error ? styles.detailErr : ''}`}
                >
                  {it.output}
                  {it.output_truncated ? ' …(truncated)' : ''}
                </pre>
              </div>
            ) : null}
          </div>
        )}
      </div>
    );
  };

  // A file the agent wrote/edited (path-only, from write/edit tool args).
  const TouchedRow = ({ it }: { it: LedgerItem }) => {
    const n = it.count ?? 1;
    const hint = it.deleted ? 'deleted' : n > 1 ? `edited ×${n}` : 'edited';
    return (
      <button
        type="button"
        className={styles.actRow}
        disabled={it.seq == null}
        title={it.seq != null ? `Jump to “${it.path ?? it.filename}” in the transcript` : it.path ?? ''}
        onClick={() => jump(it.seq)}
      >
        <span className={styles.glyph} aria-hidden="true">
          {it.deleted ? '🗑' : '✎'}
        </span>
        <span className={`${styles.actName} ${it.deleted ? styles.deleted : ''}`}>
          {it.path ?? it.filename}
        </span>
        <span className={`${styles.jumpHint} ${it.deleted ? styles.deleted : ''}`}>{hint}</span>
      </button>
    );
  };

  return (
    <div className={styles.wrap}>
      <div className={styles.head}>
        <span className={styles.title}>Ledger</span>
        <div className={styles.modes} role="group" aria-label="Ledger view">
          <button
            type="button"
            className={`${styles.modeBtn} ${mode === 'sections' ? styles.modeBtnOn : ''}`}
            onClick={() => setViewMode('sections')}
            aria-pressed={mode === 'sections'}
          >
            Sections
          </button>
          <button
            type="button"
            className={`${styles.modeBtn} ${mode === 'timeline' ? styles.modeBtnOn : ''}`}
            onClick={() => setViewMode('timeline')}
            aria-pressed={mode === 'timeline'}
          >
            Timeline
          </button>
        </div>
        <button type="button" className={styles.refresh} onClick={load} aria-label="Refresh ledger">
          ↻
        </button>
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif,application/pdf"
          style={{ display: 'none' }}
          onChange={async (e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            if (!f) return;
            setUploading(true);
            try {
              await uploadSessionFile(sessionId, f);
              setError(null);
              load();
            } catch (err) {
              setError(err instanceof Error ? err.message : 'upload failed');
            } finally {
              setUploading(false);
            }
          }}
        />
        <button
          type="button"
          className={styles.refresh}
          onClick={() => fileInputRef.current?.click()}
          aria-label="Attach a file to this page"
          disabled={uploading}
        >
          {uploading ? '…' : '+ file'}
        </button>
      </div>

      {error && <p className={styles.fine}>{error}</p>}
      {items === null && !error && <p className={styles.fine}>…</p>}
      {isEmpty && <p className={styles.fine}>nothing here yet</p>}

      {items && items.length > 0 && mode === 'sections' && (
        <>
          {(files.length > 0 || touched.length > 0) && (
            <>
              <div className={styles.sect}>Files · {files.length + touched.length}</div>
              {files.length > 0 && (
                <div className={styles.grid}>
                  {files.map((it) => (
                    <FileThumb key={it.id} it={it} />
                  ))}
                </div>
              )}
              {touched.length > 0 && (
                <div className={styles.actList}>
                  {touched.map((it) => (
                    <TouchedRow key={it.id} it={it} />
                  ))}
                </div>
              )}
            </>
          )}
          {activity.length > 0 && (
            <>
              <div className={styles.sect}>Activity · {activity.length}</div>
              <div className={styles.actList}>
                {activity.map((it) => (
                  <ActivityRow key={it.id} it={it} />
                ))}
              </div>
            </>
          )}
        </>
      )}

      {items && items.length > 0 && mode === 'timeline' && (
        <div className={styles.timeline}>
          {items.map((it) => {
            if (it.kind === 'file') {
              return (
                <div key={it.id} className={styles.tlFile}>
                  <FileThumb it={it} />
                </div>
              );
            }
            if (it.kind === 'touched') return <TouchedRow key={it.id} it={it} />;
            return <ActivityRow key={it.id} it={it} />;
          })}
        </div>
      )}

      {open && (
        <FileLightbox
          file={open}
          onClose={() => setOpen(null)}
          onRemove={async () => {
            await deleteSessionFile(open.id);
            setOpen(null);
            load();
          }}
        />
      )}
    </div>
  );
}
