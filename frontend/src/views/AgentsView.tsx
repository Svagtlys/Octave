// Agent management page (issue #187, spec D1): master–detail over agent
// definitions. The left list shows every definition (name, model-tag badge,
// status, built-in marker); the right panel edits the selected one — name,
// model tag (registry dropdown), capability tags (chips), hide-untagged
// toggle, token budget, system prompt. Owner-only: members get a read-only
// panel (spec D5). Edits apply from the next turn (D6). The #112 summaries
// viewer moved out of this file (its endpoints stay; revival is a future
// Sessions-tab ticket).
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Badge,
  Button,
  Checkbox,
  Field,
  Input,
  Select,
  Textarea,
  Tooltip,
  TooltipProvider,
} from '../components/ui';
import { ApiError } from '../lib/api/client';
import {
  createAgent,
  deleteAgent,
  listAgents,
  patchAgent,
  type AgentDefinition,
} from '../lib/api/agents';
import { fetchTagRegistry, type ModelTagDef } from '../lib/api/modelTags';
import { useAuth } from '../lib/auth/useAuth';
import styles from './AgentsView.module.css';

const DEFAULT_AGENT_ID = 'octave-default';
const TAG_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    if (error.status === 409 && action === 'delete') {
      return 'This agent is serving sessions — stop its chats first.';
    }
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

/** The tag set from a stored model_binding (accepts the legacy single-tag
 * shape; explicit bindings have none). */
function bindingTags(binding: AgentDefinition['model_binding']): string[] {
  if (binding?.kind !== 'tag') return [];
  if (Array.isArray(binding.tags)) return binding.tags;
  return typeof binding.tag === 'string' ? [binding.tag] : [];
}

/** Models carrying *every* selected tag (AND-match, mirrors the backend's
 * resolve_models). */
function modelsMatching(selected: string[], assignments: Record<string, string[]>): string[] {
  if (selected.length === 0) return [];
  return Object.entries(assignments)
    .filter(([, modelTags]) => selected.every((tag) => modelTags.includes(tag)))
    .map(([modelId]) => modelId)
    .sort();
}

interface EditorDraft {
  name: string;
  modelTags: string[];
  tags: string[];
  hideUntagged: boolean;
  injectDatetime: boolean;
  budget: string;
  prompt: string;
}

function draftFrom(agent: AgentDefinition): EditorDraft {
  return {
    name: agent.name,
    modelTags: bindingTags(agent.model_binding),
    tags: agent.assignments.tags,
    hideUntagged: agent.assignments.tools_default_searchable,
    injectDatetime: agent.assignments.inject_datetime,
    budget: agent.assignments.token_budget?.toString() ?? '',
    prompt: agent.assignments.prompt ?? '',
  };
}

export default function AgentsView() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [agents, setAgents] = useState<AgentDefinition[]>([]);
  const [tags, setTags] = useState<ModelTagDef[]>([]);
  const [assignments, setAssignments] = useState<Record<string, string[]>>({});
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [listError, setListError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const [tagDraft, setTagDraft] = useState('');
  const [tagError, setTagError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editorError, setEditorError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setListError(null);
    Promise.all([listAgents(), fetchTagRegistry()])
      .then(([defs, registry]) => {
        if (requestRef.current !== requestId) return;
        setAgents(defs);
        setTags(registry.tags);
        setAssignments(registry.assignments);
        setState('ready');
        setSelectedId((current) =>
          current !== null && defs.some((a) => a.id === current) ? current : (defs[0]?.id ?? null)
        );
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setListError(describeError(err, 'load agents'));
        setState('error');
      });
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const selected = agents.find((a) => a.id === selectedId) ?? null;

  // Prefill the editor whenever the selection changes.
  useEffect(() => {
    setDraft(selected ? draftFrom(selected) : null);
    setTagError(null);
    setEditorError(null);
    setTagDraft('');
  }, [selected]);

  const select = useCallback((id: string) => {
    setSelectedId(id);
  }, []);

  const addTag = () => {
    const value = tagDraft.trim();
    if (!value) return;
    if (!TAG_PATTERN.test(value)) {
      setTagError('Lowercase letters, digits and underscores; start with a letter.');
      return;
    }
    setDraft((d) => (d && !d.tags.includes(value) ? { ...d, tags: [...d.tags, value] } : d));
    setTagDraft('');
    setTagError(null);
  };

  const handleNew = useCallback(async () => {
    const firstTag = tags[0]?.name;
    if (!firstTag) {
      setEditorError('Create a model tag in Settings first.');
      return;
    }
    setBusy(true);
    setEditorError(null);
    try {
      const created = await createAgent({
        name: `Agent ${agents.length + 1}`,
        model_tags: [firstTag],
      });
      setAgents((prev) => [...prev, created].sort((a, b) => a.name.localeCompare(b.name)));
      setSelectedId(created.id);
    } catch (err) {
      setEditorError(describeError(err, 'create agent'));
    } finally {
      setBusy(false);
    }
  }, [agents.length, tags]);

  const handleSave = useCallback(async () => {
    if (!selected || !draft) return;
    setBusy(true);
    setEditorError(null);
    try {
      const base = draftFrom(selected);
      const body: Parameters<typeof patchAgent>[1] = {};
      if (draft.name !== base.name) body.name = draft.name;
      if (JSON.stringify(draft.modelTags) !== JSON.stringify(base.modelTags))
        body.model_tags = draft.modelTags;
      if (JSON.stringify(draft.tags) !== JSON.stringify(base.tags)) body.tags = draft.tags;
      if (draft.hideUntagged !== base.hideUntagged)
        body.tools_default_searchable = draft.hideUntagged;
      if (draft.injectDatetime !== base.injectDatetime)
        body.inject_datetime = draft.injectDatetime;
      const budgetValue = draft.budget.trim() === '' ? null : Number(draft.budget);
      if (String(budgetValue ?? '') !== base.budget) body.token_budget = budgetValue;
      const promptValue = draft.prompt === '' ? null : draft.prompt;
      if (promptValue !== base.prompt) body.prompt = promptValue;
      if (Object.keys(body).length === 0) return;
      const updated = await patchAgent(selected.id, body);
      setAgents((prev) =>
        prev
          .map((a) => (a.id === updated.id ? updated : a))
          .sort((a, b) => a.name.localeCompare(b.name))
      );
      setSelectedId(updated.id);
    } catch (err) {
      setEditorError(describeError(err, 'save agent'));
    } finally {
      setBusy(false);
    }
  }, [draft, selected]);

  const handleDelete = useCallback(async () => {
    if (!selected) return;
    setBusy(true);
    setEditorError(null);
    try {
      await deleteAgent(selected.id);
      setAgents((prev) => prev.filter((a) => a.id !== selected.id));
      setSelectedId(null);
    } catch (err) {
      setEditorError(describeError(err, 'delete'));
    } finally {
      setBusy(false);
    }
  }, [selected]);

  const isBuiltin = selected?.id === DEFAULT_AGENT_ID;
  const canSave =
    draft !== null &&
    !busy &&
    draft.name.trim().length > 0 &&
    draft.modelTags.length > 0 &&
    (() => {
      const base = selected ? draftFrom(selected) : null;
      if (!base) return false;
      const budgetValue = draft.budget.trim() === '' ? null : Number(draft.budget);
      return (
        draft.name !== base.name ||
        JSON.stringify(draft.modelTags) !== JSON.stringify(base.modelTags) ||
        JSON.stringify(draft.tags) !== JSON.stringify(base.tags) ||
        draft.hideUntagged !== base.hideUntagged ||
        draft.injectDatetime !== base.injectDatetime ||
        String(budgetValue ?? '') !== base.budget ||
        (draft.prompt === '' ? null : draft.prompt) !== base.prompt
      );
    })();

  return (
    <TooltipProvider>
      <section>
        <h2>Agents</h2>
        <div className={styles.page}>
          <div className={styles.listPane}>
            {state === 'loading' && (
              <p className={styles.status} role="status">
                Loading agents…
              </p>
            )}
            {state === 'error' && (
              <p role="alert">
                {listError} <Button onClick={load}>Retry</Button>
              </p>
            )}
            {state === 'ready' && agents.length === 0 && (
              <p className={styles.status}>No agents yet.</p>
            )}
            {agents.map((agent) => (
              <button
                key={agent.id}
                type="button"
                className={`${styles.row} ${selectedId === agent.id ? styles.rowSelected : ''}`}
                onClick={() => select(agent.id)}
              >
                <span className={styles.rowTitle}>
                  {agent.name}
                  {agent.id === DEFAULT_AGENT_ID && <Badge tone="neutral">built-in</Badge>}
                </span>
                <span className={styles.rowSnippet}>
                  {bindingTags(agent.model_binding).length > 0 ? (
                    bindingTags(agent.model_binding).map((tag) => (
                      <Badge key={tag} tone="accent">
                        {tag}
                      </Badge>
                    ))
                  ) : (
                    <Badge tone="neutral">unbound</Badge>
                  )}
                  {agent.status === 'paused' && <Badge tone="warn">paused</Badge>}
                </span>
              </button>
            ))}
            {isOwner && state === 'ready' && (
              <Button variant="secondary" size="sm" onClick={handleNew} disabled={busy}>
                New agent
              </Button>
            )}
          </div>

          <div className={styles.detailPane}>
            {selected === null && <p className={styles.status}>Select an agent to view it.</p>}
            {selected !== null && draft !== null && (
              <>
                <div className={styles.detailHeader}>
                  <h3>{selected.name}</h3>
                  {isBuiltin && <Badge tone="neutral">built-in</Badge>}
                  <Badge tone={selected.status === 'active' ? 'ok' : 'warn'}>
                    {selected.status}
                  </Badge>
                </div>
                {!isOwner && (
                  <p className={styles.status}>Agent definitions are editable by the owner only.</p>
                )}

                <Field htmlFor="agent-name" label="Name">
                  <Input
                    id="agent-name"
                    value={draft.name}
                    disabled={!isOwner}
                    maxLength={64}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  />
                </Field>

                <Field
                  htmlFor="agent-model-tag"
                  label="Model tags"
                  description="Capability tags resolved to a model at each turn — a model must carry every selected tag."
                >
                  <div className={styles.chips}>
                    {draft.modelTags.map((tag) => (
                      <Badge key={tag} tone="accent">
                        {tag}
                        {isOwner && (
                          <button
                            type="button"
                            aria-label={`Remove model tag ${tag}`}
                            className={styles.chipRemove}
                            onClick={() =>
                              setDraft({
                                ...draft,
                                modelTags: draft.modelTags.filter((t) => t !== tag),
                              })
                            }
                          >
                            ×
                          </button>
                        )}
                      </Badge>
                    ))}
                  </div>
                  {isOwner && (
                    <Select
                      id="agent-model-tag"
                      value=""
                      placeholder="Add tag…"
                      disabled={!isOwner || draft.modelTags.length === tags.length}
                      options={tags
                        .filter((t) => !draft.modelTags.includes(t.name))
                        .map((t) => ({ value: t.name, label: t.name }))}
                      onValueChange={(value) => {
                        if (!value) return;
                        setDraft({
                          ...draft,
                          modelTags: [...draft.modelTags, value].sort(),
                        });
                      }}
                    />
                  )}
                  <p className={styles.helper}>
                    {draft.modelTags.length === 0
                      ? 'No tags selected — the agent cannot resolve a model.'
                      : modelsMatching(draft.modelTags, assignments).length === 0
                        ? 'No model carries all these tags.'
                        : `Matches: ${modelsMatching(draft.modelTags, assignments).join(', ')}`}
                  </p>
                </Field>

                <Field htmlFor="agent-tags" label="Capability tags" error={tagError ?? undefined}>
                  <div className={styles.chips}>
                    {draft.tags.map((tag) => (
                      <Badge key={tag} tone="accent">
                        {tag}
                        {isOwner && (
                          <button
                            type="button"
                            aria-label={`Remove ${tag}`}
                            className={styles.chipRemove}
                            onClick={() =>
                              setDraft({ ...draft, tags: draft.tags.filter((t) => t !== tag) })
                            }
                          >
                            ×
                          </button>
                        )}
                      </Badge>
                    ))}
                  </div>
                  {isOwner && (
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
                  )}
                </Field>

                <Checkbox
                  id="agent-hide-untagged"
                  label="Hide untagged tools by default"
                  checked={draft.hideUntagged}
                  disabled={!isOwner}
                  onCheckedChange={(checked) =>
                    setDraft({ ...draft, hideUntagged: checked === true })
                  }
                />

                <Checkbox
                  id="agent-inject-datetime"
                  label="Give the agent date & time context"
                  checked={draft.injectDatetime}
                  disabled={!isOwner}
                  onCheckedChange={(checked) =>
                    setDraft({ ...draft, injectDatetime: checked === true })
                  }
                />
                <p className={styles.helper}>
                  Each message gets a [ctx: 2027-01-05 Tue 15:04 Europe/Berlin] line with your
                  profile time zone — no more guessing what day it is. Only the agent sees it.
                </p>
                <p className={styles.helper}>
                  Untagged MCP tools start hidden; the agent discovers them via search_tools.
                </p>

                <Field
                  htmlFor="agent-budget"
                  label="Token budget"
                  description="Blank = model default."
                >
                  <Input
                    id="agent-budget"
                    type="number"
                    min={1}
                    value={draft.budget}
                    disabled={!isOwner}
                    onChange={(e) => setDraft({ ...draft, budget: e.target.value })}
                  />
                </Field>

                <Field htmlFor="agent-prompt" label="System prompt"
                  description="Replaces the assistant's built-in prompt entirely. Blank = Octave's home-assistant default. Identity & preferences still apply on top.">
                  <Textarea
                    id="agent-prompt"
                    rows={4}
                    value={draft.prompt}
                    disabled={!isOwner}
                    onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
                  />
                </Field>

                {isOwner && (
                  <div className={styles.actions}>
                    <Button onClick={handleSave} disabled={!canSave}>
                      {busy ? 'Saving…' : 'Save'}
                    </Button>
                    {isBuiltin ? (
                      <Tooltip content="The built-in fallback agent cannot be deleted.">
                        <Button variant="danger" disabled>
                          Delete
                        </Button>
                      </Tooltip>
                    ) : (
                      <Button variant="danger" onClick={handleDelete} disabled={busy}>
                        Delete
                      </Button>
                    )}
                  </div>
                )}
                {editorError && (
                  <p role="alert" className={styles.error}>
                    {editorError}
                  </p>
                )}
              </>
            )}
          </div>
        </div>
      </section>
    </TooltipProvider>
  );
}
