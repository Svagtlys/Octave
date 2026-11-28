import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import styles from './Combobox.module.css';

export interface ComboboxProps {
  id?: string;
  /** Full option list; filtered client-side against the typed query. */
  options: string[];
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  disabled?: boolean;
  invalid?: boolean;
}

function ChevronDown() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M6 9l6 6 6-6"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/**
 * Writable dropdown (free text + filtered suggestions). Same box styling as
 * <Input>, same panel styling as the Select popup — unlike the native
 * <datalist>, the panel is themed, matches the box width, and scrolls.
 */
export function Combobox({
  id,
  options,
  value,
  onChange,
  placeholder,
  disabled = false,
  invalid = false,
}: ComboboxProps) {
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const query = value.toLowerCase();
  const exact = options.some((o) => o.toLowerCase() === query);
  const filtered =
    exact || query === '' ? options : options.filter((o) => o.toLowerCase().includes(query));

  // Close on outside click.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener('pointerdown', onPointerDown);
    return () => window.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const select = (option: string) => {
    onChange(option);
    setOpen(false);
    inputRef.current?.focus();
  };

  const onKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      setOpen(false);
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        setHighlight(0);
        return;
      }
      setHighlight((h) =>
        e.key === 'ArrowDown' ? Math.min(h + 1, filtered.length - 1) : Math.max(h - 1, 0)
      );
      return;
    }
    if (e.key === 'Enter' && open && highlight >= 0 && filtered[highlight] !== undefined) {
      e.preventDefault(); // don't submit the form
      select(filtered[highlight]);
    }
  };

  const listId = id ? `${id}-listbox` : undefined;
  const showPanel = open && filtered.length > 0;

  return (
    <div className={styles.wrap} ref={wrapRef}>
      <input
        id={id}
        ref={inputRef}
        className={[styles.input, invalid && styles.invalid].filter(Boolean).join(' ')}
        role="combobox"
        aria-expanded={showPanel}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-invalid={invalid || undefined}
        autoComplete="off"
        placeholder={placeholder}
        disabled={disabled}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setHighlight(-1);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKeyDown}
      />
      <button
        type="button"
        className={styles.chevron}
        tabIndex={-1}
        aria-hidden
        disabled={disabled}
        // preventDefault keeps focus on the input so the panel doesn't close.
        onMouseDown={(e) => {
          e.preventDefault();
          setOpen((o) => !o && filtered.length > 0);
        }}
      >
        <ChevronDown />
      </button>
      {showPanel && (
        <ul className={styles.panel} id={listId} role="listbox">
          {filtered.map((option, index) => (
            <li
              key={option}
              role="option"
              aria-selected={option === value}
              className={[styles.item, index === highlight && styles.highlighted]
                .filter(Boolean)
                .join(' ')}
              // preventDefault so the input never blurs before click lands.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => select(option)}
              onMouseEnter={() => setHighlight(index)}
            >
              {option}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
