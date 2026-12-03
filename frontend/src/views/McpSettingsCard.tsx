// MCP global settings card (issue #58): default transport, timeouts, retry
// backoff trio. Owner-only writes; lazy apply — saved values reach new servers
// and future reconnects, not live connections.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Card, Field, Input, Select } from '../components/ui';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchMcpSettings,
  updateMcpSettings,
  type McpTransport,
  type UpdateMcpGlobalConfigInput,
} from '../lib/api/mcpSettings';
import styles from './McpSettingsCard.module.css';

interface FormState {
  defaultTransport: McpTransport;
  requestTimeout: string;
  initializeTimeout: string;
  restartBaseDelay: string;
  restartMaxDelay: string;
  restartMaxAttempts: string;
}

const TRANSPORT_OPTIONS = [
  { value: 'stdio', label: 'stdio (spawn a subprocess)' },
  { value: 'http', label: 'http (remote URL)' },
];

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return 'Owner privileges required.';
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

function toNumber(s: string): number {
  return Number(s);
}

export default function McpSettingsCard() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';

  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [baseline, setBaseline] = useState<FormState | null>(null);
  const [form, setForm] = useState<FormState>({
    defaultTransport: 'stdio',
    requestTimeout: '',
    initializeTimeout: '',
    restartBaseDelay: '',
    restartMaxDelay: '',
    restartMaxAttempts: '',
  });
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const c = await fetchMcpSettings();
        if (cancelled) return;
        const next: FormState = {
          defaultTransport: c.default_transport,
          requestTimeout: String(c.request_timeout_seconds),
          initializeTimeout: String(c.initialize_timeout_seconds),
          restartBaseDelay: String(c.restart_base_delay_seconds),
          restartMaxDelay: String(c.restart_max_delay_seconds),
          restartMaxAttempts: String(c.restart_max_attempts),
        };
        setForm(next);
        setBaseline(next);
        setLoadState('ready');
      } catch {
        if (!cancelled) setLoadState('error');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const numericFieldsValid = useMemo(
    () =>
      [
        form.requestTimeout,
        form.initializeTimeout,
        form.restartBaseDelay,
        form.restartMaxDelay,
        form.restartMaxAttempts,
      ].every((v) => v.trim() !== '' && Number.isFinite(Number(v)) && Number(v) > 0) &&
      Number(form.restartMaxDelay) >= Number(form.restartBaseDelay),
    [form],
  );

  const dirty = useMemo(() => {
    if (baseline === null) return false;
    return (
      form.defaultTransport !== baseline.defaultTransport ||
      form.requestTimeout !== baseline.requestTimeout ||
      form.initializeTimeout !== baseline.initializeTimeout ||
      form.restartBaseDelay !== baseline.restartBaseDelay ||
      form.restartMaxDelay !== baseline.restartMaxDelay ||
      form.restartMaxAttempts !== baseline.restartMaxAttempts
    );
  }, [form, baseline]);

  const update = (patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch }));

  const onSave = useCallback(async () => {
    setSaveState('saving');
    setSaveMessage(null);
    const input: UpdateMcpGlobalConfigInput = {
      default_transport: form.defaultTransport,
      request_timeout_seconds: toNumber(form.requestTimeout),
      initialize_timeout_seconds: toNumber(form.initializeTimeout),
      restart_base_delay_seconds: toNumber(form.restartBaseDelay),
      restart_max_delay_seconds: toNumber(form.restartMaxDelay),
      restart_max_attempts: Math.trunc(toNumber(form.restartMaxAttempts)),
    };
    try {
      const res = await updateMcpSettings(input);
      const next: FormState = {
        defaultTransport: res.default_transport,
        requestTimeout: String(res.request_timeout_seconds),
        initializeTimeout: String(res.initialize_timeout_seconds),
        restartBaseDelay: String(res.restart_base_delay_seconds),
        restartMaxDelay: String(res.restart_max_delay_seconds),
        restartMaxAttempts: String(res.restart_max_attempts),
      };
      setForm(next);
      setBaseline(next);
      setSaveState('saved');
    } catch (err) {
      setSaveMessage(describeError(err, 'save MCP settings'));
      setSaveState('error');
    }
  }, [form]);

  return (
    <Card className={styles.card} header={<strong>MCP Global Settings</strong>}>
      {loadState === 'loading' && (
        <p className={styles.status} role="status">
          Loading MCP settings…
        </p>
      )}
      {loadState === 'error' && (
        <p role="alert" className={styles.errorText}>
          Couldn't load MCP settings.
        </p>
      )}
      {loadState === 'ready' && baseline !== null && (
        <div className={styles.form}>
          <Field htmlFor="mcp-default-transport" label="Default transport">
            <Select
              id="mcp-default-transport"
              options={TRANSPORT_OPTIONS}
              value={form.defaultTransport}
              onValueChange={(v) => update({ defaultTransport: v === 'http' ? 'http' : 'stdio' })}
            />
          </Field>
          <div className={styles.row}>
            <Field htmlFor="mcp-request-timeout" label="Request timeout (s)">
              <Input
                id="mcp-request-timeout"
                type="number"
                min={0.1}
                step="any"
                value={form.requestTimeout}
                onChange={(e) => update({ requestTimeout: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-init-timeout" label="Initialize timeout (s)">
              <Input
                id="mcp-init-timeout"
                type="number"
                min={0.1}
                step="any"
                value={form.initializeTimeout}
                onChange={(e) => update({ initializeTimeout: e.target.value })}
              />
            </Field>
          </div>
          <div className={styles.row}>
            <Field htmlFor="mcp-restart-base" label="Retry base delay (s)">
              <Input
                id="mcp-restart-base"
                type="number"
                min={0.1}
                step="any"
                value={form.restartBaseDelay}
                onChange={(e) => update({ restartBaseDelay: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-restart-max" label="Retry max delay (s)">
              <Input
                id="mcp-restart-max"
                type="number"
                min={0.1}
                step="any"
                value={form.restartMaxDelay}
                onChange={(e) => update({ restartMaxDelay: e.target.value })}
              />
            </Field>
            <Field htmlFor="mcp-restart-attempts" label="Max attempts">
              <Input
                id="mcp-restart-attempts"
                type="number"
                min={1}
                step="1"
                value={form.restartMaxAttempts}
                onChange={(e) => update({ restartMaxAttempts: e.target.value })}
              />
            </Field>
          </div>
          <p className={styles.status}>
            Exponential backoff: base × 2^attempt, capped at max delay; crashed after max
            attempts.
          </p>
          <div className={styles.actions}>
            <Button
              onClick={() => void onSave()}
              disabled={!dirty || !numericFieldsValid || !isOwner || saveState === 'saving'}
            >
              {saveState === 'saving' ? 'Saving…' : 'Save'}
            </Button>
            {!isOwner && <span className={styles.status}>Owner privileges required.</span>}
            {saveState === 'saved' && (
              <span className={styles.success} role="status">
                Saved — applies to new connections; restart a server to apply immediately.
              </span>
            )}
            {saveState === 'error' && (
              <span className={styles.errorText} role="alert">
                {saveMessage}
              </span>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
