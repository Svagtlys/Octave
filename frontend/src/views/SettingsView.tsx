// Inference engine settings panel (issue #57): adapter, endpoint URL, API
// key, and model for the single configured engine. Owner-only writes; the
// key never crosses the wire (api_key_set only). Saving hot-swaps the
// backend adapter — "active immediately".
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button,
  Card,
  Combobox,
  Field,
  Input,
  Select,
  Tooltip,
  TooltipProvider,
} from '../components/ui';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchInferenceAdapters,
  fetchInferenceModels,
  fetchInferenceSettings,
  updateInferenceSettings,
  type ModelOption,
  type UpdateInferenceConfigInput,
} from '../lib/api/inferenceSettings';
import DevicesCard from './DevicesCard';
import McpSettingsCard from './McpSettingsCard';
import ModelTagsCard from './ModelTagsCard';
import ThemeCard from './ThemeCard';
import styles from './SettingsView.module.css';

interface FormState {
  adapter: string;
  baseUrl: string;
  apiKey: string;
  defaultModel: string;
  clearApiKey: boolean;
}

interface Baseline {
  adapter: string;
  baseUrl: string;
  model: string;
}

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

export default function SettingsView() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [baseline, setBaseline] = useState<Baseline | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [keySet, setKeySet] = useState(false);
  const [adapters, setAdapters] = useState<string[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [form, setForm] = useState<FormState>({
    adapter: '',
    baseUrl: '',
    apiKey: '',
    defaultModel: '',
    clearApiKey: false,
  });
  const [modelsState, setModelsState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [modelsMessage, setModelsMessage] = useState<string | null>(null);
  const selectedLabels =
    models.find((m) => m.id === form.defaultModel)?.labels ?? [];
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [probeNote, setProbeNote] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [config, adapterNames] = await Promise.all([
          fetchInferenceSettings(),
          fetchInferenceAdapters(),
        ]);
        if (cancelled) return;
        setForm({
          adapter: config.adapter,
          baseUrl: config.base_url,
          apiKey: '',
          defaultModel: config.default_model ?? '',
          clearApiKey: false,
        });
        setBaseline({
          adapter: config.adapter,
          baseUrl: config.base_url,
          model: config.default_model ?? '',
        });
        setKeySet(config.api_key_set);
        setAdapters(adapterNames);
        setLoadState('ready');
      } catch (err) {
        if (cancelled) return;
        setLoadError(describeError(err, 'load settings'));
        setLoadState('error');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const dirty = useMemo(() => {
    if (baseline === null) return false;
    return (
      form.adapter !== baseline.adapter ||
      form.baseUrl !== baseline.baseUrl ||
      form.defaultModel !== baseline.model ||
      form.apiKey !== '' ||
      form.clearApiKey
    );
  }, [form, baseline]);

  const onSave = useCallback(async () => {
    setSaveState('saving');
    setSaveMessage(null);
    const input: UpdateInferenceConfigInput = {
      adapter: form.adapter,
      base_url: form.baseUrl,
      default_model: form.defaultModel.trim() === '' ? null : form.defaultModel.trim(),
      clear_api_key: form.clearApiKey,
    };
    if (form.apiKey !== '') {
      input.api_key = form.apiKey;
    }
    try {
      const res = await updateInferenceSettings(input);
      setBaseline({
        adapter: res.adapter,
        baseUrl: res.base_url,
        model: res.default_model ?? '',
      });
      setForm((f) => ({ ...f, apiKey: '', clearApiKey: false }));
      setKeySet(res.api_key_set);
      setSaveState('saved');
      setProbeNote(
        res.default_model_known === false
          ? `Saved — but “${res.default_model ?? 'the default model'}” is not in the engine's catalog. Pick a model from Fetch models, or chats will use whatever the engine serves first.`
          : res.tags_probed
            ? res.tags_derived_for > 0
              ? `Derived tags for ${res.tags_derived_for} model${res.tags_derived_for === 1 ? '' : 's'}.`
              : null
            : "Couldn't derive tags from the engine."
      );
    } catch (err) {
      setSaveMessage(describeError(err, 'save settings'));
      setSaveState('error');
    }
  }, [form]);

  const onFetchModels = useCallback(async () => {
    setModelsState('loading');
    setModelsMessage(null);
    try {
      const res = await fetchInferenceModels();
      setModels(res.models);
      setModelsState('ready');
      const base = `Connected — ${res.models.length} model${res.models.length === 1 ? '' : 's'} found.`;
      const probe = res.tags_probed
        ? res.tags_derived_for > 0
          ? ` Derived tags for ${res.tags_derived_for} model${res.tags_derived_for === 1 ? '' : 's'}.`
          : ''
        : " Couldn't derive tags from the engine.";
      setModelsMessage(base + probe);
    } catch (err) {
      setModelsState('error');
      setModelsMessage(describeError(err, 'reach the engine'));
    }
  }, []);

  return (
    <TooltipProvider>
      <section>
        <ThemeCard />
        {loadState === 'loading' && (
          <p className={styles.status} role="status">
            Loading settings…
          </p>
        )}
        {loadState === 'error' && (
          <p role="alert">
            {loadError}{' '}
            <Button variant="secondary" onClick={() => window.location.reload()}>
              Retry
            </Button>
          </p>
        )}
        {loadState === 'ready' && baseline !== null && (
          <Card className={styles.card} header={<strong>Inference Engine</strong>}>
            <div className={styles.form}>
              <Field htmlFor="inference-adapter" label="Adapter">
                <Select
                  id="inference-adapter"
                  options={adapters.map((a) => ({ value: a, label: a }))}
                  value={form.adapter}
                  onValueChange={(adapter) => setForm((f) => ({ ...f, adapter }))}
                />
              </Field>
              <Field htmlFor="inference-url" label="Endpoint URL">
                <Input
                  id="inference-url"
                  type="url"
                  value={form.baseUrl}
                  onChange={(e) => setForm((f) => ({ ...f, baseUrl: e.target.value }))}
                />
              </Field>
              <Field
                htmlFor="inference-key"
                label="API Key"
                description={
                  keySet
                    ? 'Saved — leave blank to keep.'
                    : 'Stored server-side; never sent to the browser.'
                }
              >
                <div className={styles.keyRow}>
                  <Input
                    id="inference-key"
                    type={showKey ? 'text' : 'password'}
                    autoComplete="off"
                    value={form.apiKey}
                    placeholder={keySet ? '••••••••' : ''}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, apiKey: e.target.value, clearApiKey: false }))
                    }
                  />
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setShowKey((v) => !v)}
                    aria-pressed={showKey}
                  >
                    {showKey ? 'Hide' : 'Show'}
                  </Button>
                  {keySet && !form.clearApiKey && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setForm((f) => ({ ...f, clearApiKey: true }))}
                    >
                      Remove key
                    </Button>
                  )}
                  {form.clearApiKey && (
                    <span className={styles.status}>Will be removed on save.</span>
                  )}
                </div>
              </Field>
              <Field
                htmlFor="inference-model"
                label="Model"
                description="Type a model name, or pick one fetched from the endpoint."
              >
                <div className={styles.modelRow}>
                  <Combobox
                    id="inference-model"
                    options={models.map((m) => m.id)}
                    value={form.defaultModel}
                    onChange={(defaultModel) => setForm((f) => ({ ...f, defaultModel }))}
                  />
                  <Tooltip
                    content={
                      dirty
                        ? 'Save first — fetch uses the saved config.'
                        : 'Fetch models served by the saved endpoint.'
                    }
                  >
                    <span>
                      <Button
                        variant="secondary"
                        onClick={() => void onFetchModels()}
                        disabled={dirty || !isOwner || modelsState === 'loading'}
                      >
                        {modelsState === 'loading' ? 'Fetching…' : 'Fetch models'}
                      </Button>
                    </span>
                  </Tooltip>
                </div>
                {selectedLabels.length > 0 && (
                  <p className={styles.status}>
                    Engine labels:{' '}
                    <em style={{ color: 'var(--accent, #9a6b3f)' }}>
                      {selectedLabels.join(' · ')}
                    </em>
                  </p>
                )}
                {modelsMessage !== null && (
                  <p
                    role="status"
                    className={modelsState === 'error' ? styles.errorText : styles.success}
                  >
                    {modelsMessage}
                  </p>
                )}
              </Field>
              <div className={styles.actions}>
                <Button
                  onClick={() => void onSave()}
                  disabled={!dirty || !isOwner || saveState === 'saving'}
                >
                  {saveState === 'saving' ? 'Saving…' : 'Save'}
                </Button>
                {!isOwner && <span className={styles.status}>Owner privileges required.</span>}
                {saveState === 'saved' && (
                  <span className={styles.success} role="status">
                    Saved — active immediately.
                  </span>
                )}
                {saveState === 'saved' && probeNote !== null && (
                  <span className={styles.status} role="status">
                    {probeNote}
                  </span>
                )}
                {saveState === 'error' && (
                  <span className={styles.errorText} role="alert">
                    {saveMessage}
                  </span>
                )}
              </div>
            </div>
          </Card>
        )}
        <div className={styles.mcpCard}>
          <McpSettingsCard />
        </div>
        <div className={styles.mcpCard}>
          <ModelTagsCard />
        </div>
        <div className={styles.mcpCard}>
          <DevicesCard />
        </div>
      </section>
    </TooltipProvider>
  );
}
