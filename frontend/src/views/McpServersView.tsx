// MCP server list view (issue #47): every persisted server with live fleet
// state. Fetch on mount + manual Refresh + owner-only "Apply changes"
// (POST /mcp/servers/sync per ADR 0002's explicit-reconciliation posture).
// No h1 here — the TopBar renders the route title (shell.spec.ts pins it).
import { useCallback, useEffect, useRef, useState } from 'react';
import { Badge, Button, Card } from '../components/ui';
import type { BadgeTone } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import {
  fetchMcpServers,
  syncMcpServers,
  type McpServerState,
  type McpServerView,
  type McpSyncReport,
} from '../lib/api/mcpServers';
import styles from './McpServersView.module.css';

const STATUS_META: Record<McpServerState, { label: string; tone: BadgeTone }> = {
  connected: { label: 'Connected', tone: 'ok' },
  starting: { label: 'Starting', tone: 'warn' },
  restarting: { label: 'Restarting', tone: 'warn' },
  crashed: { label: 'Crashed', tone: 'err' },
  stopped: { label: 'Stopped', tone: 'neutral' },
  disabled: { label: 'Disabled', tone: 'neutral' },
};

function describeError(error: unknown, action: string): string {
  if (error instanceof Error && 'status' in error) {
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

function summarizeReport(report: McpSyncReport): string {
  const parts: string[] = [];
  const buckets: [string, string[]][] = [
    ['Started', report.started],
    ['Stopped', report.stopped],
    ['Replaced', report.replaced],
    ['Renamed', report.renamed],
    ['Skipped', report.skipped],
    ['Failed', report.failed],
  ];
  for (const [label, ids] of buckets) {
    if (ids.length > 0) parts.push(`${label} ${ids.length}`);
  }
  return parts.length > 0 ? `Fleet updated — ${parts.join(' · ')}` : 'Fleet already up to date.';
}

export default function McpServersView() {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';
  const [servers, setServers] = useState<McpServerView[]>([]);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [syncReport, setSyncReport] = useState<McpSyncReport | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const refresh = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setError(null);
    fetchMcpServers()
      .then((list) => {
        if (requestRef.current !== requestId) return;
        setServers(list);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setError(describeError(err, 'load servers'));
        setState('error');
      });
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const applyChanges = useCallback(async () => {
    setSyncing(true);
    setSyncError(null);
    try {
      setSyncReport(await syncMcpServers());
      refresh();
    } catch (err: unknown) {
      setSyncError(describeError(err, 'apply changes'));
    } finally {
      setSyncing(false);
    }
  }, [refresh]);

  return (
    <Card>
      <div className={styles.actions}>
        <Button
          variant="secondary"
          size="sm"
          onClick={refresh}
          disabled={state === 'loading'}
        >
          Refresh
        </Button>
        {isOwner && (
          <Button
            variant="primary"
            size="sm"
            onClick={() => void applyChanges()}
            disabled={syncing}
          >
            {syncing ? 'Applying…' : 'Apply changes'}
          </Button>
        )}
      </div>
      {syncReport !== null && (
        <div className={styles.syncStrip} role="status">
          <span>{summarizeReport(syncReport)}</span>
          <button
            type="button"
            className={styles.dismiss}
            aria-label="Dismiss"
            onClick={() => setSyncReport(null)}
          >
            ×
          </button>
        </div>
      )}
      {syncError !== null && <p className={styles.errorText}>{syncError}</p>}

      {state === 'loading' && <p className={styles.status}>Loading servers…</p>}
      {state === 'error' && (
        <div>
          <p className={styles.errorText}>{error}</p>
          <Button variant="secondary" size="sm" onClick={refresh}>
            Retry
          </Button>
        </div>
      )}
      {state === 'ready' && servers.length === 0 && (
        <p className={styles.status}>
          No MCP servers configured. Server management lands in a future update.
        </p>
      )}
      {state === 'ready' && servers.length > 0 && (
        // The status column describes Octave's connector to the server, not
        // the server's own health (spec §1): "Stopped" = Octave isn't
        // running it, not "the server is down" — hence the column header.
        <table className={styles.table}>
          <thead>
            <tr>
              <th className={styles.thServer}>Server</th>
              <th className={styles.thTransport}>Transport</th>
              <th className={styles.thStatus}>Octave connector status</th>
            </tr>
          </thead>
          <tbody>
            {servers.map((server) => (
              <tr key={server.id} className={styles.row}>
                <td className={styles.cellServer}>
                  <span className={styles.name}>{server.name}</span>
                  {server.state === 'crashed' && server.last_error !== null && (
                    <span className={styles.errorText}>{server.last_error}</span>
                  )}
                </td>
                <td className={styles.cellTransport}>
                  <Badge tone="neutral">{server.transport}</Badge>
                </td>
                <td className={styles.cellStatus}>
                  <Badge tone={STATUS_META[server.state].tone}>
                    {STATUS_META[server.state].label}
                  </Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
