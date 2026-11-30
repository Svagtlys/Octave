import { Button } from './Button';
import { Input } from './Input';
import styles from './KeyValueList.module.css';

export interface KeyValueRow {
  key: string;
  /** null = stored secret kept as-is (masked placeholder); string = editable. */
  value: string | null;
}

export interface KeyValueListProps<T extends KeyValueRow> {
  rows: T[];
  onChange: (rows: T[]) => void;
  keyPlaceholder?: string;
  addLabel?: string;
  /** Accessible name for each input, e.g. (i, 'key') => 'Env var 1 name'. */
  labelFor: (index: number, part: 'key' | 'value') => string;
  /** Row factory so callers control extra fields (generic is preserved). */
  makeRow: () => T;
}

/**
 * Key/value row editor for env/headers maps (issue #48). Presentational:
 * blank-vs-null serialization is the caller's contract.
 */
export function KeyValueList<T extends KeyValueRow>({
  rows,
  onChange,
  keyPlaceholder = 'name',
  addLabel = 'Add row',
  labelFor,
  makeRow,
}: KeyValueListProps<T>) {
  return (
    <div className={styles.list}>
      {rows.map((row, index) => (
        <div key={index} className={styles.row}>
          <Input
            aria-label={labelFor(index, 'key')}
            className={styles.key}
            value={row.key}
            placeholder={keyPlaceholder}
            onChange={(event) =>
              onChange(
                rows.map((r, i) =>
                  i === index ? { ...r, key: event.target.value } : r
                )
              )
            }
          />
          <Input
            aria-label={labelFor(index, 'value')}
            className={styles.value}
            value={row.value ?? ''}
            placeholder={
              row.value === null ? 'Saved — leave blank to keep' : 'value'
            }
            onChange={(event) =>
              onChange(
                rows.map((r, i) =>
                  i === index ? { ...r, value: event.target.value } : r
                )
              )
            }
          />
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Remove ${row.key || 'row'}`}
            onClick={() => onChange(rows.filter((_, i) => i !== index))}
          >
            ×
          </Button>
        </div>
      ))}
      <Button variant="secondary" size="sm" onClick={() => onChange([...rows, makeRow()])}>
        {addLabel}
      </Button>
    </div>
  );
}
