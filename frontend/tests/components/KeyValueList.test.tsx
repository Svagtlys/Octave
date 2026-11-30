// KeyValueList (issue #48): row editor for env/headers. value null = stored
// secret kept (masked placeholder); serialization is the caller's business.
import { useState } from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { KeyValueList, type KeyValueRow } from '../../src/components/ui';

const rows: KeyValueRow[] = [
  { key: 'TOKEN', value: null },
  { key: 'MODE', value: 'dev' },
];

// Controlled wrapper: KeyValueList is presentational, so typing into its
// inputs needs caller state (a no-op onChange would reset controlled values
// between keystrokes).
function Stateful({ onChange }: { onChange: (rows: KeyValueRow[]) => void }) {
  const [value, setValue] = useState(rows);
  return (
    <KeyValueList
      rows={value}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
      labelFor={(i, part) => `${part}-${i}`}
      makeRow={() => ({ key: '', value: '' })}
    />
  );
}

describe('KeyValueList', () => {
  it('renders a row per entry with accessible names', () => {
    render(
      <KeyValueList
        rows={rows}
        onChange={vi.fn()}
        labelFor={(i, part) => `${part}-${i}`}
        makeRow={() => ({ key: '', value: '' })}
      />
    );
    expect(screen.getByDisplayValue('TOKEN')).toBeTruthy();
    expect(screen.getByDisplayValue('dev')).toBeTruthy();
    expect(
      screen.getByPlaceholderText('Saved — leave blank to keep')
    ).toBeTruthy();
  });

  it('editing a value calls onChange with the patched row', async () => {
    const onChange = vi.fn();
    render(<Stateful onChange={onChange} />);
    await userEvent.type(screen.getByDisplayValue('dev'), '-x');
    expect(onChange).toHaveBeenLastCalledWith([
      { key: 'TOKEN', value: null },
      { key: 'MODE', value: 'dev-x' },
    ]);
  });

  it('remove drops the row', async () => {
    const onChange = vi.fn();
    render(
      <KeyValueList
        rows={rows}
        onChange={onChange}
        labelFor={(i, part) => `${part}-${i}`}
        makeRow={() => ({ key: '', value: '' })}
      />
    );
    await userEvent.click(screen.getByRole('button', { name: 'Remove TOKEN' }));
    expect(onChange).toHaveBeenLastCalledWith([{ key: 'MODE', value: 'dev' }]);
  });

  it('add appends a makeRow() row', async () => {
    const onChange = vi.fn();
    render(
      <KeyValueList
        rows={rows}
        onChange={onChange}
        labelFor={(i, part) => `${part}-${i}`}
        makeRow={() => ({ key: '', value: '' })}
      />
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add row' }));
    expect(onChange).toHaveBeenLastCalledWith([...rows, { key: '', value: '' }]);
  });
});
