// Shared color tokens for inline JS styles — Notebook paper skin (E³,
// plan 2026-12-29). These resolve to the CSS custom properties in
// index.css (:root light, [data-theme="dark"] override) rather than literal
// hex, so any inline `style={{ color: colors.text }}` follows the active
// theme AND re-resolves live when data-theme flips — no React re-render.
// Keep the key set in sync with the --color-* tokens in index.css.

export const colors = {
  bg: 'var(--color-bg)', // desk
  bgDeep: 'var(--color-bg-deep)',
  panel: 'var(--color-panel)', // paper
  border: 'var(--color-border)',
  text: 'var(--color-text)', // ink
  textDim: 'var(--color-text-dim)',
  accent: 'var(--color-accent)', // sepia
  accentSoft: 'var(--color-accent-soft)',
  ember: 'var(--color-ember)',
  ok: 'var(--color-ok)',
  okSoft: 'var(--color-ok-soft)',
  err: 'var(--color-err)',
  errSoft: 'var(--color-err-soft)',
  warn: 'var(--color-warn)',
  warnSoft: 'var(--color-warn-soft)',
  sticky: 'var(--color-sticky)',
  // Ribbon lanes have no --color-* token yet (RibbonRail styles them via
  // module CSS); keep literal hex until they're tokenized.
  ribbonRed: '#b04a5a',
  ribbonBlue: '#4a6fa5',
  ribbonGreen: '#5d7a4a',
} as const;
