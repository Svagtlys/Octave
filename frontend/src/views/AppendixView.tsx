// The Appendix — back of the book (E³). Quiet rows: where Octave runs, the
import { PlusIcon } from '../components/ui/icons';// links into the machinery pages, and the Household (owner: add members,
// deactivate). Settings are a once-a-year page, so they live here as a line
// item rather than persistent chrome.
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useAuth } from '../lib/auth/useAuth';
import {
  createUser,
  fetchUsers,
  resetUserPassword,
  setUserStatus,
  type HouseholdUser,
} from '../lib/api/users';
import {
  fetchSubscriptions,
  pollChatGptSignIn,
  setProviderEnv,
  startChatGptSignIn,
  type ChatGptDeviceLogin,
  type SubscriptionStatus,
} from '../lib/api/subscriptions';
import { patchMe } from '../lib/api/client';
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

      <ProfileSection />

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

      <Providers />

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
                    autoComplete="new-password"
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
              autoComplete="new-password"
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
            <PlusIcon /> add member
          </button>
        )}
      </div>
    </section>
  );
}

// — Remote providers (Anthropic/ChatGPT/…) — credentials land in this
// user's own pi home; values never come back from the server.
const ENV_LABELS: Record<string, string> = {
  ANTHROPIC_API_KEY: 'API key (metered billing)',
  ANTHROPIC_OAUTH_TOKEN: 'Claude Pro/Max OAuth token — experimental',
};
const envLabel = (name: string) => ENV_LABELS[name] ?? name.toLowerCase().replaceAll('_', ' ');

function Providers() {
  const [subs, setSubs] = useState<SubscriptionStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const [gpt, setGpt] = useState<ChatGptDeviceLogin | null>(null);
  const [gptBusy, setGptBusy] = useState(false);
  const gptTimer = useRef<number | null>(null);

  const stopGpt = useCallback(() => {
    if (gptTimer.current !== null) window.clearTimeout(gptTimer.current);
    gptTimer.current = null;
    setGpt(null);
  }, []);

  const pollGpt = useCallback(async () => {
    try {
      const r = await pollChatGptSignIn();
      if (r.status === 'pending') {
        gptTimer.current = window.setTimeout(() => void pollGpt(), 3000);
        return;
      }
      gptTimer.current = null;
      setGpt(null);
      if (r.status === 'connected') {
        setFlash('ChatGPT connected — pick a Codex pen under Pens & Machines.');
        load();
      } else {
        setFlash(`ChatGPT sign-in ${r.status} — start it again.`);
      }
    } catch {
      gptTimer.current = window.setTimeout(() => void pollGpt(), 5000);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const beginGpt = useCallback(async () => {
    setGptBusy(true);
    setError(null);
    setFlash(null);
    try {
      const d = await startChatGptSignIn();
      setGpt(d);
      gptTimer.current = window.setTimeout(() => void pollGpt(), 3500);
    } catch {
      setError('Could not start ChatGPT sign-in — try again shortly.');
    } finally {
      setGptBusy(false);
    }
  }, [pollGpt]);

  // never leave a poll timer running after the view unmounts
  useEffect(
    () => () => {
      if (gptTimer.current !== null) window.clearTimeout(gptTimer.current);
    },
    [],
  );

  const load = useCallback(() => {
    fetchSubscriptions()
      .then(setSubs)
      .catch(() => setError('Could not load providers.'));
  }, []);
  useEffect(() => load(), [load]);

  const save = useCallback(
    async (s: SubscriptionStatus) => {
      const entries = Object.entries(draft).filter(([, v]) => v.trim());
      if (!entries.length) return;
      setBusy(true);
      setError(null);
      try {
        await setProviderEnv(
          s.provider,
          Object.fromEntries(entries.map(([k, v]) => [k, v.trim()])),
        );
        setOpenFor(null);
        setDraft({});
        setFlash('Saved — new pages pick it up.');
        load();
      } catch {
        setError('Saving that credential failed.');
      } finally {
        setBusy(false);
      }
    },
    [draft, load],
  );

  const clear = useCallback(
    async (s: SubscriptionStatus) => {
      setBusy(true);
      setError(null);
      try {
        await setProviderEnv(
          s.provider,
          Object.fromEntries(s.credential_names.map((n) => [n, ''])),
        );
        setFlash('Credential removed.');
        load();
      } catch {
        setError('Could not clear that credential.');
      } finally {
        setBusy(false);
      }
    },
    [load],
  );

  return (
    <section className={styles.section}>
      <h2 className={styles.sectionHead}>Remote providers</h2>
      <p className={styles.fine}>
        Bring your own model: keys and plan tokens live only in your own pi
        home. Claude Pro/Max rides the bundled pi-claude-pro extension —
        experimental, Anthropic may change things without notice.
      </p>
      {subs === null && !error && <p className={styles.fine}>…</p>}
      {error && <p className={styles.errorRow} role="alert">{error}</p>}
      {flash && <p className={styles.fine}>{flash}</p>}
      {subs?.map((s) => (
        <div key={s.provider} className={styles.row}>
          <span className={styles.rowKey}>
            {s.connected ? '●' : '○'} {s.label}
          </span>
          <span className={styles.rowHint}>
            {s.connected
              ? s.credential_names.join(', ') || 'signed in'
              : s.provider === 'openai-codex'
                ? gpt
                  ? 'approve the code in the tab you opened…'
                  : 'sign in with ChatGPT'
                : s.env_names.length === 0
                  ? 'browser sign-in flow — coming soon'
                  : 'not connected'}
          </span>
          <span className={styles.leaders} />
          {s.env_names.length > 0 &&
            (openFor === s.provider ? (
              <>
                {s.env_names.map((name) => (
                  <input
                    key={name}
                    className={styles.input}
                    type="password"
                    /* provider keys are not a login — keep password
                       managers from claiming these fields */
                    autoComplete="off"
                    data-form-type="other"
                    placeholder={
                      s.credential_names.includes(name)
                        ? `replace ${envLabel(name)}`
                        : envLabel(name)
                    }
                    value={draft[name] ?? ''}
                    onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}
                  />
                ))}
                <button
                  type="button"
                  className={styles.rowAction}
                  disabled={busy || !Object.values(draft).some((v) => v.trim())}
                  onClick={() => void save(s)}
                >
                  save
                </button>{' '}
                <button type="button" className={styles.linkish} onClick={() => setOpenFor(null)}>
                  cancel
                </button>
              </>
            ) : (
              <>
                {s.connected && (
                  <button
                    type="button"
                    className={styles.linkish}
                    disabled={busy}
                    onClick={() => void clear(s)}
                  >
                    remove
                  </button>
                )}{' '}
                <button
                  type="button"
                  className={styles.rowAction}
                  onClick={() => {
                    setFlash(null);
                    setDraft({});
                    setOpenFor(s.provider);
                  }}
                >
                  {s.connected ? 'replace key' : 'connect'}
                </button>
              </>
            ))}
          {s.provider === 'openai-codex' &&
            (gpt ? (
              <span className={styles.fine}>
                <a href={gpt.verification_uri} target="_blank" rel="noreferrer">
                  open ChatGPT sign-in
                </a>{' '}
                and enter{' '}
                <code
                  style={{ cursor: 'copy', letterSpacing: '0.06em' }}
                  title="click to copy"
                  onClick={() => void navigator.clipboard?.writeText(gpt.user_code)}
                >
                  {gpt.user_code}
                </code>{' '}
                …
                <button
                  type="button"
                  className={styles.linkish}
                  onClick={stopGpt}
                >
                  cancel
                </button>
              </span>
            ) : !s.connected && (
              <button
                type="button"
                className={styles.rowAction}
                disabled={gptBusy}
                onClick={() => void beginGpt()}
              >
                sign in
              </button>
            ))}
        </div>
      ))}
    </section>
  );
}


const FALLBACK_ZONES = [
  'UTC', 'Europe/London', 'Europe/Berlin', 'Europe/Paris', 'Europe/Madrid',
  'Europe/Rome', 'Europe/Stockholm', 'Europe/Istanbul', 'Europe/Moscow',
  'Asia/Dubai', 'Asia/Kolkata', 'Asia/Bangkok', 'Asia/Singapore',
  'Asia/Shanghai', 'Asia/Tokyo', 'Asia/Seoul', 'Australia/Sydney',
  'Pacific/Auckland', 'America/Sao_Paulo', 'America/New_York',
  'America/Chicago', 'America/Denver', 'America/Los_Angeles',
  'America/Anchorage', 'Africa/Cairo', 'Africa/Lagos', 'Africa/Johannesburg',
];

function timeZones(): string[] {
  try {
    const zones = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] })
      .supportedValuesOf?.('timeZone');
    if (zones && zones.length > 5) return zones;
  } catch {
    /* older engines */
  }
  return FALLBACK_ZONES;
}

/** Self-service profile (F): the time zone stamped into agent prompts. */
function ProfileSection() {
  const auth = useAuth();
  const [tz, setTz] = useState<string>(auth.user?.timezone ?? '');
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState('');
  if (!auth.user) return null;

  const save = async (value: string) => {
    setBusy(true);
    setFlash('');
    try {
      await patchMe({ timezone: value === '' ? null : value });
      setTz(value);
      setFlash('saved — agents get your local time');
    } catch {
      setFlash('could not save time zone');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={styles.section}>
      <h2 className={styles.sectionHead}>You</h2>
      <div className={styles.row}>
        <span className={styles.rowKey}>Time zone</span>
        <span className={styles.rowHint}>
          stamped into messages for agents with date/time context on
        </span>
        <span className={styles.leaders} />
        <select
          className={styles.input}
          value={tz}
          disabled={busy}
          onChange={(e) => void save(e.target.value)}
        >
          <option value="">server default</option>
          {timeZones().map((z) => (
            <option key={z} value={z}>
              {z}
            </option>
          ))}
        </select>
      </div>
      {flash && <p className={styles.fine}>{flash}</p>}
    </section>
  );
}
