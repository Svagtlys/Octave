/**
 * Tabular rendering for tool output (swap Phase 4): an array of
 * same-shaped objects (the overwhelmingly common MCP result shape)
 * renders as a compact table instead of a JSON wall. Everything else —
 * scalars, nested junk, malformed JSON — returns null and the caller
 * shows the raw text. Charts are deliberately NOT here: a table is the
 * honest floor; a chart needs a schema the tools do not have yet.
 */

export interface TabularOutput {
  headers: string[];
  rows: string[][];
  /** Count of rows past the render cap, if any. */
  hiddenRows: number;
}

const MAX_ROWS = 25;

function cell(value: unknown): string {
  if (value == null) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

export function parseTabular(text?: string | null): TabularOutput | null {
  if (!text) return null;
  const trimmed = text.trim();
  if (!trimmed.startsWith('[')) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (!Array.isArray(parsed) || parsed.length === 0) return null;

  const allObjects = parsed.every(
    (row) => row != null && typeof row === 'object' && !Array.isArray(row),
  );

  if (allObjects) {
    const headers: string[] = [];
    for (const row of parsed as Record<string, unknown>[]) {
      for (const key of Object.keys(row)) {
        if (!headers.includes(key)) headers.push(key);
      }
    }
    if (headers.length === 0) return null;
    const rows = parsed.map((row) =>
      headers.map((h) => cell((row as Record<string, unknown>)[h])),
    );
    return {
      headers,
      rows: rows.slice(0, MAX_ROWS),
      hiddenRows: Math.max(0, rows.length - MAX_ROWS),
    };
  }

  const allScalars = parsed.every(
    (row) => row == null || ['string', 'number', 'boolean'].includes(typeof row),
  );
  if (!allScalars) return null;
  return {
    headers: ['value'],
    rows: parsed.slice(0, MAX_ROWS).map((v) => [cell(v)]),
    hiddenRows: Math.max(0, parsed.length - MAX_ROWS),
  };
}
