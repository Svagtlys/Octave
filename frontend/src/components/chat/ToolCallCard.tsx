import { Badge } from '../ui';
import styles from './ToolCallCard.module.css';

export type ToolCallStatus = 'calling' | 'done' | 'error';

export interface ToolCallCardProps {
  name: string;
  /** Originating server name badge (issue #113, user-initiated calls). */
  server?: string;
  status: ToolCallStatus;
  /** Raw (possibly partial) JSON arguments string. */
  arguments: string;
  output?: string | null;
}

const STATUS_LABEL: Record<ToolCallStatus, string> = {
  calling: 'calling tool',
  done: 'done',
  error: 'error',
};

const STATUS_TONE = {
  calling: 'accent',
  done: 'ok',
  error: 'err',
} as const;

/**
 * Live tool-activity card (issue #45): name, status, streaming arguments,
 * and eventual output. Args/output are carried always but COLLAPSED by
 * default (swap P1-8 product decision) — expand is a local disclosure,
 * instant and offline. Provisional state — ephemeral by design (spec
 * Decision 4); committed tool events survive reload once the transcript
 * API exposes them (follow-up issue).
 */
export function ToolCallCard({ name, server, status, arguments: args, output }: ToolCallCardProps) {
  return (
    <div className={styles.card}>
      <div className={styles.header}>
        <span className={styles.name}>{name}</span>
        {server && <Badge tone="neutral">{server}</Badge>}
        <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>
      </div>
      {args && (
        <details className={styles.disclosure}>
          <summary>Arguments</summary>
          <pre className={styles.args}>{args}</pre>
        </details>
      )}
      {output != null && (
        <details className={styles.disclosure}>
          <summary>Output</summary>
          <pre className={styles.output}>{output}</pre>
        </details>
      )}
    </div>
  );
}
