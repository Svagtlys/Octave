import { useState } from 'react';
import { Button } from '../ui';
import type { PendingDialog } from '../../lib/chat/piTranscript';
import styles from './PiDialog.module.css';

export interface PiDialogProps {
  dialog: PendingDialog | null;
  onAnswer: (answer: { confirmed?: boolean; value?: string; cancelled?: true }) => void;
}

/**
 * Extension interaction dialog (swap P1-8): the pi-side extension asked
 * the user something mid-tool and is BLOCKED until answered. method comes
 * from the server-recorded request; this component only ever sends the
 * answer payload under the key the backend expects (it never names a
 * method itself). Dismissing == cancelling.
 */
export function PiDialog({ dialog, onAnswer }: PiDialogProps) {
  const [text, setText] = useState('');
  if (!dialog) return null;
  const title = dialog.title || 'The assistant is asking';

  const close = () => {
    setText('');
    onAnswer({ cancelled: true });
  };

  return (
    <div className={styles.overlay} role="dialog" aria-modal="true" aria-label={title}>
      <div className={styles.box}>
        <h3 className={styles.title}>{title}</h3>
        {dialog.message && <p className={styles.message}>{dialog.message}</p>}

        {dialog.method === 'confirm' && (
          <div className={styles.actions}>
            <Button variant="secondary" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => onAnswer({ confirmed: false })}>
              No
            </Button>
            <Button size="sm" onClick={() => onAnswer({ confirmed: true })}>
              Yes
            </Button>
          </div>
        )}

        {dialog.method === 'select' && (
          <div className={styles.actions}>
            <Button variant="secondary" size="sm" onClick={close}>
              Cancel
            </Button>
            {(dialog.options ?? []).map((opt) => (
              <Button key={opt} size="sm" onClick={() => onAnswer({ value: opt })}>
                {opt}
              </Button>
            ))}
          </div>
        )}

        {(dialog.method === 'input' || dialog.method === 'editor') && (
          <div className={styles.form}>
            {dialog.method === 'input' ? (
              <input
                className={styles.input}
                autoFocus
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && text && onAnswer({ value: text })}
              />
            ) : (
              <textarea
                className={styles.textarea}
                autoFocus
                rows={5}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            )}
            <div className={styles.actions}>
              <Button variant="secondary" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button size="sm" disabled={!text} onClick={() => onAnswer({ value: text })}>
                Send
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
