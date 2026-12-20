// Per-model tag assignment (issue #188). Models come from the live engine
// (engine-only posture, spec D3). Each toggle sends a full replacement list
// (spec D8). config_saved=false hides the list (spec D6). Owner-gated writes.
import { useState } from 'react';
import { Badge, Button, Select } from '../components/ui';
import { fetchInferenceModels, type ModelOption } from '../lib/api/inferenceSettings';
import { assignModelTags, type ModelTagDef } from '../lib/api/modelTags';
import styles from './ModelTagsCard.module.css';

interface Props {
  tags: ModelTagDef[];
  assignments: Record<string, string[]>;
  configSaved: boolean;
  isOwner: boolean;
  onChanged: () => void;
}

export default function ModelAssignmentEditor({
  tags,
  assignments,
  configSaved,
  isOwner,
  onChanged,
}: Props) {
  const [models, setModels] = useState<ModelOption[] | null>(null);
  const [state, setState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [message, setMessage] = useState<string | null>(null);
  const [probeNote, setProbeNote] = useState<string | null>(null);

  const onFetch = async () => {
    setState('loading');
    setMessage(null);
    setProbeNote(null);
    try {
      const res = await fetchInferenceModels();
      setModels(res.models);
      setState('ready');
      if (!res.tags_probed) {
        setProbeNote("Couldn't derive tags from the engine.");
      } else if (res.tags_derived_for > 0) {
        setProbeNote(
          `Derived tags for ${res.tags_derived_for} model${res.tags_derived_for === 1 ? '' : 's'}.`
        );
        onChanged();
      }
    } catch {
      setState('error');
      setMessage("Couldn't reach the engine.");
    }
  };

  if (!configSaved) {
    return <p className={styles.status}>Save your inference engine config first to assign tags.</p>;
  }

  const tagNames = tags.map((t) => t.name);

  const toggle = async (modelId: string, next: string[]) => {
    await assignModelTags(modelId, next);
    onChanged();
  };

  return (
    <div className={styles.assign}>
      <Button
        variant="secondary"
        onClick={() => void onFetch()}
        disabled={!isOwner || state === 'loading'}
      >
        {state === 'loading' ? 'Fetching…' : 'Fetch models'}
      </Button>
      {message !== null && (
        <p className={styles.errorText} role="alert">
          {message}
        </p>
      )}
      {probeNote !== null && (
        <p className={styles.status} role="status">
          {probeNote}
        </p>
      )}
      {state === 'ready' && models !== null && models.length === 0 && (
        <p className={styles.status}>No models reported by the engine.</p>
      )}
      {state === 'ready' &&
        models !== null &&
        models.map((model) => (
          <ModelRow
            key={model.id}
            modelId={model.id}
            labels={model.labels ?? []}
            assigned={assignments[model.id] ?? []}
            allTagNames={tagNames}
            isOwner={isOwner}
            onToggle={(next) => void toggle(model.id, next)}
          />
        ))}
    </div>
  );
}

interface RowProps {
  modelId: string;
  labels: string[];
  assigned: string[];
  allTagNames: string[];
  isOwner: boolean;
  onToggle: (next: string[]) => void;
}

function ModelRow({ modelId, labels, assigned, allTagNames, isOwner, onToggle }: RowProps) {
  const available = allTagNames.filter((t) => !assigned.includes(t));
  const [pick, setPick] = useState('');

  const onAdd = (tag: string) => {
    if (tag === '') return;
    onToggle([...assigned, tag].sort());
    setPick('');
  };

  return (
    <div className={styles.modelRow}>
      <span className={styles.modelId}>{modelId}</span>
      {labels.length > 0 && (
        <span
          className={styles.engineLabels}
          title="Engine-reported labels (read-only)"
        >
          {labels.join(' · ')}
        </span>
      )}
      <span className={styles.chips}>
        {assigned.map((tag) => (
          <Badge key={tag} tone="accent">
            {tag}
            <button
              type="button"
              className={styles.chipRemove}
              aria-label={`remove ${tag} from ${modelId}`}
              disabled={!isOwner}
              onClick={() => onToggle(assigned.filter((t) => t !== tag))}
            >
              ×
            </button>
          </Badge>
        ))}
      </span>
      <label className={styles.srOnly} htmlFor={`assign-${modelId}`}>
        {`add tag to ${modelId}`}
      </label>
      <Select
        id={`assign-${modelId}`}
        value={pick}
        placeholder="Add tag…"
        disabled={!isOwner || available.length === 0}
        options={available.map((t) => ({ value: t, label: t }))}
        onValueChange={onAdd}
      />
    </div>
  );
}
