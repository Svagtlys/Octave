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
import TableOfContentsView from './views/TableOfContentsView';
import NotebookView from './views/NotebookView';
import AppendixView from './views/AppendixView';
import DevicesView from './views/DevicesView';
import AgentsView from './views/AgentsView';
import SettingsView from './views/SettingsView';
import McpServersView from './views/McpServersView';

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
  staticData: { title: 'Contents' },
  component: TableOfContentsView,
});

/** The hub is the table of contents now (Notebook UI): the old list route
 * redirects rather than dead-ending old links. */
const sessionsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/sessions',
  beforeLoad: () => {
    throw redirect({ to: '/' });
  },
});

/** One notebook's own table of contents (Notebook UI two-level ToC). */
function NotebookRoute() {
  const { notebookId } = useParams({ from: '/protected/n/$notebookId' });
  return <NotebookView notebookId={notebookId} />;
}

const notebookRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/n/$notebookId',
  staticData: { title: 'Notebook' },
  component: NotebookRoute,
});

/** The Appendix: settings as back-of-book (Notebook UI). */
const appendixRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/apx',
  staticData: { title: 'Appendix' },
  component: AppendixView,
});

const devicesRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/devices',
  staticData: { title: 'Devices' },
  component: DevicesView,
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

const agentsRoute = createRoute({
  getParentRoute: () => protectedRoute,
  path: '/agents',
  staticData: { title: 'Agents' },
  component: AgentsView,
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
    notebookRoute,
    appendixRoute,
    devicesRoute,
    sessionDetailRoute,
    vaultRoute,
    mcpRoute,
    agentsRoute,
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
