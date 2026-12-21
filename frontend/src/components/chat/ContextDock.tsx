import { useConversations } from '../../lib/api/useConversations';
import { useShellChrome } from '../layout/ShellChrome';
import LedgerStrip from './LedgerStrip';
import styles from './ContextDock.module.css';

/**
 * Context dock for one page (D5): live status of this run, where it runs,
 * and what it touches. Mounted by the AppShell for chat routes only; the
 * running/connected state is published by SessionChatView through the
 * shell context (the dock outlives nothing it can see on its own).
 * Related-pages will land here when recall is real — honest empty state.
 */
export default function ContextDock({
  sessionId,
  open,
  onClose,
}: {
  sessionId: string;
  /** Drawer state below the dock breakpoint (ignored when docked). */
  open: boolean;
  onClose: () => void;
}) {
  const { pageRun } = useShellChrome();
  const conversations = useConversations();
  const session = conversations.sessions.find((c) => c.id === sessionId);
  const [running, connected] = pageRun;

  return (
    <aside
      className={`${styles.panel} ${open ? styles.panelOpen : ''}`}
      aria-label="Page context"
    >
      <div className={styles.sect}>
        This page{' '}
        <button
          type="button"
          className={`${styles.closeBtn} ${styles.drawerClose}`}
          onClick={onClose}
          aria-label="Close context"
        >
          ✕
        </button>
      </div>

      <div className={styles.runRow}>
        <span
          className={`${styles.pulse} ${running ? '' : styles.pulseIdle}`}
          aria-hidden="true"
        />
        {!connected ? 'reconnecting…' : running ? 'working' : 'idle'}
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

      <LedgerStrip sessionId={sessionId} />

      <div>
        <div className={styles.sect}>Related</div>
        <p className={styles.empty}>
          Nothing linked yet — when recall is real, related pages surface here.
        </p>
      </div>
    </aside>
  );
}
