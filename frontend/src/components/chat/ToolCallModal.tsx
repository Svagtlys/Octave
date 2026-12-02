import { useMemo, useState } from 'react';
import { Button, Checkbox, Field, Input, Modal, Select, Textarea } from '../ui';
import type { FleetTool } from '../../lib/api/mcpTools';
import { callSessionTool } from '../../lib/api/sessions';
import type { ToolCallResult } from '../../lib/api/sessions';
import { ApiError } from '../../lib/api/client';
import { buildArguments, fieldsFromSchema } from '../../lib/schemaForm';
import styles from './ToolCallModal.module.css';

export interface ToolCallModalProps {
  open: boolean;
  sessionId: string;
  tool: FleetTool | null;
  onClose: () => void;
  /** Called with the POST response; the transcript card arrives via echo. */
  onResult: (result: ToolCallResult) => void;
}

type FieldValues = Record<string, string | boolean>;

/**
 * Schema-generated tool invocation form (issue #113). One field per
 * top-level input_schema property; complex shapes get a raw-JSON textarea.
 * Submit runs the tool and reports the result; HTTP failures stay inline.
 */
export function ToolCallModal({ open, sessionId, tool, onClose, onResult }: ToolCallModalProps) {
  const fields = useMemo(() => (tool ? fieldsFromSchema(tool.input_schema) : []), [tool]);
  const [values, setValues] = useState<FieldValues>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  if (!tool) return null;

  const update = (name: string, value: string | boolean) =>
    setValues((prev) => ({ ...prev, [name]: value }));

  const run = async () => {
    const built = buildArguments(fields, values);
    setErrors(built.errors);
    if (Object.keys(built.errors).length > 0) return;
    setRunning(true);
    setRunError(null);
    try {
      const result = await callSessionTool(sessionId, {
        server_id: tool.server_id,
        tool_name: tool.name,
        arguments: built.arguments,
      });
      onResult(result);
      setValues({});
      onClose();
    } catch (error) {
      setRunError(
        error instanceof ApiError
          ? error.message || `Request failed (${error.status})`
          : 'Could not reach the server.'
      );
    } finally {
      setRunning(false);
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={(next) => (next ? undefined : onClose())}
      title={`${tool.server_name}/${tool.name}`}
      description={tool.description ?? 'Run this MCP tool in the current session.'}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => void run()} disabled={running}>
            {running ? 'Running…' : 'Run'}
          </Button>
        </>
      }
    >
      <div className={styles.form}>
        {fields.length === 0 && <p className={styles.hint}>This tool takes no arguments.</p>}
        {fields.map((field) => {
          const id = `tool-field-${field.name}`;
          const error = errors[field.name];
          return (
            <Field
              key={field.name}
              htmlFor={id}
              label={field.name}
              description={field.description}
              error={error}
            >
              {field.kind === 'boolean' ? (
                <Checkbox
                  id={id}
                  label={field.name}
                  checked={values[field.name] === true}
                  onCheckedChange={(checked) => update(field.name, checked === true)}
                />
              ) : field.kind === 'enum' ? (
                <Select
                  id={id}
                  value={String(values[field.name] ?? '')}
                  onValueChange={(value) => update(field.name, value)}
                  options={(field.enumValues ?? []).map((v) => ({ value: v, label: v }))}
                />
              ) : field.kind === 'json' ? (
                <Textarea
                  id={id}
                  rows={3}
                  placeholder="{ }"
                  value={String(values[field.name] ?? '')}
                  onChange={(event) => update(field.name, event.target.value)}
                />
              ) : (
                <Input
                  id={id}
                  type={field.kind === 'number' || field.kind === 'integer' ? 'number' : 'text'}
                  value={String(values[field.name] ?? '')}
                  onChange={(event) => update(field.name, event.target.value)}
                />
              )}
            </Field>
          );
        })}
        {runError && (
          <p role="alert" className={styles.runError}>
            {runError}
          </p>
        )}
      </div>
    </Modal>
  );
}
