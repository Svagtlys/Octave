import type { SessionSummary } from '../../lib/api/sessions';
import styles from './ContextDock.module.css';

/**
 * Context dock for one page (D5): live status of this run, where it
 * runs, and what it touches. Related-pages will land here when recall
 * is real — honest empty state until then.
 */
export default function ContextDock({
  session,
  running,
  connected,
  open,
  onClose,
}: {
  session: SessionSummary | undefined;
  running: boolean;
  connected: boolean;
  open: boolean;
  onClose: () => void;
}) {
  return (
    <aside className={`${styles.panel} ${open ? styles.panelOpen : ''}`} aria-label="Page context">
      <div className={styles.sect}>
        This page{' '}
        <button type="button" className={`${styles.empty} ${styles.drawerClose}`} onClick={onClose} aria-label="Close context">
          ✕
        </button>
      </div>

      <div className={styles.runRow}>
        <span className={`${styles.pulse} ${running ? '' : styles.pulseIdle}`} aria-hidden="true" />
        {!connected
          ? 'reconnecting…'
          : running
            ? 'working'
            : 'idle'}
      </div>

      <div className={styles.card}>
        <div className={styles.kv}>
          <span className={styles.kvK}>runs on</span>
          <span>{session?.runtime_host ?? 'this server'}</span>
        </div>
        <div className={styles.kv}>
          <span className={styles.kvK}>page</span>
          <span>{session?.title ?? 'Untitled'}</span>
        </div>
        <div className={styles.kv}>
          <span className={styles.kvK}>last activity</span>
          <span>{session ? new Date(session.last_activity).toLocaleString() : '—'}</span>
        </div>
      </div>

      <div>
        <div className={styles.sect}>Related</div>
        <p className={styles.empty}>
          Nothing linked yet — when recall is real, related pages surface here.
        </p>
      </div>
    </aside>
  );
}
