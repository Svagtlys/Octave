/**
 * First-run owner creation (issue #122). Rendered only while the backend
 * reports setup_required; submitting calls /auth/bootstrap which sets the
 * session cookie and transitions straight to authed.
 */
import { useState, type CSSProperties, type FormEvent } from 'react';
import { Navigate } from '@tanstack/react-router';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import { useNativeZoom } from '../lib/useNativeZoom';
import { EyeIcon, EyeOffIcon } from '../components/ui/icons';
import { colors } from '../theme';

export default function SetupView() {
  const { bootstrap, status } = useAuth();
  useNativeZoom(); // credential screen — see useNativeZoom
  const [username, setUsername] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (status === 'authed') {
    return <Navigate to="/" replace />;
  }
  if (status === 'anonymous') {
    // /setup is only for first-run instances.
    return <Navigate to="/login" replace />;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await bootstrap({
        username,
        password,
        display_name: displayName.trim() === '' ? username : displayName,
      });
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 409
          ? 'Setup has already been completed. Sign in instead.'
          : // 422 = body validation (username pattern/length) — same class
            // as the old 400 mapping; both mean "fix the form".
            e instanceof ApiError && (e.status === 400 || e.status === 422)
            ? 'Username must be 2-32 characters: lowercase letters, numbers, dots, dashes, underscores.'
            : 'Could not reach the server. Try again.'
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div style={styles.card}>
      <h2 style={styles.heading}>Welcome to Octave</h2>
      <p style={styles.note}>
        Create the first account. It becomes the owner. Username: 2-32 characters — lowercase
        letters, numbers, dots, dashes, underscores.
      </p>
      <form onSubmit={onSubmit} style={styles.form}>
        <label style={styles.label}>
          Username
          <input
            name="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            autoFocus
            style={styles.input}
          />
        </label>
        <label style={styles.label}>
          Display name
          <input
            name="display_name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            style={styles.input}
          />
        </label>
        <label style={styles.label}>
          Password
          <span style={styles.pwWrap}>
            <input
              name="password"
              type={showPw ? 'text' : 'password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password"
              style={{ ...styles.input, paddingRight: 62 }}
            />
            <button
              type="button"
              onClick={() => setShowPw((v) => !v)}
              aria-pressed={showPw}
              aria-label={showPw ? 'Hide password' : 'Show password'}
              title={showPw ? 'Hide password' : 'Show password'}
              style={styles.pwToggle}
            >
              {showPw ? <EyeOffIcon /> : <EyeIcon />}
            </button>
          </span>
        </label>
        {error !== null && (
          <p role="alert" style={styles.error}>
            {error}
          </p>
        )}
        <button type="submit" disabled={submitting} style={styles.button}>
          {submitting ? 'Creating…' : 'Create owner account'}
        </button>
      </form>
    </div>
  );
}

const styles: Record<string, CSSProperties> = {
  pwWrap: { position: 'relative', display: 'block' },
  pwToggle: {
    position: 'absolute',
    right: 8,
    top: '50%',
    transform: 'translateY(-50%)',
    border: 0,
    background: 'none',
    color: colors.textDim,
    cursor: 'pointer',
    padding: '4px 8px',
    lineHeight: 0,
    display: 'inline-flex',
  },
  card: {
    maxWidth: 360,
    margin: '60px auto',
    padding: 28,
    border: `1px solid ${colors.border}`,
    borderRadius: 12,
    background: colors.panel,
  },
  heading: { fontSize: '1.2rem', marginBottom: 6, textAlign: 'center' },
  note: { fontSize: '0.85rem', color: colors.textDim, marginBottom: 18, textAlign: 'center' },
  form: { display: 'flex', flexDirection: 'column', gap: 14 },
  label: {
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    fontSize: '0.85rem',
    color: colors.textDim,
  },
  input: {
    background: colors.bgDeep,
    border: `1px solid ${colors.border}`,
    borderRadius: 7,
    padding: '9px 12px',
    color: colors.text,
    fontSize: '0.9rem',
  },
  error: { color: colors.err, fontSize: '0.85rem', margin: 0 },
  button: {
    marginTop: 4,
    background: colors.accent,
    color: '#fff',
    border: 'none',
    borderRadius: 7,
    padding: '10px 12px',
    fontSize: '0.9rem',
    fontWeight: 600,
    cursor: 'pointer',
  },
};
