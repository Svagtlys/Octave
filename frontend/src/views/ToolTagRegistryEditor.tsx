// Tool-tag definition registry editor (PR #194). Port of TagRegistryEditor
// (#188) to the MCP fleet vocabulary: creates tags (client-side name gate),
// edits descriptions only (no rename — spec #22 D2), deletes with a
// confirm-and-force flow on 409. All writes owner-gated; onChanged refetches.
import { useState } from 'react';
import { Badge, Button, Field, Input } from '../components/ui';
import {
  createToolTagDef,
  deleteToolTagDef,
  serverIdsFromError,
  updateToolTagDescription,
  type ToolTagDef,
} from '../lib/api/mcpTags';
import styles from './ToolTagSection.module.css';

const NAME_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

interface Props {
  tags: ToolTagDef[];
  isOwner: boolean;
  onChanged: () => void;
}

export default function ToolTagRegistryEditor({ tags, isOwner, onChanged }: Props) {
  const [newName, setNewName] = useState('');
  const [newDescription, setNewDescription] = useState('');
  const [createError, setCreateError] = useState<string | null>(null);

  const [editingName, setEditingName] = useState<string | null>(null);
  const [editDescription, setEditDescription] = useState('');

  const [pendingDelete, setPendingDelete] = useState<{
    name: string;
    serverIds: string[];
  } | null>(null);

  const onCreate = async () => {
    const name = newName.trim();
    if (!NAME_PATTERN.test(name)) {
      setCreateError('Lowercase letters, digits and underscores; start with a letter.');
      return;
    }
    setCreateError(null);
    const description = newDescription.trim() === '' ? null : newDescription.trim();
    await createToolTagDef(name, description);
    setNewName('');
    setNewDescription('');
    onChanged();
  };

  const startEdit = (tag: ToolTagDef) => {
    setEditingName(tag.name);
    setEditDescription(tag.description ?? '');
  };

  const onSaveDescription = async (name: string) => {
    await updateToolTagDescription(
      name,
      editDescription.trim() === '' ? null : editDescription.trim()
    );
    setEditingName(null);
    onChanged();
  };

  const onDelete = async (name: string, force: boolean) => {
    try {
      await deleteToolTagDef(name, force);
      setPendingDelete(null);
      onChanged();
    } catch (err) {
      const ids = serverIdsFromError(err);
      if (ids.length > 0 || (err as { status?: number }).status === 409) {
        setPendingDelete({ name, serverIds: ids });
      }
    }
  };

  return (
    <div className={styles.registry}>
      <div className={styles.createRow}>
        <Field htmlFor="tool-tag-new-name" label="New tag name">
          <Input
            id="tool-tag-new-name"
            value={newName}
            disabled={!isOwner}
            invalid={createError !== null}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="e.g. file_ops"
          />
        </Field>
        <Field htmlFor="tool-tag-new-description" label="Description (optional)">
          <Input
            id="tool-tag-new-description"
            value={newDescription}
            disabled={!isOwner}
            onChange={(e) => setNewDescription(e.target.value)}
          />
        </Field>
        <Button onClick={() => void onCreate()} disabled={!isOwner}>
          Add
        </Button>
      </div>
      {createError !== null && (
        <p className={styles.errorText} role="alert">
          {createError}
        </p>
      )}

      {tags.length === 0 && <p className={styles.status}>No tags yet.</p>}

      <ul className={styles.tagList}>
        {tags.map((tag) => (
          <li key={tag.name} className={styles.tagRow}>
            <Badge tone="accent">{tag.name}</Badge>
            {editingName === tag.name ? (
              <span className={styles.editGroup}>
                <label className={styles.srOnly} htmlFor={`tool-tag-desc-${tag.name}`}>
                  Description
                </label>
                <Input
                  id={`tool-tag-desc-${tag.name}`}
                  value={editDescription}
                  disabled={!isOwner}
                  onChange={(e) => setEditDescription(e.target.value)}
                />
                <Button
                  size="sm"
                  onClick={() => void onSaveDescription(tag.name)}
                  disabled={!isOwner}
                >
                  Save
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setEditingName(null)}>
                  Cancel
                </Button>
              </span>
            ) : (
              <span className={styles.tagMeta}>
                <span className={styles.tagDescription}>{tag.description ?? '—'}</span>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => startEdit(tag)}
                  disabled={!isOwner}
                >
                  Edit
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void onDelete(tag.name, false)}
                  disabled={!isOwner}
                >
                  Delete
                </Button>
              </span>
            )}
          </li>
        ))}
      </ul>

      {pendingDelete !== null && (
        <div className={styles.confirm} role="alertdialog" aria-label="Confirm delete">
          <p>
            {`"${pendingDelete.name}" is assigned on ${
              pendingDelete.serverIds.length
            } server${pendingDelete.serverIds.length === 1 ? '' : 's'}. Delete anyway? Assignments will be removed.`}
          </p>
          <Button variant="ghost" size="sm" onClick={() => void onDelete(pendingDelete.name, true)}>
            Delete anyway
          </Button>
          <Button variant="secondary" size="sm" onClick={() => setPendingDelete(null)}>
            Cancel
          </Button>
        </div>
      )}
    </div>
  );
}
