import { XIcon } from '../ui/icons';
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
  const { pageRun, toolLedger } = useShellChrome();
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
          <XIcon />
        </button>
      </div>

      <div className={styles.card}>
        <div className={styles.kv}>
          <span className={styles.kvK}>state</span>
          <span className={running ? styles.stateLive : undefined}>
            {!connected ? 'reconnecting…' : running ? 'running' : 'idle'}
          </span>
        </div>
        <div className={styles.kv}>
          <span className={styles.kvK}>runs on</span>
          <span>{session?.runtime_host ?? 'this server'}</span>
        </div>
        <div className={styles.kv}>
          <span className={styles.kvK}>last activity</span>
          <span>{session ? new Date(session.last_activity).toLocaleString() : '—'}</span>
        </div>
      </div>

      <div>
        <div className={styles.sect}>Tool calls</div>
        {toolLedger.length === 0 ? (
          <p className={styles.empty}>None this session.</p>
        ) : (
          <ul className={styles.toolList}>
            {toolLedger.map((t) => (
              <li key={t.id}>
                <span
                  className={
                    t.status === 'error'
                      ? styles.toolErr
                      : t.status === 'calling'
                        ? styles.toolBusy
                        : styles.toolOk
                  }
                  aria-hidden="true"
                >
                  {t.status === 'error' ? '✕' : t.status === 'calling' ? '⟳' : '✓'}
                </span>{' '}
                {t.name}
              </li>
            ))}
          </ul>
        )}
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
