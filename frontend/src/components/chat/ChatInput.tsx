import { useCallback, useRef, useState } from 'react';
import type { ChangeEvent, DragEvent, KeyboardEvent, ClipboardEvent } from 'react';
import { Button, Textarea } from '../ui';
import type { ImageAttachment } from '../../lib/api/useSessionSocket';
import styles from './ChatInput.module.css';

/** ~6 visible rows before the textarea stops growing and scrolls. */
const MAX_GROW_PX = 132;

const ACCEPTED_MIMES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
/** Binary size cap per image (backend allows ~6 MB; stay under). */
const MAX_IMAGE_BYTES = 6 * 1024 * 1024;
const MAX_IMAGES = 4;

export interface ChatInputProps {
  /** Called with trimmed text (+ any attachments); the input clears. */
  onSend: (text: string, images: ImageAttachment[]) => void;
  /** Disables the textarea and Send button (socket not open). */
  disabled: boolean;
}

function fileToAttachment(file: File): Promise<ImageAttachment | string> {
  // resolves with an attachment, or a human-readable rejection string
  if (!ACCEPTED_MIMES.includes(file.type)) {
    return Promise.resolve(`${file.name}: only PNG/JPEG/WebP/GIF images`);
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
  const [notice, setNotice] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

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
    const accepted = results.filter(
      (r): r is ImageAttachment => typeof r !== 'string'
    );
    setImages((prev) => {
      const room = MAX_IMAGES - prev.length;
      if (accepted.length > room) {
        setNotice(`At most ${MAX_IMAGES} images per message`);
      }
      return [...prev, ...accepted.slice(0, Math.max(0, room))];
    });
    if (rejected.length > 0) setNotice(rejected.join(' · '));
    else if (accepted.length > 0) setNotice(null);
  }, []);

  const send = useCallback(() => {
    const trimmed = text.trim();
    if ((!trimmed && images.length === 0) || disabled) return;
    const out = images;
    clearText();
    setImages([]);
    setNotice(null);
    onSend(trimmed, out);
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
      {images.length > 0 && (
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
          📎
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
        <Button type="submit" disabled={!canSend}>
          Send
        </Button>
      </form>
    </div>
  );
}
