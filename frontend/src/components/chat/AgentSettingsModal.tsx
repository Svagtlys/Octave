// Agent assignments editor (issue #184). Four fields per the issue scope;
// Save sends only keys changed vs. the prefilled baseline (true partial
// PATCH — explicit null clears prompt/budget, untouched keys stay out).
import { useState } from 'react';
import { Badge, Button, Checkbox, Field, Input, Modal, Textarea } from '../ui';
import type { AgentAssignments, SessionAgent } from '../../lib/api/agents';
import styles from './AgentSettingsModal.module.css';

const TAG_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

export interface AgentSettingsModalProps {
  agent: SessionAgent;
  onSave: (patch: Partial<AgentAssignments>) => Promise<void>;
  onClose: () => void;
}

export function AgentSettingsModal({ agent, onSave, onClose }: AgentSettingsModalProps) {
  const base = agent.assignments;
  const [tags, setTags] = useState<string[]>(base.tags);
  const [tagDraft, setTagDraft] = useState('');
  const [tagError, setTagError] = useState<string | null>(null);
  const [defaultSearchable, setDefaultSearchable] = useState(base.tools_default_searchable);
  const [budget, setBudget] = useState(base.token_budget?.toString() ?? '');
  const [prompt, setPrompt] = useState(base.prompt ?? '');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const addTag = () => {
    const value = tagDraft.trim();
    if (!value) return;
    if (!TAG_PATTERN.test(value)) {
      setTagError('Lowercase letters, digits and underscores; start with a letter.');
      return;
    }
    if (!tags.includes(value)) setTags((prev) => [...prev, value]);
    setTagDraft('');
    setTagError(null);
  };

  const dirty: Partial<AgentAssignments> = {};
  if (JSON.stringify(tags) !== JSON.stringify(base.tags)) dirty.tags = tags;
  if (defaultSearchable !== base.tools_default_searchable)
    dirty.tools_default_searchable = defaultSearchable;
  const budgetValue = budget.trim() === '' ? null : Number(budget);
  if (budgetValue !== base.token_budget) dirty.token_budget = budgetValue;
  if ((prompt === '' ? null : prompt) !== base.prompt) dirty.prompt = prompt || null;

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await onSave(dirty);
      onClose();
    } catch {
      setSaveError("Couldn't save agent settings. Try again.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onOpenChange={(open) => !open && onClose()}
      title={`Agent: ${agent.agent_name}`}
      description="Applies from the next message."
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={saving || Object.keys(dirty).length === 0}>
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <Field htmlFor="agent-tags" label="Capability tags" error={tagError ?? undefined}>
        <div className={styles.chips}>
          {tags.map((tag) => (
            <Badge key={tag} tone="accent">
              {tag}
              <button
                type="button"
                aria-label={`Remove ${tag}`}
                className={styles.chipRemove}
                onClick={() => setTags((prev) => prev.filter((t) => t !== tag))}
              >
                ×
              </button>
            </Badge>
          ))}
        </div>
        <Input
          id="agent-tags"
          aria-label="Capability tags"
          value={tagDraft}
          placeholder="Add a tag, press Enter"
          onChange={(e) => setTagDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ',') {
              e.preventDefault();
              addTag();
            }
          }}
        />
      </Field>

      <Checkbox
        id="agent-default-searchable"
        label="Hide untagged tools by default"
        checked={defaultSearchable}
        onCheckedChange={(checked) => setDefaultSearchable(checked === true)}
      />
      <p className={styles.helper}>
        Untagged MCP tools start hidden; the agent discovers them via search_tools.
      </p>

      <Field htmlFor="agent-budget" label="Token budget" description="Blank = model default.">
        <Input
          id="agent-budget"
          type="number"
          min={1}
          value={budget}
          onChange={(e) => setBudget(e.target.value)}
        />
      </Field>

      <Field htmlFor="agent-prompt" label="System prompt" description="Blank = none.">
        <Textarea
          id="agent-prompt"
          rows={4}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
      </Field>

      {saveError && (
        <p role="alert" className={styles.error}>
          {saveError}
        </p>
      )}
    </Modal>
  );
}
