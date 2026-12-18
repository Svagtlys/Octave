// Shared badge vocabulary for MCP server config states (ADR 0004). The
// live-connector states left with the in-house client: a row is either a
// saved, enabled config or a disabled one.
import type { BadgeTone } from '../components/ui';
import type { McpServerState } from './api/mcpServers';

export const MCP_STATUS_META: Record<McpServerState, { label: string; tone: BadgeTone }> = {
  configured: { label: 'Configured', tone: 'ok' },
  disabled: { label: 'Disabled', tone: 'neutral' },
};
