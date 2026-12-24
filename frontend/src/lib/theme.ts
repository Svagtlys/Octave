// Theme controller for the Notebook skin (light / dark / auto).
//
// The palette lives in index.css: :root holds the light "paper" values and
// [data-theme="dark"] overrides them. CSS-module components consume the
// palette via var(--color-*), so flipping <html data-theme> re-skins them
// wholesale — no React re-render needed. This module owns only three things:
// the chosen mode, the data-theme attribute, and following the OS while in
// 'auto'. Light is the default: with no stored mode and no data-theme, the
// :root values stand.
//
// Remaining dark-mode work: surfaces styled via the inline JS `colors` object
// in src/theme.ts (not var(--color-*)) do not flip yet — see docs/TODO.md.

export type ThemeMode = 'light' | 'dark' | 'auto';
export type ResolvedTheme = 'light' | 'dark';

const KEY = 'octave.theme';
const DARK_META = '#242019';
const LIGHT_META = '#faf6ee';

export function getThemeMode(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY);
    if (v === 'light' || v === 'dark' || v === 'auto') return v;
  } catch {
    /* private mode etc. — fall through to default */
  }
  return 'auto';
}

export function systemPrefersDark(): boolean {
  return (
    typeof window !== 'undefined' &&
    !!window.matchMedia?.('(prefers-color-scheme: dark)').matches
  );
}

export function resolveTheme(mode: ThemeMode): ResolvedTheme {
  if (mode === 'auto') return systemPrefersDark() ? 'dark' : 'light';
  return mode;
}

export function applyTheme(mode: ThemeMode): ResolvedTheme {
  const resolved = resolveTheme(mode);
  document.documentElement.setAttribute('data-theme', resolved);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute('content', resolved === 'dark' ? DARK_META : LIGHT_META);
  }
  // Let inline-`colors` consumers (theme.ts) opt into a refresh if they can.
  window.dispatchEvent(
    new CustomEvent<ResolvedTheme>('octave:theme', { detail: resolved })
  );
  return resolved;
}

export function setThemeMode(mode: ThemeMode): void {
  try {
    localStorage.setItem(KEY, mode);
  } catch {
    /* ignore quota / private mode; apply still works for this session */
  }
  applyTheme(mode);
}

// Apply the stored mode at boot and keep 'auto' live to OS changes. Returns a
// cleanup fn. The index.html head script already set the attribute pre-paint
// (no FOUC); this re-applies to sync the meta tag and wire the OS listener.
export function initTheme(): () => void {
  applyTheme(getThemeMode());
  const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
  if (!mq?.addEventListener) return () => undefined;
  const onChange = () => {
    if (getThemeMode() === 'auto') applyTheme('auto');
  };
  mq.addEventListener('change', onChange);
  return () => mq.removeEventListener('change', onChange);
}
