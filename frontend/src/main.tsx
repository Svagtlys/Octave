import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';
import { initTheme } from './lib/theme';

// Flip <html data-theme> from the stored mode and follow the OS while in
// 'auto'. index.html already set the attribute pre-paint; this syncs the
// meta tag and installs the prefers-color-scheme listener.
initTheme();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
);

// PWA: the app-shell worker (public/sw.js) precaches the shell and never
// touches /api or /ws. Dev (vite) skips registration; no stale workers.
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => undefined);
  });
}
