// "Working style" — per-session collaboration calibration (Gorim's
// "ask me like I'm…"). Levels per area ride into the system prompt at
// spawn (backend pi_bridge/collab.py); here it's just the editor.
import { type FormEvent, useCallback, useEffect, useState } from 'react';
import {
  COLLAB_AREAS,
  COLLAB_LEVELS,
  fetchCollabProfile,
  putCollabProfile,
  type CollabAreaId,
  type CollabLevelId,
  type CollabProfile,
} from '../../lib/api/profiles';
import { Button } from '../ui';
import { Modal } from '../ui/Modal';
import styles from './CollabStyleModal.module.css';

interface CollabStyleModalProps {
  sessionId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved?: (profile: CollabProfile) => void;
}

export function CollabStyleModal({
  sessionId,
  open,
  onOpenChange,
  onSaved,
}: CollabStyleModalProps) {
  const [areas, setAreas] = useState<Partial<Record<CollabAreaId, CollabLevelId>>>({});
  const [notes, setNotes] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // (Re)load on every open: the profile is tiny and edits can come from
  // another tab; last-writer-wins is fine for a household tool.
  useEffect(() => {
    if (!open) return;
    setLoaded(false);
    setError(null);
    fetchCollabProfile(sessionId)
      .then((p) => {
        setAreas(p?.areas ?? {});
        setNotes(p?.notes ?? '');
        setLoaded(true);
      })
      .catch(() => setError("Couldn't load the current profile."));
  }, [open, sessionId]);

  const save = useCallback(
    async (clear = false) => {
      setBusy(true);
      setError(null);
      try {
        const profile = await putCollabProfile(sessionId, {
          areas: clear ? {} : areas,
          notes: !clear && notes.trim() ? notes.trim() : null,
        });
        onSaved?.(profile);
        onOpenChange(false);
      } catch {
        setError('Saving failed — try again.');
      } finally {
        setBusy(false);
      }
    },
    [sessionId, areas, notes, onSaved, onOpenChange]
  );

  const onSubmit = useCallback(
    (e: FormEvent) => {
      e.preventDefault();
      void save();
    },
    [save]
  );

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="Working style"
      description="How should I ask — and how much should I explain? Per area, for this page. Takes effect on the next run here."
      footer={
        <>
          {loaded && Object.keys(areas).length > 0 && (
            <>
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => void save(true)}
              >
                Clear
              </Button>
              <span className={styles.spacer} />
            </>
          )}
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button size="sm" disabled={busy || !loaded} onClick={() => void save()}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <form className={styles.form} onSubmit={onSubmit}>
        {!loaded && <p role="status">Loading…</p>}
        {loaded && (
          <>
            {COLLAB_AREAS.map((area) => (
              <fieldset key={area.id} className={styles.row}>
                <legend className={styles.areaName}>{area.label}</legend>
                <div className={styles.levels} role="radiogroup" aria-label={area.label}>
                  {COLLAB_LEVELS.map((level) => {
                    const checked = areas[area.id] === level.id;
                    return (
                      <label
                        key={level.id}
                        className={`${styles.level} ${checked ? styles.levelOn : ''}`}
                        title={level.hint}
                      >
                        <input
                          type="radio"
                          name={`area-${area.id}`}
                          value={level.id}
                          checked={checked}
                          onChange={() =>
                            setAreas((prev) => ({ ...prev, [area.id]: level.id }))
                          }
                        />
                        {level.label}
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            ))}
            <label className={styles.notesLabel}>
              Anything else I should know?
              <textarea
                className={styles.notes}
                value={notes}
                maxLength={2000}
                rows={2}
                placeholder="e.g. commit everything to a branch; never email without asking"
                onChange={(e) => setNotes(e.target.value)}
              />
            </label>
          </>
        )}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}
