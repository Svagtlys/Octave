// Shared badge vocabulary for MCP connector states (issues #47/#49). Extracted
// from McpServersView so the list and the tool explorer render identical pills.
import type { BadgeTone } from '../components/ui';
import type { McpServerState } from './api/mcpServers';

export const MCP_STATUS_META: Record<
  McpServerState,
  { label: string; tone: BadgeTone }
> = {
  connected: { label: 'Connected', tone: 'ok' },
  starting: { label: 'Starting', tone: 'warn' },
  restarting: { label: 'Restarting', tone: 'warn' },
  crashed: { label: 'Crashed', tone: 'err' },
  stopped: { label: 'Stopped', tone: 'neutral' },
  disabled: { label: 'Disabled', tone: 'neutral' },
};
