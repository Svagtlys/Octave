/**
 * Sign-in screen (issue #122). A 401 from /auth/login is form feedback —
 * it renders inline rather than bouncing through the auth interceptor.
 */
import { useState, type CSSProperties, type FormEvent } from 'react';
import { Navigate, useNavigate } from '@tanstack/react-router';
import { ApiError } from '../lib/api/client';
import { useAuth } from '../lib/auth/useAuth';
import { useNativeZoom } from '../lib/useNativeZoom';
import { colors } from '../theme';

export default function LoginView() {
  const { login, status } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Password managers mis-anchor their dropdown under the app's
  // html{zoom}; drop it on this credential screen (see useNativeZoom).
  useNativeZoom();

  if (status === 'authed') {
    return <Navigate to="/" replace />;
  }
  if (status === 'setup_required') {
    return <Navigate to="/setup" replace />;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(username, password);
      navigate({ to: '/' });
    } catch (e) {
      setError(
        // 401 (bad credentials) and 422 (request-body validation, checked
        // before any DB lookup — cannot leak account state) both mean the
        // entered pair is simply invalid.
        e instanceof ApiError && (e.status === 401 || e.status === 422)
          ? 'Invalid username or password.'
          : 'Could not reach the server. Try again.'
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div style={styles.card}>
      <h2 style={styles.heading}>Sign in</h2>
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
          Password
          <span style={styles.pwWrap}>
            <input
              name="password"
              type={showPw ? 'text' : 'password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              style={{ ...styles.input, paddingRight: 62 }}
            />
            <button
              type="button"
              onClick={() => setShowPw((v) => !v)}
              aria-pressed={showPw}
              style={styles.pwToggle}
            >
              {showPw ? 'hide' : 'show'}
            </button>
          </span>
        </label>
        {error !== null && (
          <p role="alert" style={styles.error}>
            {error}
          </p>
        )}
        <button type="submit" disabled={submitting} style={styles.button}>
          {submitting ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  );
}

const styles: Record<string, CSSProperties> = {
  card: {
    // The login screen runs at native scale (no html zoom — see
    // useNativeZoom), so the type is sized up to feel like the app's
    // 150% world instead of shrinking next to it.
    maxWidth: 460,
    margin: '72px auto',
    padding: 40,
    border: `1px solid ${colors.border}`,
    borderRadius: 14,
    background: colors.panel,
  },
  heading: { fontSize: '1.7rem', marginBottom: 24, textAlign: 'center' },
  form: { display: 'flex', flexDirection: 'column', gap: 20 },
  label: {
    display: 'flex',
    flexDirection: 'column',
    gap: 8,
    fontSize: '1.05rem',
    color: colors.textDim,
  },
  input: {
    background: colors.bgDeep,
    border: `1px solid ${colors.border}`,
    borderRadius: 9,
    padding: '13px 15px',
    color: colors.text,
    fontSize: '1.15rem',
  },
  pwWrap: { position: 'relative', display: 'block' },
  pwToggle: {
    position: 'absolute',
    right: 10,
    bottom: 8,
    border: 0,
    background: 'none',
    color: colors.textDim,
    fontSize: '0.95rem',
    cursor: 'pointer',
    padding: '2px 8px',
    fontFamily: 'inherit',
  },
  error: { color: colors.err, fontSize: '1.05rem', margin: 0 },
  button: {
    marginTop: 6,
    background: colors.accent,
    color: '#fff',
    border: 'none',
    borderRadius: 9,
    padding: '13px 16px',
    fontSize: '1.1rem',
    fontWeight: 600,
    cursor: 'pointer',
  },
};
