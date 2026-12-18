import { describe, it, expect } from 'vitest';
import { parseTabular } from './toolOutput';

describe('parseTabular', () => {
  it('renders array-of-objects as a table', () => {
    const out = parseTabular(JSON.stringify([{ name: 'Latte', price: 4 }, { name: 'Drip', price: 3 }]));
    expect(out).not.toBeNull();
    expect(out!.headers).toEqual(['name', 'price']);
    expect(out!.rows).toEqual([['Latte', '4'], ['Drip', '3']]);
  });

  it('unions missing keys across rows', () => {
    const out = parseTabular('[{"a":1},{"b":2}]');
    expect(out!.headers).toEqual(['a', 'b']);
    expect(out!.rows).toEqual([['1', ''], ['', '2']]);
  });

  it('scalar arrays become one-column tables', () => {
    const out = parseTabular('["x","y"]');
    expect(out!.headers).toEqual(['value']);
    expect(out!.rows).toEqual([['x'], ['y']]);
  });

  it('caps rows and reports hidden', () => {
    const big = JSON.stringify(Array.from({ length: 30 }, (_, i) => ({ i })));
    const out = parseTabular(big);
    expect(out!.rows).toHaveLength(25);
    expect(out!.hiddenRows).toBe(5);
  });

  it('returns null for non-JSON, objects, empty, mixed nesting', () => {
    expect(parseTabular('plain text')).toBeNull();
    expect(parseTabular('{"items":[1]}')).toBeNull();
    expect(parseTabular('[]')).toBeNull();
    expect(parseTabular('')).toBeNull();
    expect(parseTabular(null)).toBeNull();
    expect(parseTabular('[1,"a",{"x":1},[2]]')).toBeNull();
  });
});
