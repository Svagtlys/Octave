// MCP server add/edit form (issue #48). One component for create and edit:
// create starts blank; edit hydrates from GET /mcp/servers/{id}. Secrets are
// never echoed — stored env/headers rows hydrate with value null ("kept").
// Serialization contract (spec §2): blank ('') -> null (keep); removed row
// -> key absent (delete); a NEW row with a blank value is a client error.
// Test probes the unsaved config; in edit mode it carries server_id so kept
// secrets merge server-side (spec §3).
import { useEffect, useState } from 'react';
import { Button, Checkbox, Field, Input, KeyValueList, Modal, Select } from '../components/ui';
import { ApiError } from '../lib/api/client';
import {
  createMcpServer,
  fetchMcpServerDetail,
  testMcpServer,
  updateMcpServer,
  type McpServerCreateInput,
  type McpTestInput,
  type McpTestResult,
} from '../lib/api/mcpServers';
import { fetchMcpSettings, type McpTransport } from '../lib/api/mcpSettings';
import styles from './McpServerForm.module.css';

export interface McpServerFormProps {
  open: boolean;
  /** null = create mode. */
  serverId: string | null;
  onOpenChange: (open: boolean) => void;
  /** Called after a successful save (the view refetches). */
  onSaved: () => void;
}

type EnvRow = { key: string; value: string | null; stored: boolean };

interface FormState {
  name: string;
  enabled: boolean;
  transport: 'stdio' | 'http';
  command: string;
  args: string[];
  env: EnvRow[];
  url: string;
  headers: EnvRow[];
}

const BLANK: FormState = {
  name: '',
  enabled: true,
  transport: 'stdio',
  command: '',
  args: [],
  env: [],
  url: '',
  headers: [],
};

const TRANSPORT_OPTIONS = [
  { value: 'stdio', label: 'stdio (spawn a subprocess)' },
  { value: 'http', label: 'http (remote URL)' },
];

function serializeRows(rows: EnvRow[]): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const row of rows) {
    if (row.key === '') continue;
    out[row.key] = row.value === '' ? null : row.value;
  }
  return out;
}

function hasBlankNewRows(rows: EnvRow[]): boolean {
  return rows.some((row) => row.key !== '' && row.value === '' && !row.stored);
}

function stripNulls(map: Record<string, string | null>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(map)) {
    if (value !== null) out[key] = value;
  }
  return out;
}

export default function McpServerForm({
  open,
  serverId,
  onOpenChange,
  onSaved,
}: McpServerFormProps) {
  const [form, setForm] = useState<FormState>(BLANK);
  const [baseline, setBaseline] = useState(JSON.stringify(BLANK));
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [nameError, setNameError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<McpTestResult | null>(null);

  useEffect(() => {
    if (!open) return;
    setNameError(null);
    setFormError(null);
    setTestResult(null);
    setLoadError(null);
    if (serverId === null) {
      // Seed transport from the saved global default (#58); fall back to stdio.
      let cancelledSeed = false;
      fetchMcpSettings()
        .then((s) => {
          if (cancelledSeed) return;
          const seeded: FormState = {
            ...BLANK,
            transport: s.default_transport as McpTransport,
          };
          setForm(seeded);
          setBaseline(JSON.stringify(seeded));
        })
        .catch(() => {
          if (cancelledSeed) return;
          setForm(BLANK);
          setBaseline(JSON.stringify(BLANK));
        });
      return () => {
        cancelledSeed = true;
      };
    }
    let cancelled = false;
    setLoading(true);
    fetchMcpServerDetail(serverId)
      .then((detail) => {
        if (cancelled) return;
        const next: FormState = {
          name: detail.name,
          enabled: detail.enabled,
          transport: detail.transport,
          command: detail.command ?? '',
          args: detail.args ?? [],
          env: Object.keys(detail.env_keys ?? {}).map((key) => ({
            key,
            value: null,
            stored: true,
          })),
          url: detail.url ?? '',
          headers: Object.keys(detail.headers_keys ?? {}).map((key) => ({
            key,
            value: null,
            stored: true,
          })),
        };
        setForm(next);
        setBaseline(JSON.stringify(next));
      })
      .catch(() => {
        if (!cancelled) setLoadError("Couldn't load the server.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, serverId]);

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setTestResult(null);
  };

  const dirty = JSON.stringify(form) !== baseline;

  const validate = (): string | null => {
    if (!form.name.trim()) return 'Name is required.';
    if (form.transport === 'stdio' && !form.command.trim()) return 'Command is required.';
    if (form.transport === 'http' && !form.url.trim()) return 'URL is required.';
    if (hasBlankNewRows(form.env)) return 'New env rows need a value (blank means keep).';
    if (hasBlankNewRows(form.headers)) return 'New header rows need a value (blank means keep).';
    return null;
  };

  const buildInput = (): McpTestInput => ({
    name: form.name,
    enabled: form.enabled,
    transport: form.transport,
    ...(form.transport === 'stdio'
      ? {
          command: form.command,
          args: form.args.filter((arg) => arg !== ''),
          env: serializeRows(form.env),
        }
      : { url: form.url, headers: serializeRows(form.headers) }),
  });

  const runTest = async () => {
    const problem = validate();
    if (problem) {
      setFormError(problem);
      return;
    }
    setTesting(true);
    setTestResult(null);
    setFormError(null);
    try {
      const input = buildInput();
      if (serverId !== null) input.server_id = serverId;
      setTestResult(await testMcpServer(input));
    } catch {
      setTestResult({
        ok: false,
        tool_count: null,
        error: 'Test request failed.',
      });
    } finally {
      setTesting(false);
    }
  };

  const save = async () => {
    const problem = validate();
    if (problem) {
      setFormError(problem);
      return;
    }
    setSaving(true);
    setFormError(null);
    setNameError(null);
    try {
      const input = buildInput();
      if (serverId === null) {
        const create: McpServerCreateInput = {
          name: form.name,
          enabled: form.enabled,
          transport: form.transport,
          command: input.command,
          args: input.args,
          env: input.env ? stripNulls(input.env) : undefined,
          url: input.url,
          headers: input.headers ? stripNulls(input.headers) : undefined,
        };
        await createMcpServer(create);
      } else {
        await updateMcpServer(serverId, input);
      }
      onSaved();
      onOpenChange(false);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        setNameError('That name is already in use.');
      } else if (err instanceof ApiError && err.status === 404) {
        setFormError('Server no longer exists.');
      } else if (err instanceof ApiError && err.status === 403) {
        setFormError('Owner privileges required.');
      } else {
        setFormError("Couldn't save — try again.");
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={serverId === null ? 'Add MCP server' : 'Edit MCP server'}
      description="The saved config is applied to the live fleet immediately."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            variant="secondary"
            onClick={() => void runTest()}
            disabled={testing || loading || Boolean(loadError)}
          >
            {testing ? 'Testing…' : 'Test connection'}
          </Button>
          <Button
            onClick={() => void save()}
            disabled={!dirty || saving || loading || Boolean(loadError)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      {loading && <p className={styles.status}>Loading…</p>}
      {loadError && <p className={styles.error}>{loadError}</p>}
      {!loading && !loadError && (
        <div className={styles.grid}>
          <Field htmlFor="mcp-form-name" label="Name" error={nameError ?? undefined}>
            <Input
              id="mcp-form-name"
              value={form.name}
              invalid={Boolean(nameError)}
              onChange={(event) => update('name', event.target.value)}
            />
          </Field>
          <Checkbox
            id="mcp-form-enabled"
            label="Enabled"
            checked={form.enabled}
            onCheckedChange={(checked) => update('enabled', checked === true)}
          />
          <Field htmlFor="mcp-form-transport" label="Transport">
            <Select
              id="mcp-form-transport"
              options={TRANSPORT_OPTIONS}
              value={form.transport}
              onValueChange={(value) => update('transport', value === 'http' ? 'http' : 'stdio')}
            />
          </Field>
          {form.transport === 'stdio' ? (
            <>
              <Field htmlFor="mcp-form-command" label="Command" description="Executable to spawn">
                <Input
                  id="mcp-form-command"
                  value={form.command}
                  onChange={(event) => update('command', event.target.value)}
                />
              </Field>
              <Field htmlFor="mcp-form-arg-0" label="Arguments">
                <ArgList args={form.args} onChange={(args) => update('args', args)} />
              </Field>
              <Field
                htmlFor="mcp-form-env-0"
                label="Environment"
                description="Blank values keep the stored secret; removing a row deletes the key."
              >
                <KeyValueList<EnvRow>
                  rows={form.env}
                  onChange={(env) => update('env', env)}
                  makeRow={() => ({ key: '', value: '', stored: false })}
                  labelFor={(index, part) =>
                    part === 'key'
                      ? `Environment variable ${index + 1} name`
                      : `Environment variable ${index + 1} value`
                  }
                />
              </Field>
            </>
          ) : (
            <Field htmlFor="mcp-form-url" label="URL" description="Streamable HTTP endpoint">
              <Input
                id="mcp-form-url"
                type="url"
                value={form.url}
                onChange={(event) => update('url', event.target.value)}
              />
            </Field>
          )}
          {form.transport === 'http' && (
            <Field
              htmlFor="mcp-form-header-0"
              label="Headers"
              description="Blank values keep the stored secret; removing a row deletes the key."
            >
              <KeyValueList<EnvRow>
                rows={form.headers}
                onChange={(headers) => update('headers', headers)}
                makeRow={() => ({ key: '', value: '', stored: false })}
                labelFor={(index, part) =>
                  part === 'key' ? `Header ${index + 1} name` : `Header ${index + 1} value`
                }
              />
            </Field>
          )}
          {testResult !== null && (
            <p role="status" className={testResult.ok ? styles.testOk : styles.testErr}>
              {testResult.ok
                ? `Connection OK — ${testResult.tool_count} tools discovered`
                : `Connection failed: ${testResult.error}`}
            </p>
          )}
          {formError && (
            <p role="alert" className={styles.error}>
              {formError}
            </p>
          )}
        </div>
      )}
    </Modal>
  );
}

function ArgList({ args, onChange }: { args: string[]; onChange: (args: string[]) => void }) {
  return (
    <div className={styles.list}>
      {args.map((arg, index) => (
        <div key={index} className={styles.listRow}>
          <Input
            aria-label={`Argument ${index + 1}`}
            value={arg}
            onChange={(event) =>
              onChange(args.map((a, i) => (i === index ? event.target.value : a)))
            }
          />
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Remove argument ${index + 1}`}
            onClick={() => onChange(args.filter((_, i) => i !== index))}
          >
            ×
          </Button>
        </div>
      ))}
      <Button variant="secondary" size="sm" onClick={() => onChange([...args, ''])}>
        Add argument
      </Button>
    </div>
  );
}
