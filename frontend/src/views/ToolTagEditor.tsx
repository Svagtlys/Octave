// Per-tool tag assignment for the explorer detail pane (PR #194). ModelRow
// pattern from ModelAssignmentEditor (#188): chips with × remove + "Add tag…"
// select over defined-but-unassigned tags. Every toggle sends a full
// replacement list. Owner-gated writes (server enforces; UI disables).
import { useState } from 'react';
import { Badge, Select } from '../components/ui';
import styles from './ToolTagSection.module.css';

interface Props {
  toolName: string;
  assigned: string[];
  allTagNames: string[];
  isOwner: boolean;
  /** Full replacement — empty array clears. */
  onAssign: (next: string[]) => void;
}

export default function ToolTagEditor({
  toolName,
  assigned,
  allTagNames,
  isOwner,
  onAssign,
}: Props) {
  const available = allTagNames.filter((t) => !assigned.includes(t));
  const [pick, setPick] = useState('');

  const onAdd = (tag: string) => {
    if (tag === '') return;
    onAssign([...assigned, tag].sort());
    setPick('');
  };

  return (
    <div className={styles.assignRow}>
      <span className={styles.chips}>
        {assigned.map((tag) => (
          <Badge key={tag} tone="accent">
            {tag}
            <button
              type="button"
              className={styles.chipRemove}
              aria-label={`remove ${tag} from ${toolName}`}
              disabled={!isOwner}
              onClick={() => onAssign(assigned.filter((t) => t !== tag))}
            >
              ×
            </button>
          </Badge>
        ))}
      </span>
      <label className={styles.srOnly} htmlFor={`tool-tag-assign-${toolName}`}>
        {`add tag to ${toolName}`}
      </label>
      <Select
        id={`tool-tag-assign-${toolName}`}
        value={pick}
        placeholder="Add tag…"
        disabled={!isOwner || available.length === 0}
        options={available.map((t) => ({ value: t, label: t }))}
        onValueChange={onAdd}
      />
    </div>
  );
}
