import { describe, expect, it } from 'vitest';
import { buildArguments, fieldsFromSchema } from './schemaForm';

const schema = {
  type: 'object',
  properties: {
    query: { type: 'string', description: 'Search text' },
    limit: { type: 'integer' },
    ratio: { type: 'number' },
    verbose: { type: 'boolean' },
    mode: { type: 'string', enum: ['fast', 'deep'] },
    filter: { type: 'object', properties: { tag: { type: 'string' } } },
    tags: { type: 'array', items: { type: 'string' } },
    weird: { anyOf: [{ type: 'string' }, { type: 'null' }] },
    untyped: {},
  },
  required: ['query'],
};

describe('fieldsFromSchema', () => {
  it('maps primitive kinds and marks required', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    expect(fields.map((f) => f.name)).toEqual([
      'query',
      'limit',
      'ratio',
      'verbose',
      'mode',
      'filter',
      'tags',
      'weird',
      'untyped',
    ]);
    expect(fields.find((f) => f.name === 'query')).toMatchObject({
      kind: 'string',
      required: true,
      description: 'Search text',
    });
    expect(fields.find((f) => f.name === 'mode')?.kind).toBe('enum');
    expect(fields.find((f) => f.name === 'mode')?.enumValues).toEqual(['fast', 'deep']);
    for (const complex of ['filter', 'tags', 'weird', 'untyped']) {
      expect(fields.find((f) => f.name === complex)?.kind).toBe('json');
    }
  });

  it('degrades gracefully on junk schemas', () => {
    expect(fieldsFromSchema({})).toEqual([]);
    expect(fieldsFromSchema({ properties: 'nope' } as never)).toEqual([]);
  });
});

describe('buildArguments', () => {
  it('coerces primitives, parses json fields, omits empty optionals', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    const result = buildArguments(fields, {
      query: 'hello',
      limit: '5',
      ratio: '',
      verbose: true,
      mode: 'fast',
      filter: '{"tag":"x"}',
      tags: '',
      weird: '',
      untyped: '',
    });
    expect(result.errors).toEqual({});
    expect(result.arguments).toEqual({
      query: 'hello',
      limit: 5,
      verbose: true,
      mode: 'fast',
      filter: { tag: 'x' },
    });
  });

  it('reports required, numeric, integer, and JSON parse errors', () => {
    const fields = fieldsFromSchema(schema as Record<string, unknown>);
    const missing = buildArguments(fields, { query: '' });
    expect(missing.errors.query).toMatch(/required/i);
    const badNumber = buildArguments(fields, { query: 'q', limit: 'abc' });
    expect(badNumber.errors.limit).toBeDefined();
    const notInteger = buildArguments(fields, { query: 'q', limit: '1.5' });
    expect(notInteger.errors.limit).toMatch(/integer/i);
    const badJson = buildArguments(fields, { query: 'q', filter: '{' });
    expect(badJson.errors.filter).toMatch(/JSON/i);
  });
});
