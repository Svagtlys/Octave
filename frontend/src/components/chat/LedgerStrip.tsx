// The page ledger (docs/TODO.md "view context-ledger items"): every
import { XIcon } from '../ui/icons';// image/PDF that lives behind this page — chat attachments mirrored at
// send, plus explicit uploads. Thumbnails; click opens the lightbox
// (browser-native PDF frame, image fit). The first rung of the ink
// staircase: anything shown here will become drawable.

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteSessionFile,
  fileUrl,
  LEDGER_EVENT,
  listSessionFiles,
  uploadSessionFile,
  type FileMeta,
} from '../../lib/api/files';
import styles from './LedgerStrip.module.css';

function label(f: FileMeta): string {
  const k = f.size_bytes / 1024;
  const size = k > 1024 ? `${(k / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(k))} KB`;
  return `${f.filename} · ${size} · ${f.source === 'chat' ? 'from chat' : 'uploaded'}`;
}

export default function LedgerStrip({ sessionId }: { sessionId: string }) {
  const [files, setFiles] = useState<FileMeta[] | null>(null);
  const [open, setOpen] = useState<FileMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(() => {
    listSessionFiles(sessionId)
      .then((f) => {
        setFiles(f);
        setError(null);
      })
      .catch(() => setError('Could not read the page ledger.'));
  }, [sessionId]);

  // After a send, the server mirrors images on the WS path while this
  // fetch rides HTTP — the first answer can legitimately lag. Nudge
  // twice with backoff; users never wait on a race.
  const loadSettled = useCallback(() => {
    load();
    let delay = 700;
    for (let i = 0; i < 2; i++) {
      delay += 900;
      window.setTimeout(load, delay);
    }
  }, [load]);

  useEffect(() => {
    setFiles(null);
    setOpen(null);
    load();
  }, [load]);

  useEffect(() => {
    const refetch = () => loadSettled();
    window.addEventListener(LEDGER_EVENT, refetch);
    return () => window.removeEventListener(LEDGER_EVENT, refetch);
  }, [loadSettled]);

  return (
    <div className={styles.wrap}>
      <div className={styles.head}>
        <span className={styles.title}>Ledger</span>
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
      {files === null && !error && <p className={styles.fine}>…</p>}
      {files?.length === 0 && <p className={styles.fine}>nothing attached yet</p>}
      {files && files.length > 0 && (
        <div className={styles.grid}>
          {files.map((f) => (
            <button
              key={f.id}
              type="button"
              className={styles.thumb}
              title={label(f)}
              onClick={() => setOpen(f)}
            >
              {f.mime.startsWith('image/') ? (
                <img src={fileUrl(f.id)} alt={f.filename} loading="lazy" />
              ) : (
                <span className={styles.pdfGlyph}>PDF</span>
              )}
            </button>
          ))}
        </div>
      )}

      {open && (
        <div className={styles.lightbox} role="dialog" aria-label={open.filename} onClick={() => setOpen(null)}>
          <div className={styles.frame} onClick={(e) => e.stopPropagation()}>
            <div className={styles.lbHead}>
              <span>{open.filename}</span>
              <span className={styles.lbActions}>
                <a href={fileUrl(open.id)} download={open.filename} className={styles.dl}>
                  save ↓
                </a>{' '}
                <button
                  type="button"
                  className={styles.del}
                  title="Remove from the ledger"
                  onClick={async () => {
                    await deleteSessionFile(open.id);
                    setOpen(null);
                    load();
                  }}
                >
                  remove
                </button>{' '}
                <button type="button" className={styles.close} onClick={() => setOpen(null)} aria-label="Close">
                  <XIcon />
                </button>
              </span>
            </div>
            {open.mime.startsWith('image/') ? (
              <img src={fileUrl(open.id)} alt={open.filename} className={styles.lbImage} />
            ) : (
              <iframe src={fileUrl(open.id)} title={open.filename} className={styles.lbPdf} />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
