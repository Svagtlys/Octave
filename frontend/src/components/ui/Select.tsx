import type { ChangeEvent } from 'react';
import styles from './Select.module.css';

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps {
  id?: string;
  options: SelectOption[];
  value?: string;
  defaultValue?: string;
  placeholder?: string;
  disabled?: boolean;
  invalid?: boolean;
  onValueChange?: (value: string) => void;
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
 * Enum selector. Intentionally the *native* `<select>`: the app chrome
 * applies html{zoom} for reading comfort, and portalled JS popovers
 * (Radix "popper") mis-position under CSS zoom — the OS-rendered popup
 * anchors correctly everywhere, keeps full keyboard/screen-reader
 * behavior, and the option list stays themable enough (colors inherit
 * the trigger). API-compatible with the old Radix wrapper.
 */
export function Select({
  id,
  options,
  value,
  defaultValue,
  placeholder = 'Select…',
  disabled = false,
  invalid = false,
  onValueChange,
}: SelectProps) {
  const controlled = value !== undefined;
  const selectProps = {
    id,
    className: [styles.trigger, invalid && styles.invalid].filter(Boolean).join(' '),
    disabled,
    onChange: (event: ChangeEvent<HTMLSelectElement>) =>
      onValueChange?.(event.target.value),
  };
  return (
    <div className={styles.wrap}>
      {controlled ? (
        <select {...selectProps} value={value ?? ''}>
          <Placeholder placeholder={placeholder} options={options} />
          {options.map((opt) => (
            <option key={opt.value} value={opt.value} disabled={opt.disabled}>
              {opt.label}
            </option>
          ))}
        </select>
      ) : (
        <select {...selectProps} defaultValue={defaultValue ?? ''}>
          <Placeholder placeholder={placeholder} options={options} />
          {options.map((opt) => (
            <option key={opt.value} value={opt.value} disabled={opt.disabled}>
              {opt.label}
            </option>
          ))}
        </select>
      )}
      <span className={styles.icon} aria-hidden>
        <ChevronDown />
      </span>
    </div>
  );
}

function Placeholder({
  placeholder,
  options,
}: {
  placeholder: string;
  options: SelectOption[];
}) {
  // Only show the placeholder row when nothing meaningful is selected
  // (empty value) — same contract the Radix version had.
  if (options.some((o) => o.value === '')) return null;
  return (
    <option value="" disabled>
      {placeholder}
    </option>
  );
}
