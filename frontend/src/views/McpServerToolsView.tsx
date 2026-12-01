// MCP tool explorer (issue #49): one server's discovered tools + JSON Schema.
// GET serves the registry's cached inventory (auto-refetch when stale); the
// owner-only "Refresh now" forces re-discovery. Manual invocation (TODO #4)
// docks into the schema pane later. No h1 — the TopBar renders the route title.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from '@tanstack/react-router';
import { Badge, Button, Card } from '../components/ui';
import { useAuth } from '../lib/auth/useAuth';
import { MCP_STATUS_META } from '../lib/mcpStatus';
import {
  fetchServerTools,
  refreshServerTools,
  type McpServerTools,
} from '../lib/api/mcpTools';
import styles from './McpServerToolsView.module.css';

function describeError(error: unknown, action: string): string {
  if (error instanceof Error && 'status' in error) {
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

export default function McpServerToolsView({ serverId }: { serverId: string }) {
  const { user } = useAuth();
  const isOwner = user?.role === 'owner';
  const [data, setData] = useState<McpServerTools | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setError(null);
    fetchServerTools(serverId)
      .then((res) => {
        if (requestRef.current !== requestId) return;
        setData(res);
        const sorted = [...res.tools].sort((a, b) => a.name.localeCompare(b.name));
        setSelected(sorted.length > 0 ? sorted[0].name : null);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setError(describeError(err, 'load tools'));
        setState('error');
      });
  }, [serverId]);

  useEffect(() => {
    load();
  }, [load]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    setRefreshError(null);
    try {
      const res = await refreshServerTools(serverId);
      setData(res);
      setSelected((prev) =>
        prev && res.tools.some((t) => t.name === prev)
          ? prev
          : ([...res.tools].sort((a, b) => a.name.localeCompare(b.name))[0]?.name ?? null)
      );
    } catch {
      setRefreshError("Couldn't refresh tools — server unreachable.");
    } finally {
      setRefreshing(false);
    }
  }, [serverId]);

  const sortedTools = data ? [...data.tools].sort((a, b) => a.name.localeCompare(b.name)) : [];
  const selectedTool = sortedTools.find((t) => t.name === selected) ?? null;

  return (
    <Card>
      <div className={styles.header}>
        <div className={styles.titleBlock}>
          <Link to="/mcp" className={styles.backLink}>
            ← MCP Servers
          </Link>
          <div className={styles.titleRow}>
            <h2 className={styles.serverName}>{data?.server_name ?? ''}</h2>
            {data && (
              <span className={styles.badges}>
                <Badge tone="neutral">{data.transport}</Badge>
                <Badge tone={MCP_STATUS_META[data.state].tone}>
                  {MCP_STATUS_META[data.state].label}
                </Badge>
              </span>
            )}
          </div>
        </div>
        {isOwner && (
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void onRefresh()}
            disabled={refreshing || state === 'loading'}
          >
            {refreshing ? 'Refreshing…' : 'Refresh now'}
          </Button>
        )}
      </div>
      {refreshError !== null && <p className={styles.errorText}>{refreshError}</p>}

      {state === 'loading' && <p className={styles.status}>Loading tools…</p>}
      {state === 'error' && (
        <div>
          <p className={styles.errorText}>{error}</p>
          <Button variant="secondary" size="sm" onClick={load}>
            Retry
          </Button>
        </div>
      )}
      {state === 'ready' && data !== null && !data.registered && (
        <p className={styles.status}>Server is not running — tools appear once it's connected.</p>
      )}
      {state === 'ready' && data !== null && data.registered && data.tools.length === 0 && (
        <p className={styles.status}>Server exposes no tools.</p>
      )}
      {state === 'ready' && data !== null && sortedTools.length > 0 && (
        <div className={styles.panes}>
          <ul className={styles.toolList} aria-label="Tools">
            {sortedTools.map((tool) => (
              <li key={tool.name}>
                <button
                  type="button"
                  className={tool.name === selected ? styles.toolSelected : styles.toolItem}
                  aria-pressed={tool.name === selected}
                  onClick={() => setSelected(tool.name)}
                >
                  <span className={styles.toolName}>{tool.name}</span>
                  {tool.description && (
                    <span className={styles.toolDesc}>{tool.description}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
          <div className={styles.detail}>
            {selectedTool ? (
              <>
                <h3 className={styles.detailName}>{selectedTool.name}</h3>
                {selectedTool.description && (
                  <p className={styles.detailDesc}>{selectedTool.description}</p>
                )}
                <pre className={styles.schema}>
                  {JSON.stringify(selectedTool.input_schema, null, 2)}
                </pre>
              </>
            ) : (
              <p className={styles.status}>Select a tool to view its schema.</p>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
