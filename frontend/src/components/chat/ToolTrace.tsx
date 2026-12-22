import type { ToolLedgerItem } from '../layout/ShellChrome';
import styles from './ToolTrace.module.css';

/**
 * Minimal tool activity line (user: "just a 'calling a tool' thing while
 * it's working, then a tiny 'tool(s) called' when done"). The full
 * arguments/output live in the context dock's ledger — this line is a
 * heartbeat, not a document. Click opens the dock.
 */
export function ToolTrace({
  items,
  onOpenLedger,
}: {
  items: ToolLedgerItem[];
  onOpenLedger: () => void;
}) {
  if (items.length === 0) return null;
  const active = items.filter((i) => i.status === 'calling');
  if (active.length > 0) {
    const who = active.length === 1 ? ` “${active[0].name}”` : `s (${active.length})`;
    return (
      <p className={`${styles.line} ${styles.busy}`} role="status">
        <span className={styles.spinner} aria-hidden="true" />
        calling tool{who}…
      </p>
    );
  }
  const failed = items.filter((i) => i.status === 'error').length;
  return (
    <button
      type="button"
      className={styles.line}
      onClick={onOpenLedger}
      title="Open the page context dock"
    >
      {failed > 0 ? <span className={styles.bad}>✕</span> : <span aria-hidden>✓</span>}{' '}
      {items.length === 1
        ? `tool “${items[0].name}” called`
        : `${items.length} tools called`}
      {failed > 0 ? ` · ${failed} failed` : ''}
    </button>
  );
}
