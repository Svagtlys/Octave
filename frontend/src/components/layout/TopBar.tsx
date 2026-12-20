// Paper title strip for the machine pages (/settings, /mcp, /agents,
// /vault). The Notebook surfaces (/ , /n/*, /sessions/*, /apx, /devices)
// render their own headers, so this returns null for them.
import { Link, useRouterState } from '@tanstack/react-router';
import styles from './TopBar.module.css';

const SELF_HEADED = (path: string) =>
  path === '/' ||
  path === '/apx' ||
  path === '/devices' ||
  path.startsWith('/sessions/') ||
  path.startsWith('/n/');

export default function TopBar() {
  const { pathname, matches } = useRouterState({
    select: (s) => ({ pathname: s.location.pathname, matches: s.matches }),
  });
  if (SELF_HEADED(pathname)) return null;
  const title =
    [...matches].reverse().find((m) => m.staticData?.title)?.staticData?.title ?? 'Octave';

  return (
    <header className={styles.bar}>
      <Link to="/" className={styles.back}>
        ← contents
      </Link>
      <h1 className={styles.title}>{title}</h1>
    </header>
  );
}
