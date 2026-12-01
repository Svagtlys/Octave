// MCP server list view (issue #47): every persisted server with live fleet
// state. Fetch on mount + manual Refresh + owner-only "Apply changes"
// (POST /mcp/servers/sync per ADR 0002's explicit-reconciliation posture).
// No h1 here — the TopBar renders the route title (shell.spec.ts pins it).
import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Link } from '@tanstack/react-router';
import { Badge, Button, Card, Checkbox, Modal } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import { MCP_STATUS_META } from '../lib/mcpStatus';
import {
  deleteMcpServer,
  fetchMcpServers,
  setMcpServerEnabled,
  syncMcpServers,
  type McpServerView,
  type McpSyncReport,
} from '../lib/api/mcpServers';
import McpServerForm from './McpServerForm';
import styles from './McpServersView.module.css';

/** Wraps a row cell's content in the explorer navigation link (issue #49):
 * every non-action cell on a row directs to that server's tools page. */
function ExplorerLink({
  serverId,
  className,
  children,
}: {
  serverId: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Link
      to="/mcp/servers/$serverId"
      params={{ serverId }}
      className={className}
    >
      {children}
    </Link>
  );
}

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
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<McpServerView | null>(null);
  const [pendingToggle, setPendingToggle] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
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

  const openAdd = useCallback(() => {
    setEditingId(null);
    setFormOpen(true);
  }, []);

  const openEdit = useCallback((id: string) => {
    setEditingId(id);
    setFormOpen(true);
  }, []);

  const toggleEnabled = useCallback(
    async (server: McpServerView) => {
      setPendingToggle(server.id);
      setMutationError(null);
      try {
        await setMcpServerEnabled(server.id, !server.enabled);
        refresh();
      } catch {
        setMutationError(`Couldn't update ${server.name}.`);
      } finally {
        setPendingToggle(null);
      }
    },
    [refresh]
  );

  const confirmDelete = useCallback(async () => {
    if (deleting === null) return;
    setMutationError(null);
    const target = deleting;
    setDeleting(null);
    try {
      await deleteMcpServer(target.id);
      refresh();
    } catch {
      setMutationError(`Couldn't delete ${target.name}.`);
    }
  }, [deleting, refresh]);

  return (
    <Card>
      <div className={styles.actions}>
        {isOwner && (
          <Button variant="primary" size="sm" onClick={openAdd}>
            Add server
          </Button>
        )}
        <Button variant="secondary" size="sm" onClick={refresh} disabled={state === 'loading'}>
          Refresh
        </Button>
        {isOwner && (
          <Button
            variant="secondary"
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
      {mutationError !== null && <p className={styles.errorText}>{mutationError}</p>}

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
          No MCP servers configured. Add your first server to get started.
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
              {isOwner && <th className={styles.thActions}>Actions</th>}
            </tr>
          </thead>
          <tbody>
            {servers.map((server) => (
              <tr key={server.id} className={styles.row}>
                <td className={styles.cellServer}>
                  <div className={styles.serverCellInner}>
                    <Link
                      to="/mcp/servers/$serverId"
                      params={{ serverId: server.id }}
                      className={styles.name}
                    >
                      {server.name}
                    </Link>
                    {server.state === 'crashed' && server.last_error !== null && (
                      <span className={styles.errorText}>{server.last_error}</span>
                    )}
                  </div>
                </td>
                <td className={styles.cellTransport}>
                  <ExplorerLink serverId={server.id} className={styles.cellLink}>
                    <Badge tone="neutral">{server.transport}</Badge>
                  </ExplorerLink>
                </td>
                <td className={styles.cellStatus}>
                  <ExplorerLink serverId={server.id} className={styles.cellLink}>
                    <Badge tone={MCP_STATUS_META[server.state].tone}>
                      {MCP_STATUS_META[server.state].label}
                    </Badge>
                  </ExplorerLink>
                </td>
                {isOwner && (
                  <td className={styles.cellActions}>
                    <Checkbox
                      aria-label={`Enable ${server.name}`}
                      checked={server.enabled}
                      disabled={pendingToggle === server.id}
                      onCheckedChange={() => void toggleEnabled(server)}
                    />
                    <Link
                      to="/mcp/servers/$serverId"
                      params={{ serverId: server.id }}
                      className={styles.toolsLink}
                      aria-label={`View ${server.name} tools`}
                    >
                      Tools
                    </Link>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Edit ${server.name}`}
                      onClick={() => openEdit(server.id)}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Delete ${server.name}`}
                      onClick={() => setDeleting(server)}
                    >
                      Delete
                    </Button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {isOwner && (
        <Modal
          open={deleting !== null}
          onOpenChange={(next) => !next && setDeleting(null)}
          title="Remove server?"
          description={
            deleting ? `${deleting.name} will be removed from the fleet and the saved config.` : ''
          }
          footer={
            <>
              <Button variant="ghost" onClick={() => setDeleting(null)}>
                Cancel
              </Button>
              <Button variant="danger" onClick={() => void confirmDelete()}>
                Remove
              </Button>
            </>
          }
        />
      )}
      <McpServerForm
        open={formOpen}
        serverId={editingId}
        onOpenChange={setFormOpen}
        onSaved={refresh}
      />
    </Card>
  );
}
