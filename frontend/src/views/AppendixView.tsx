// The Appendix — back of the book (E³). Quiet rows: where Octave runs, the
// links into the machinery pages, and the Household (owner: add members,
// deactivate). Settings are a once-a-year page, so they live here as a line
// item rather than persistent chrome.
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useAuth } from '../lib/auth/useAuth';
import {
  createUser,
  fetchUsers,
  resetUserPassword,
  setUserStatus,
  type HouseholdUser,
} from '../lib/api/users';
import styles from './AppendixView.module.css';

interface AppendixViewProps {
  version?: string;
}

export default function AppendixView({ version }: AppendixViewProps) {
  const navigate = useNavigate();
  const auth = useAuth();
  const isOwner = auth.user?.role === 'owner';

  return (
    <div className={styles.page}>
      <header className={styles.masthead}>
        <button
          type="button"
          className={styles.linkish}
          onClick={() => void navigate({ to: '/' })}
        >
          ← contents
        </button>
        <div className={styles.where}>
          {auth.user ? (
            <button
              type="button"
              className={styles.signOut}
              onClick={() => void auth.logout()}
            >
              {auth.user.display_name} · sign out
            </button>
          ) : null}
        </div>
      </header>

      <h1 className={styles.h1}>Appendix</h1>
      <p className={styles.sub}>the back of the book — machines, pens, household</p>

      <section className={styles.section}>
        <h2 className={styles.sectionHead}>Pens &amp; machines</h2>
        <Row label="Inference & models" hint="adapter, endpoint, pen selection" to="/settings" navigate={navigate} />
        <Row label="Devices & pairing" hint="dial-in runners, pair codes" to="/devices" navigate={navigate} />
        <Row label="Tools (MCP)" hint="servers the agent may use" to="/mcp" navigate={navigate} />
        <Row label="Agents" hint="who writes on your pages" to="/agents" navigate={navigate} />
        {version ? (
          <div className={styles.fine}>octave {version}</div>
        ) : null}
      </section>

      {isOwner ? <Household /> : (
        <section className={styles.section}>
          <h2 className={styles.sectionHead}>Household</h2>
          <p className={styles.fine}>
            The owner manages who may read and write in this house.
          </p>
        </section>
      )}
    </div>
  );
}

function Row({
  label,
  hint,
  to,
  navigate,
}: {
  label: string;
  hint: string;
  to: string;
  navigate: ReturnType<typeof useNavigate>;
}) {
  return (
    <button
      type="button"
      className={styles.row}
      onClick={() => void navigate({ to: to as '/' })}
    >
      <span className={styles.rowKey}>{label}</span>
      <span className={styles.rowHint}>{hint}</span>
      <span className={styles.leaders} />
      <span className={styles.rowGo}>open →</span>
    </button>
  );
}

function Household() {
  const [users, setUsers] = useState<HouseholdUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ username: '', display_name: '', password: '' });
  const [busy, setBusy] = useState(false);
  // Owner password reset: which user the inline form is open for, and a
  // brief success flash (their sessions die with the reset).
  const [resetFor, setResetFor] = useState<string | null>(null);
  const [newPw, setNewPw] = useState('');
  const [flash, setFlash] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchUsers()
      .then(setUsers)
      .catch(() => setError("Couldn't load the household."));
  }, []);

  useEffect(load, [load]);

  const submit = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await createUser(form);
      setForm({ username: '', display_name: '', password: '' });
      setAdding(false);
      load();
    } catch {
      setError('Couldn’t add that member (name taken? server?).');
    } finally {
      setBusy(false);
    }
  }, [form, load]);

  const toggle = useCallback(
    async (u: HouseholdUser) => {
      setBusy(true);
      try {
        await setUserStatus(u.id, u.status === 'active' ? 'deactivated' : 'active');
        load();
      } catch {
        setError('The last owner cannot be deactivated.');
      } finally {
        setBusy(false);
      }
    },
    [load],
  );

  const doReset = useCallback(
    async (u: HouseholdUser) => {
      setBusy(true);
      try {
        await resetUserPassword(u.id, newPw);
        setResetFor(null);
        setNewPw('');
        setFlash(`Password reset for @${u.username} — they are logged out everywhere.`);
      } catch {
        setError('The password reset failed.');
      } finally {
        setBusy(false);
      }
    },
    [newPw],
  );

  return (
    <section className={styles.section}>
      <h2 className={styles.sectionHead}>Household</h2>
      {users === null && !error && <p className={styles.fine}>…</p>}
      {error && <p className={styles.errorRow} role="alert">{error}</p>}
      {flash && <p className={styles.fine}>{flash}</p>}
      {users?.map((u) => (
        <div key={u.id} className={styles.row}>
          <span className={styles.rowKey}>{u.display_name}</span>
          <span className={styles.rowHint}>
            @{u.username} · {u.role}
            {u.status === 'deactivated' ? ' · deactivated' : ''}
          </span>
          <span className={styles.leaders} />
          {u.role !== 'owner' && (
            <>
              <button
                type="button"
                className={styles.rowAction}
                disabled={busy}
                onClick={() => void toggle(u)}
              >
                {u.status === 'active' ? 'deactivate' : 'reactivate'}
              </button>{' '}
              {resetFor === u.id ? (
                <>
                  <input
                    autoFocus
                    className={styles.input}
                    type="password"
                    placeholder="new password"
                    value={newPw}
                    onChange={(e) => setNewPw(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && newPw && void doReset(u)}
                  />{' '}
                  <button
                    type="button"
                    className={styles.rowAction}
                    disabled={busy || !newPw}
                    onClick={() => void doReset(u)}
                  >
                    set
                  </button>{' '}
                  <button
                    type="button"
                    className={styles.linkish}
                    onClick={() => setResetFor(null)}
                  >
                    cancel
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className={styles.linkish}
                  onClick={() => {
                    setFlash(null);
                    setResetFor(u.id);
                  }}
                >
                  reset pw
                </button>
              )}
            </>
          )}
        </div>
      ))}
      <div className={styles.addRow}>
        {adding ? (
          <div className={styles.form}>
            <input
              autoFocus
              className={styles.input}
              placeholder="username (lowercase)"
              value={form.username}
              onChange={(e) => setForm({ ...form, username: e.target.value })}
            />
            <input
              className={styles.input}
              placeholder="display name"
              value={form.display_name}
              onChange={(e) => setForm({ ...form, display_name: e.target.value })}
            />
            <input
              className={styles.input}
              placeholder="initial password"
              type="password"
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
            />
            <div>
              <button
                type="button"
                className={styles.rowAction}
                disabled={busy || !form.username || !form.display_name || !form.password}
                onClick={() => void submit()}
              >
                Add member
              </button>{' '}
              <button
                type="button"
                className={styles.linkish}
                onClick={() => setAdding(false)}
              >
                cancel
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className={styles.addBtn} onClick={() => setAdding(true)}>
            ＋ add member
          </button>
        )}
      </div>
    </section>
  );
}
