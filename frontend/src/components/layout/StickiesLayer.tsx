// StickiesLayer — the Now pile (Notebook UI). Fixed overlay above every
import { PencilIcon, XIcon } from '../ui/icons';// view: draggable, dismissable notes. Positions persist (bottom-right origin
// px) so the pile stays as the user left it across devices and reloads.
// Un-positioned stickies stack with a small offset; dragging is pointer-based
// (touch-friendly: touch-action:none on the note).
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { useRouterState } from '@tanstack/react-router';
import {
  createSticky,
  dismissSticky,
  fetchStickies,
  moveSticky,
  type Sticky,
  announceStickiesChanged,
} from '../../lib/api/stickies';
import styles from './StickiesLayer.module.css';

interface PositionedSticky extends Sticky {
  x: number;
  y: number;
}

function stackDefaults(list: Sticky[]): PositionedSticky[] {
  return list.map((s, i) => ({
    ...s,
    x: s.pos_x ?? 14 + i * 10,
    y: s.pos_y ?? 112 - i * 18,
  }));
}

export default function StickiesLayer() {
  const [stickies, setStickies] = useState<PositionedSticky[]>([]);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState('');
  const stickiesRef = useRef<PositionedSticky[]>([]);
  // The chat composer owns the bottom-right corner (its send button lives
  // there) — the note button and its form must never overlay it. Notes
  // stay visible/draggable/dismissible in chat; they are added elsewhere.
  const onChat = useRouterState({
    select: (s) => s.location.pathname.startsWith('/sessions/'),
  });

  const apply = useCallback((next: PositionedSticky[]) => {
    stickiesRef.current = next;
    setStickies(next);
  }, []);

  useEffect(() => {
    fetchStickies()
      .then((list) => apply(stackDefaults(list)))
      .catch(() => undefined); // the pile is not load-bearing
  }, [apply]);

  const handleDismiss = useCallback((id: string) => {
    apply(stickiesRef.current.filter((s) => s.id !== id));
    void dismissSticky(id)
      .then(announceStickiesChanged)
      .catch(() => undefined);
  }, [apply]);

  const handleDragEnd = useCallback((id: string, x: number, y: number) => {
    apply(
      stickiesRef.current.map((s) =>
        s.id === id ? { ...s, x, y } : s,
      ),
    );
    void moveSticky(id, Math.round(x), Math.round(y)).catch(() => undefined);
  }, [apply]);

  const handleAdd = useCallback(async () => {
    const text = draft.trim();
    if (!text) return;
    setDraft('');
    try {
      const created = await createSticky(text, 'You');
      announceStickiesChanged();
      apply([...stickiesRef.current, { ...created, x: 14, y: 112 }]);
    } catch {
      /* keep the draft so the note isn't lost */
      setDraft(text);
    }
  }, [draft, apply]);

  return (
    <>
      <div className={styles.layer} data-testid="stickies-layer">
        {stickies.map((s) => (
          <StickyNote
            key={s.id}
            sticky={s}
            onDismiss={handleDismiss}
            onDragEnd={handleDragEnd}
          />
        ))}
      </div>
      {onChat ? null : (
        <>
          {adding && (
            <button
              type="button"
              className={styles.addBackdrop}
              aria-label="Cancel note"
              onClick={() => {
                setAdding(false);
                setDraft('');
              }}
            />
          )}
          <div className={styles.addBox}>
            {adding ? (
              <div className={styles.addForm}>
                <input
                  autoFocus
                  className={styles.addInput}
                  placeholder="Pin a note to the pile…"
                  value={draft}
                  maxLength={500}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleAdd();
                    if (e.key === 'Escape') {
                      setAdding(false);
                      setDraft('');
                    }
                  }}
                />
                <button
                  type="button"
                  className={styles.addInk}
                  onClick={() => void handleAdd()}
                >
                  Pin it
                </button>
                <button
                  type="button"
                  className={styles.addCancel}
                  aria-label="Cancel note"
                  onClick={() => {
                    setAdding(false);
                    setDraft('');
                  }}
                >
                  <XIcon />
                </button>
              </div>
            ) : (
              <button
                type="button"
                className={styles.addBtn}
                aria-label="New sticky note"
                onClick={() => setAdding(true)}
              >
                <PencilIcon /> note
              </button>
            )}
          </div>
        </>
      )}
    </>
  );
}

interface StickyNoteProps {
  sticky: PositionedSticky;
  onDismiss: (id: string) => void;
  onDragEnd: (id: string, x: number, y: number) => void;
}

function StickyNote({ sticky, onDismiss, onDragEnd }: StickyNoteProps) {
  const [pos, setPos] = useState({ x: sticky.x, y: sticky.y });
  const onChat = useRouterState({
    select: (s) => s.location.pathname.startsWith('/sessions/'),
  });
  const drag = useRef<{
    startX: number;
    startY: number;
    originX: number;
    originY: number;
    active: boolean;
  } | null>(null);

  const style: CSSProperties = {
    right: pos.x,
    // On chat pages the composer owns the bottom of the column — keep the
    // pile above the send row, dragged positions included.
    bottom: onChat ? Math.max(pos.y, 230) : pos.y,
  };

  return (
    <div
      className={styles.sticky}
      style={style}
      onPointerDown={(e) => {
        if ((e.target as HTMLElement).tagName === 'BUTTON') return;
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
        drag.current = {
          startX: e.clientX,
          startY: e.clientY,
          originX: pos.x,
          originY: pos.y,
          active: true,
        };
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d?.active) return;
        setPos({
          x: Math.max(0, d.originX - (e.clientX - d.startX)),
          y: Math.max(0, d.originY - (e.clientY - d.startY)),
        });
      }}
      onPointerUp={() => {
        const d = drag.current;
        if (!d?.active) return;
        d.active = false;
        onDragEnd(sticky.id, pos.x, pos.y);
      }}
    >
      <div className={styles.source}>{sticky.source ?? 'note'}</div>
      <div className={styles.text}>{sticky.body}</div>
      <button
        type="button"
        className={styles.dismiss}
        aria-label={`Dismiss note: ${sticky.body.slice(0, 40)}`}
        onClick={() => onDismiss(sticky.id)}
      >
        <XIcon />
      </button>
    </div>
  );
}
