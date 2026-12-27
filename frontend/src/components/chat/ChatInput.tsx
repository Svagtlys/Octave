import { useCallback, useEffect, useRef, useState } from 'react';
import type { ChangeEvent, DragEvent, KeyboardEvent, ClipboardEvent } from 'react';
import { Button, Textarea } from '../ui';
import type { DocAttachment, ImageAttachment } from '../../lib/api/useSessionSocket';
import { MicIcon, PaperclipIcon } from '../ui/icons';
import { transcribeClip } from '../../lib/api/speech';
import { notifyLedgerChanged } from '../../lib/api/files';
import { MicRecorder } from '../../lib/audio/wavrecorder';
import styles from './ChatInput.module.css';

/** ~6 visible rows before the textarea stops growing and scrolls. */
const MAX_GROW_PX = 132;

const IMAGE_MIMES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
const PDF_MIME = 'application/pdf';
const ACCEPTED_MIMES = [...IMAGE_MIMES, PDF_MIME];
/** Binary size cap per image (backend allows ~6 MB; stay under). */
const MAX_IMAGE_BYTES = 6 * 1024 * 1024;
const MAX_IMAGES = 4;
const MAX_DOCS = 3;
const MAX_DOC_BYTES = 12 * 1024 * 1024;

export interface ChatInputProps {
  /** Called with trimmed text (+ any attachments); the input clears. */
  onSend: (text: string, images: ImageAttachment[], docs?: DocAttachment[]) => void;
  /** Disables the textarea and Send button (socket not open). */
  disabled: boolean;
}

type AttachmentResult =
  | (ImageAttachment & { kind: 'image' })
  | (DocAttachment & { kind: 'doc' })
  | string;

function fileToAttachment(file: File): Promise<AttachmentResult> {
  // resolves with an attachment, or a human-readable rejection string
  if (!ACCEPTED_MIMES.includes(file.type)) {
    return Promise.resolve(`${file.name}: images or PDF only`);
  }
  if (file.type === PDF_MIME) {
    if (file.size > MAX_DOC_BYTES) {
      return Promise.resolve(`${file.name}: PDF over ${MAX_DOC_BYTES / 1024 / 1024} MB`);
    }
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result);
        resolve({
          kind: 'doc',
          name: file.name,
          mimeType: PDF_MIME,
          data: dataUrl.slice(dataUrl.indexOf(',') + 1),
        });
      };
      reader.onerror = () => resolve(`${file.name}: read failed`);
      reader.readAsDataURL(file);
    });
  }
  if (file.size > MAX_IMAGE_BYTES) {
    return Promise.resolve(`${file.name}: over ${MAX_IMAGE_BYTES / 1024 / 1024} MB`);
  }
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result);
      const comma = dataUrl.indexOf(',');
      resolve({
        kind: 'image',
        data: dataUrl.slice(comma + 1),
        mimeType: file.type,
        previewUrl: dataUrl,
        name: file.name,
      });
    };
    reader.onerror = () => resolve(`${file.name}: read failed`);
    reader.readAsDataURL(file);
  });
}

/**
 * Chat composer (issue #44): auto-growing textarea + Send button +
 * image attachments (button, paste, drag-drop; pi ImageContent path).
 * The `!server/tool` autocomplete (issue #113) was retired with the
 * user-initiated MCP call path (ADR 0004) — pi invokes fleet tools itself.
 */
export function ChatInput({ onSend, disabled }: ChatInputProps) {
  const [text, setText] = useState('');
  const [images, setImages] = useState<ImageAttachment[]>([]);
  const [docs, setDocs] = useState<DocAttachment[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Dictation: record → upload → text lands in the textarea, editable.
  // Never auto-sent; the user always reads it first.
  const [micState, setMicState] = useState<'idle' | 'recording' | 'uploading'>('idle');
  const mediaRef = useRef<MicRecorder | null>(null);

  useEffect(
    () => () => {
      // unmount mid-recording: drop the mic, quietly
      mediaRef.current?.stop();
      mediaRef.current = null;
    },
    []
  );

  const startRecording = useCallback(async () => {
    try {
      mediaRef.current = await MicRecorder.open();
      setMicState('recording');
      setNotice(null);
    } catch {
      setNotice('Microphone blocked — allow mic access in the browser, then try again.');
      setMicState('idle');
    }
  }, []);

  const stopRecording = useCallback(() => {
    const rec = mediaRef.current;
    mediaRef.current = null;
    if (!rec) return;
    if (rec.seconds < 0.2) {
      // No samples ever arrived (suspended context, silent input, or a
      // tap shorter than one buffer). Uploading the header would just
      // get "[BLANK_AUDIO" back — tell the user instead.
      rec.stop();
      setMicState('idle');
      setNotice('No microphone signal captured — check the input device and try again.');
      return;
    }
    const blob = rec.stop();
    setMicState('uploading');
    void (async () => {
      try {
        const heard = await transcribeClip(blob);
        if (heard.trim()) {
          setText((prev) => (prev.trim() ? `${prev.trim()} ${heard.trim()}` : heard.trim()));
          const el = textareaRef.current;
          if (el) {
            el.focus();
            el.style.height = 'auto';
            el.style.height = `${Math.min(el.scrollHeight, MAX_GROW_PX)}px`;
          }
        } else {
          setNotice('No speech heard — try again closer to the mic.');
        }
      } catch (err) {
        setNotice(
          `Transcription failed: ${err instanceof Error ? err.message : 'engine error'}`
        );
      } finally {
        setMicState('idle');
      }
    })();
  }, []);

  const clearText = useCallback(() => {
    setText('');
    const el = textareaRef.current;
    if (el) el.style.height = 'auto';
  }, []);

  const addFiles = useCallback(async (files: FileList | File[]) => {
    const list = Array.from(files);
    if (list.length === 0) return;
    const results = await Promise.all(list.map(fileToAttachment));
    const rejected = results.filter((r): r is string => typeof r === 'string');
    const acceptedImages = results.filter(
      (r): r is ImageAttachment & { kind: 'image' } =>
        typeof r !== 'string' && r.kind === 'image'
    );
    const acceptedDocs = results.filter(
      (r): r is DocAttachment & { kind: 'doc' } =>
        typeof r !== 'string' && r.kind === 'doc'
    );
    setImages((prev) => {
      const room = MAX_IMAGES - prev.length;
      if (acceptedImages.length > room) {
        setNotice(`At most ${MAX_IMAGES} images per message`);
      }
      return [...prev, ...acceptedImages.slice(0, Math.max(0, room))];
    });
    setDocs((prev) => {
      const room = MAX_DOCS - prev.length;
      if (acceptedDocs.length > room) {
        setNotice(`At most ${MAX_DOCS} PDFs per message`);
      }
      return [...prev, ...acceptedDocs.slice(0, Math.max(0, room))];
    });
    if (rejected.length > 0) setNotice(rejected.join(' · '));
    else if (acceptedImages.length + acceptedDocs.length > 0) setNotice(null);
  }, []);

  const send = useCallback(() => {
    const trimmed = text.trim();
    if ((!trimmed && images.length === 0 && docs.length === 0) || disabled) return;
    const out = images;
    const outDocs = docs;
    clearText();
    setImages([]);
    setDocs([]);
    setNotice(null);
    onSend(trimmed, out, outDocs);
    // The server mirrors chat images into the page ledger as it sends;
    // give open ledger strips a nudge to pick them up.
    if (out.length > 0 || outDocs.length > 0) notifyLedgerChanged();
  }, [text, images, disabled, onSend, clearText]);

  const handleChange = useCallback((event: ChangeEvent<HTMLTextAreaElement>) => {
    setText(event.target.value);
    // Auto-grow: reflow to content height, capped so the composer never
    // outgrows the transcript (scrolls beyond the cap).
    const el = event.currentTarget;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_GROW_PX)}px`;
  }, []);

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    },
    [send]
  );

  const handlePaste = useCallback(
    (event: ClipboardEvent<HTMLTextAreaElement>) => {
      const files = Array.from(event.clipboardData.files ?? []);
      if (files.length > 0) {
        event.preventDefault();
        void addFiles(files);
      }
    },
    [addFiles]
  );

  const handleDrop = useCallback(
    (event: DragEvent<HTMLDivElement>) => {
      event.preventDefault();
      setDragOver(false);
      const files = Array.from(event.dataTransfer.files ?? []);
      if (files.length > 0) void addFiles(files);
    },
    [addFiles]
  );

  const removeImage = useCallback((idx: number) => {
    setImages((prev) => prev.filter((_, i) => i !== idx));
  }, []);

  const canSend =
    !disabled && (text.trim().length > 0 || images.length > 0);

  return (
    <div
      className={styles.wrapper}
      onDragOver={(e) => {
        if (disabled) return;
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
      data-testid="chat-dropzone"
    >
      {dragOver && (
        <div className={styles.dropHint} aria-hidden="true">
          Drop images to attach
        </div>
      )}
      {(images.length > 0 || docs.length > 0) && (
        <div className={styles.tray}>
          {images.map((img, i) => (
            <span key={`${img.name}-${i}`} className={styles.thumbWrap}>
              <img
                src={img.previewUrl}
                alt={`Attachment: ${img.name}`}
                className={styles.thumb}
              />
              <button
                type="button"
                className={styles.thumbRemove}
                aria-label={`Remove ${img.name}`}
                onClick={() => removeImage(i)}
              >
                ×
              </button>
            </span>
          ))}
          {docs.map((d, i) => (
            <span key={`${d.name}-${i}`} className={styles.thumbWrap}>
              <span className={styles.docChip} title={d.name}>
                📄 {d.name.length > 24 ? `${d.name.slice(0, 22)}…` : d.name}
              </span>
              <button
                type="button"
                className={styles.thumbRemove}
                aria-label={`Remove ${d.name}`}
                onClick={() => setDocs((prev) => prev.filter((_, j) => j !== i))}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}
      {notice !== null && (
        <p className={styles.notice} role="status">
          {notice}
        </p>
      )}
      <form
        className={styles.composer}
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className={styles.attachBtn}
          aria-label="Attach images"
          title="Attach images (or paste / drop them here)"
          disabled={disabled || images.length >= MAX_IMAGES}
          onClick={() => fileInputRef.current?.click()}
        >
          <PaperclipIcon />
        </Button>
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPTED_MIMES.join(',')}
          multiple
          hidden
          onChange={(e: ChangeEvent<HTMLInputElement>) => {
            if (e.target.files) void addFiles(e.target.files);
            e.target.value = '';
          }}
        />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className={[styles.attachBtn, micState === 'recording' ? styles.micRec : '']
            .filter(Boolean)
            .join(' ')}
          aria-label={micState === 'recording' ? 'Stop dictation' : 'Dictate a message'}
          title={
            micState === 'recording'
              ? 'Stop dictation'
              : micState === 'uploading'
                ? 'Transcribing…'
                : 'Dictate (speech to text)'
          }
          disabled={disabled || micState === 'uploading'}
          onClick={() => (micState === 'recording' ? stopRecording() : void startRecording())}
        >
          {micState === 'uploading' ? (
            <span aria-hidden>…</span>
          ) : (
            <MicIcon filled={micState === 'recording'} />
          )}
        </Button>
        <Textarea
          ref={textareaRef}
          className={styles.textarea}
          rows={1}
          value={text}
          aria-label="Message input"
          placeholder="Write a message…"
          disabled={disabled}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
        />
        <Button type="submit" className={styles.sendBtn} disabled={!canSend}>
          Send
        </Button>
      </form>
    </div>
  );
}
