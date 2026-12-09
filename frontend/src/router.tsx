import {
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  redirect,
  useParams,
  useRouterState,
} from '@tanstack/react-router';
import AppShell from './components/layout/AppShell';
import RequireAuth from './components/auth/RequireAuth';
import { AuthProvider } from './lib/auth/useAuth';
import PlaceholderView from './views/PlaceholderView';
import LoginView from './views/LoginView';
import SetupView from './views/SetupView';
import GalleryView from './views/GalleryView';
import SessionChatView from './views/SessionChatView';
import SessionsHubView from './views/SessionsHubView';
import AgentsView from './views/AgentsView';
import SettingsView from './views/SettingsView';
import McpServersView from './views/McpServersView';
import McpServerToolsView from './views/McpServerToolsView';
import AgentToolAvailabilityView from './views/AgentToolAvailabilityView';

function NotFoundView() {
  const path = useRouterState({ select: (s) => s.location.pathname });
  return (
    <PlaceholderView
      title="Not Found"
      note={`No view matches ${path}. Use the sidebar to navigate.`}
    />
  );
}

/**
 * Root: mounts AuthProvider so every route (including /login and /setup)
 * can read auth state. App-owned auth lives here, not in main.tsx, so
 * test routers built from routeTree get it too.
 */
function RootView() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  );
}

const rootRoute = createRootRoute({
  component: RootView,
  // Unknown paths render inside the shell (matches previous behavior), but
  // only once RequireAuth has passed. The root's notFoundComponent renders
  // through the root Outlet, so we re-mount the shell around it explicitly.
  notFoundComponent: () => (
    <RequireAuth>
      <AppShell>
        <NotFoundView />
      </AppShell>
    </RequireAuth>
  ),
});

/**
 * Pathless layout: every app view sits behind RequireAuth + the shell.
 * Anonymous -> /login, first-run -> /setup (issue #122).
 */
const protectedRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'protected',
  component: () => (
    <RequireAuth>
      <AppShell />
    </RequireAuth>
  ),
});

/** Pathless layout for the auth screens (rendered without the shell). */
const publicRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'public',
});

const indexRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/sessions' });
  },
});

/** Session hub (issue #46): conversation list + New chat; replaces the
 * placeholder. "/" keeps redirecting here, so authed users land on their
 * conversations by default. */
const sessionsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/sessions',
  staticData: { title: 'Sessions' },
  component: SessionsHubView,
});

/**
 * Transcript view for one session (issue #43). Session browsing/creation
 * is a later issue; deep-links like /sessions/<id> land here. Params are
 * read via useParams (not route props) because the route tree is
 * hand-written without codegen, so TanStack cannot infer the props type.
 */
function SessionDetailRoute() {
  const { sessionId } = useParams({ from: '/protected/sessions/$sessionId' });
  return <SessionChatView sessionId={sessionId} />;
}

const sessionDetailRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/sessions/$sessionId',
  staticData: { title: 'Sessions' },
  component: SessionDetailRoute,
});

const vaultRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/vault',
  staticData: { title: 'Vault' },
  component: () => (
    <PlaceholderView
      title="Vault"
      note="Context vault browser lands in the Context Manager UI issues."
    />
  ),
});

/** MCP fleet list view (issue #47): persisted servers + live status. */
const mcpRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/mcp',
  staticData: { title: 'MCP Servers' },
  component: McpServersView,
});

/** Tool explorer for one server (issue #49): tools + JSON Schema. Params read
 * via useParams (hand-written route tree, no codegen inference). */
function McpServerToolsRoute() {
  const { serverId } = useParams({ from: '/protected/mcp/servers/$serverId' });
  return <McpServerToolsView serverId={serverId} />;
}

const mcpServerToolsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/mcp/servers/$serverId',
  staticData: { title: 'MCP Tools' },
  component: McpServerToolsRoute,
});

const agentsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/agents',
  staticData: { title: 'Agents' },
  component: AgentsView,
});

/** Per-agent availability tier view (issue #185): what this agent's model
 * actually receives. Params read via useParams (hand-written tree). */
function AgentToolAvailabilityRoute() {
  const { agentId } = useParams({ from: '/protected/agents/$agentId/tools' });
  return <AgentToolAvailabilityView agentId={agentId} />;
}

const agentToolAvailabilityRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/agents/$agentId/tools',
  staticData: { title: 'Agent Tools' },
  component: AgentToolAvailabilityRoute,
});

/** Inference engine settings panel (issue #57): adapter, endpoint, key,
 * model — owner-only writes, hot-swapped on save. */
const settingsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/settings',
  staticData: { title: 'Settings' },
  component: SettingsView,
});

const loginRoute = createRoute({
  getParentRoute: () => publicRoute,
  path: '/login',
  component: LoginView,
});

const setupRoute = createRoute({
  getParentRoute: () => publicRoute,
  path: '/setup',
  component: SetupView,
});

/**
 * Dev-only primitives showcase (issue #7). Public so look & feel can be
 * reviewed without the backend running; remove once views adopt the library.
 */
const galleryRoute = createRoute({
  getParentRoute: () => publicRoute,
  path: '/gallery',
  component: GalleryView,
});

export const routeTree = rootRoute.addChildren([
  protectedRoute.addChildren([
    indexRoute,
    sessionsRoute,
    sessionDetailRoute,
    vaultRoute,
    mcpRoute,
    mcpServerToolsRoute,
    agentsRoute,
    agentToolAvailabilityRoute,
    settingsRoute,
  ]),
  publicRoute.addChildren([loginRoute, setupRoute, galleryRoute]),
]);

export const router = createRouter({
  routeTree,
});

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}

declare module '@tanstack/router-core' {
  interface StaticDataRouteOption {
    title?: string;
  }
}
