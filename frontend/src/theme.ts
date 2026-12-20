// Shared color tokens for the application shell — Notebook paper skin (E³,
// plan 2026-12-29). Mirrors src/index.css (single source of truth for
// CSS-module consumers). Inline styles reference these constants.

export const colors = {
  bg: '#efe9dc', // desk
  bgDeep: '#e7e0d1',
  panel: '#faf6ee', // paper
  border: '#e4ddd0',
  text: '#23201c', // ink
  textDim: '#8a8378',
  accent: '#9a6b3f', // sepia
  accentSoft: 'rgba(154, 107, 63, 0.12)',
  ember: '#b3541e',
  ok: '#5d7a4a',
  okSoft: 'rgba(93, 122, 74, 0.14)',
  err: '#a53f3f',
  errSoft: 'rgba(165, 63, 63, 0.1)',
  warn: '#b08a2e',
  warnSoft: 'rgba(176, 138, 46, 0.14)',
  sticky: '#f6e9a8',
  ribbonRed: '#b04a5a',
  ribbonBlue: '#4a6fa5',
  ribbonGreen: '#5d7a4a',
} as const;
