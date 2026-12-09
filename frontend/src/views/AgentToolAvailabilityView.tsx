// Agent tool availability view (issue #185): per-agent tier grid over the MCP
// fleet. Read-only observability for ADR 0003 tiers — the agent's capability
// tags and the tools_default_searchable flag decide which fleet tools reach
// the model. Schema inspection stays in the per-server explorer (#49); rows
// link there. No h1 — the TopBar renders the route title.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from '@tanstack/react-router';
import { Badge, Button, Card } from '../components/ui';
import { ApiError } from '../lib/api/client';
import { MCP_STATUS_META } from '../lib/mcpStatus';
import { fetchAgentToolAvailability, type ToolAvailability } from '../lib/api/agents';
import styles from './AgentToolAvailabilityView.module.css';

function describeError(error: unknown, action: string): string {
  if (error instanceof ApiError) {
    if (error.status === 503) {
      return 'MCP fleet is not configured — add a server in Settings first.';
    }
    return `Couldn't ${action} (${error.status}).`;
  }
  return `Couldn't ${action} — server unreachable.`;
}

export default function AgentToolAvailabilityView({ agentId }: { agentId: string }) {
  const [data, setData] = useState<ToolAvailability | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const requestId = ++requestRef.current;
    setState('loading');
    setError(null);
    fetchAgentToolAvailability(agentId)
      .then((res) => {
        if (requestRef.current !== requestId) return;
        setData(res);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (requestRef.current !== requestId) return;
        setError(describeError(err, 'load agent tools'));
        setState('error');
      });
  }, [agentId]);

  useEffect(() => {
    load();
  }, [load]);

  const totalTools = data
    ? data.servers.reduce((sum, server) => sum + server.tools.length, 0)
    : 0;
  const disconnected = data?.disconnected_servers.length ?? 0;

  return (
    <Card>
      {state === 'loading' && (
        <p className={styles.status} role="status">
          Loading agent tools…
        </p>
      )}
      {state === 'error' && (
        <div>
          <p className={styles.errorText}>{error}</p>
          <Button variant="secondary" size="sm" onClick={load}>
            Retry
          </Button>
        </div>
      )}
      {state === 'ready' && data !== null && (
        <>
          <div className={styles.header}>
            <Link to="/agents" className={styles.backLink}>
              ← Agents
            </Link>
            <div className={styles.titleRow}>
              <h2 className={styles.agentName}>{data.agent_name}</h2>
              {data.agent_tags.map((tag) => (
                <Badge key={tag} tone="accent">
                  {tag}
                </Badge>
              ))}
              {data.tools_default_searchable && (
                <Badge tone="warn">untagged tools hidden by default</Badge>
              )}
            </div>
            <p className={styles.counts}>
              {data.counts.injected} injected · {data.counts.searchable} searchable
            </p>
          </div>

          {totalTools === 0 && <p className={styles.status}>No MCP tools discovered yet.</p>}

          {data.servers.map((server) => (
            <section key={server.server_id} className={styles.serverSection}>
              <div className={styles.serverHeader}>
                <span className={styles.serverName}>{server.server_name}</span>
                <Badge tone={MCP_STATUS_META[server.state].tone}>
                  {MCP_STATUS_META[server.state].label}
                </Badge>
              </div>
              {server.tools.map((tool) => (
                <Link
                  key={tool.name}
                  to="/mcp/servers/$serverId"
                  params={{ serverId: server.server_id }}
                  className={styles.toolRow}
                >
                  <span className={styles.toolName}>{tool.name}</span>
                  {tool.description && (
                    <span className={styles.toolDesc}>{tool.description}</span>
                  )}
                  <span className={styles.spacer} />
                  {tool.tags.map((tag) => (
                    <Badge key={tag} tone="neutral">
                      {tag}
                    </Badge>
                  ))}
                  <Badge tone={tool.tier === 'injected' ? 'ok' : 'neutral'}>
                    {tool.tier === 'injected' ? 'Injected' : 'Searchable'}
                  </Badge>
                </Link>
              ))}
            </section>
          ))}

          {disconnected > 0 && (
            <p className={styles.footnote}>
              {disconnected} server{disconnected === 1 ? '' : 's'} not connected — their
              tools appear once running.
            </p>
          )}
        </>
      )}
    </Card>
  );
}
