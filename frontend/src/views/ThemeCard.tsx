// Appearance settings (dark-mode task). Self-contained card: light / dark /
// auto. Writes <html data-theme> via lib/theme.ts and persists the mode to
// localStorage. Independent of the inference settings below it, so it renders
// even while those are still loading.
import { useState } from 'react';
import { Card, Field, Select } from '../components/ui';
import { getThemeMode, setThemeMode, type ThemeMode } from '../lib/theme';
import styles from './SettingsView.module.css';

const OPTIONS: { value: ThemeMode; label: string }[] = [
  { value: 'auto', label: 'Auto (follow system)' },
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
];

export default function ThemeCard() {
  const [mode, setMode] = useState<ThemeMode>(() => getThemeMode());

  return (
    <Card className={styles.card} header={<strong>Appearance</strong>}>
      <div className={styles.form}>
        <Field htmlFor="theme-mode" label="Theme">
          <Select
            id="theme-mode"
            options={OPTIONS}
            value={mode}
            onValueChange={(v) => {
              const next = v as ThemeMode;
              setMode(next);
              setThemeMode(next);
            }}
          />
        </Field>
      </div>
    </Card>
  );
}
