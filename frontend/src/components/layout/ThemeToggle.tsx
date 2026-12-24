// Compact theme quick-toggle. Cycles Auto → Light → Dark on click, writes
// <html data-theme> via lib/theme.ts, and persists the mode. Icons use
// currentColor so the glyph follows the theme with no extra wiring. Lives in
// the always-mounted SpineNav rail so it's reachable from any page.
import { useState } from 'react';
import { getThemeMode, setThemeMode, type ThemeMode } from '../../lib/theme';

const NEXT: Record<ThemeMode, ThemeMode> = {
  auto: 'light',
  light: 'dark',
  dark: 'auto',
};
const LABEL: Record<ThemeMode, string> = {
  auto: 'Auto (system)',
  light: 'Light',
  dark: 'Dark',
};

function Glyph({ mode }: { mode: ThemeMode }) {
  const common = {
    width: 16,
    height: 16,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.8,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true,
  };
  if (mode === 'light') {
    return (
      <svg {...common}>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19" />
      </svg>
    );
  }
  if (mode === 'dark') {
    return (
      <svg {...common}>
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
      </svg>
    );
  }
  // auto: a circle half-filled.
  return (
    <svg {...common}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor" stroke="none" />
    </svg>
  );
}

export default function ThemeToggle({
  className,
  style,
}: {
  className?: string;
  style?: React.CSSProperties;
}) {
  const [mode, setMode] = useState<ThemeMode>(() => getThemeMode());
  return (
    <button
      type="button"
      className={className}
      style={style}
      onClick={() => {
        const next = NEXT[mode];
        setMode(next);
        setThemeMode(next);
      }}
      title={`Theme: ${LABEL[mode]} — click to change`}
      aria-label={`Theme: ${LABEL[mode]}. Click to change.`}
    >
      <Glyph mode={mode} />
    </button>
  );
}
