import { Outlet } from '@tanstack/react-router';
import type { ReactNode } from 'react';
import RibbonRail from './RibbonRail';
import SpineNav from './SpineNav';
import StickiesLayer from './StickiesLayer';
import TopBar from './TopBar';
import styles from './AppShell.module.css';

/**
 * Root layout for the Notebook UI (E³, plan 2026-12-29): a single paper
 * column on the desk, the pinned-page ribbon rail, and the Now pile
 * overlay. No sidebar — navigation is the table of contents (routes).
 */
export default function AppShell({ children }: { children?: ReactNode }) {
  return (
    <div className={styles.desk}>
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <SpineNav />
      <RibbonRail />
      {/* SideRail is composed inside SessionChatView (page-scoped). */}
      <div className={styles.pageColumn}>
        <TopBar />
        <main id="main-content" className={styles.content}>
          {children ?? <Outlet />}
        </main>
      </div>
      <StickiesLayer />
    </div>
  );
}
