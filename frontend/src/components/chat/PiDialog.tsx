import { useMemo, useState } from 'react';
import { Button } from '../ui';
import type { FormField, PendingDialog } from '../../lib/chat/piTranscript';
import styles from './PiDialog.module.css';

interface FormValues {
  [name: string]: string | boolean;
}

function fieldsComplete(fields: FormField[], values: FormValues): boolean {
  return fields.every((f) => {
    if (f.type === 'checkbox') return true;
    if (f.required === false) return true;
    const v = values[f.name];
    return typeof v === 'string' && v.trim().length > 0;
  });
}

function OctaveForm({
  dialog,
  onAnswer,
  onCancel,
}: {
  dialog: PendingDialog;
  onAnswer: (value: string) => void;
  onCancel: () => void;
}) {
  const spec = dialog.form!;
  const initial = useMemo<FormValues>(
    () => Object.fromEntries(spec.fields.map((f) => [f.name, f.type === 'checkbox' ? false : ''])),
    [spec],
  );
  const [values, setValues] = useState<FormValues>(initial);

  const set = (name: string, v: string | boolean) => setValues((prev) => ({ ...prev, [name]: v }));
  const ready = fieldsComplete(spec.fields, values);

  return (
    <div className={styles.form}>
      {spec.description && <p className={styles.message}>{spec.description}</p>}
      {spec.fields.map((f) => (
        <label key={f.name} className={styles.fieldRow}>
          <span className={styles.fieldLabel}>
            {f.label}
            {f.required !== false && f.type !== 'checkbox' ? ' *' : ''}
          </span>
          {f.type === 'textarea' ? (
            <textarea
              className={styles.textarea}
              rows={3}
              placeholder={f.placeholder ?? undefined}
              value={String(values[f.name] ?? '')}
              onChange={(e) => set(f.name, e.target.value)}
            />
          ) : f.type === 'select' ? (
            <select
              className={styles.input}
              value={String(values[f.name] ?? '')}
              onChange={(e) => set(f.name, e.target.value)}
            >
              <option value="">— choose —</option>
              {(f.options ?? []).map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          ) : f.type === 'checkbox' ? (
            <input
              type="checkbox"
              className={styles.checkbox}
              checked={Boolean(values[f.name])}
              onChange={(e) => set(f.name, e.target.checked)}
            />
          ) : (
            <input
              className={styles.input}
              autoFocus={f === spec.fields[0]}
              placeholder={f.placeholder ?? undefined}
              value={String(values[f.name] ?? '')}
              onChange={(e) => set(f.name, e.target.value)}
            />
          )}
        </label>
      ))}
      <div className={styles.actions}>
        <Button variant="secondary" size="sm" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" disabled={!ready} onClick={() => onAnswer(JSON.stringify(values))}>
          {spec.submit_label || 'Submit'}
        </Button>
      </div>
    </div>
  );
}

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

        {dialog.method === 'form' && dialog.form && (
          <OctaveForm dialog={dialog} onAnswer={(value) => onAnswer({ value })} onCancel={close} />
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
