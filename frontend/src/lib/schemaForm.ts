// JSON Schema -> form field descriptors for the user-initiated tool modal
// (issue #113). Pragmatic subset: top-level object properties get typed
// inputs; nested/complex shapes degrade to a raw-JSON textarea. Pure module
// — no React, no I/O, unit-tested.

export type FieldKind = 'string' | 'number' | 'integer' | 'boolean' | 'enum' | 'json';

export interface SchemaField {
  name: string;
  kind: FieldKind;
  required: boolean;
  description?: string;
  enumValues?: string[];
}

export interface BuildResult {
  arguments: Record<string, unknown>;
  errors: Record<string, string>;
}

/** Raw JSON placeholder shown in fallback textareas. */
export const JSON_PLACEHOLDER = '{ }';

function kindOf(prop: Record<string, unknown>): FieldKind {
  if (Array.isArray(prop.enum)) return 'enum';
  switch (prop.type) {
    case 'string':
      return 'string';
    case 'number':
      return 'number';
    case 'integer':
      return 'integer';
    case 'boolean':
      return 'boolean';
    default:
      return 'json'; // object / array / anyOf / oneOf / missing
  }
}

export function fieldsFromSchema(schema: Record<string, unknown>): SchemaField[] {
  const properties = schema?.properties;
  if (typeof properties !== 'object' || properties === null) return [];
  const required = Array.isArray(schema.required) ? (schema.required as unknown[]) : [];
  return Object.entries(properties as Record<string, unknown>).map(([name, raw]) => {
    const prop = typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {};
    const kind = kindOf(prop);
    return {
      name,
      kind,
      required: required.includes(name),
      description: typeof prop.description === 'string' ? prop.description : undefined,
      enumValues:
        kind === 'enum' ? (prop.enum as unknown[]).map(String) : undefined,
    };
  });
}

export function buildArguments(
  fields: SchemaField[],
  values: Record<string, string | boolean>
): BuildResult {
  const args: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const value = values[field.name];
    const isEmpty = value === undefined || value === '' || value === null;
    if (isEmpty) {
      if (field.required) errors[field.name] = `"${field.name}" is required`;
      continue; // omit empty optional fields
    }
    switch (field.kind) {
      case 'string':
      case 'enum':
        args[field.name] = String(value);
        break;
      case 'boolean':
        args[field.name] = Boolean(value);
        break;
      case 'number': {
        const n = Number(value);
        if (!Number.isFinite(n)) errors[field.name] = `Must be a number`;
        else args[field.name] = n;
        break;
      }
      case 'integer': {
        const n = Number(value);
        if (!Number.isInteger(n)) errors[field.name] = `Must be an integer`;
        else args[field.name] = n;
        break;
      }
      case 'json':
        try {
          args[field.name] = JSON.parse(String(value));
        } catch {
          errors[field.name] = `Invalid JSON`;
        }
        break;
    }
  }
  return { arguments: args, errors };
}
