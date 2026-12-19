// Settings → Devices: pair a personal PC / laptop to run pi as a dial-in
// Octave host (Phase 6a). The pairing code is minted here, redeemed by the
// the downloaded host script on the device; assignment decides WHOSE Octave
// config that machine's sessions run as. Device tokens never reach this UI.
import { useCallback, useEffect, useState } from 'react';
import { Button, Card, Select } from '../components/ui';
import { fetchMe, type AuthUser } from '../lib/api/client';
import {
  assignDevice,
  deleteDevice,
  fetchDevices,
  mintPairCode,
  type Device,
  type HostBinary,
  type PairCodeResponse,
} from '../lib/api/devices';
import styles from './DevicesCard.module.css';

/** Full runnable pipeline for one downloaded build, from the folder it
 * landed in. The origin is the browser's own (never the backend's guess
 * at request.base_url), so it survives the dev proxy and LAN names.
 * Chained through `run` — the daemon blocks there, which is the point. */
function hostRunCommand(origin: string, code: string, b: HostBinary): string {
  const exe = b.name.endsWith('.exe');
  const invoke = exe ? `${b.name}.exe` : `./${b.name}`;
  const chmod = exe ? '' : `chmod +x ${invoke} && `;
  return `${chmod}${invoke} pair ${origin} --code ${code} && ${invoke} run`;
}

function seenLabel(iso: string | null): string {
  if (!iso) return 'never';
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60_000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs}h ago`;
  return new Date(iso).toLocaleDateString();
}

export default function DevicesCard() {
  const [devices, setDevices] = useState<Device[]>([]);
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [isOwner, setIsOwner] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pair, setPair] = useState<PairCodeResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const [copiedBin, setCopiedBin] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setDevices(await fetchDevices());
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        const me = await fetchMe();
        setIsOwner(me.role === 'owner');
        if (me.role === 'owner') {
          const { get } = await import('../lib/api/client');
          setUsers(await get<AuthUser[]>('/api/users'));
        }
      } catch {
        /* the list reload below surfaces real failures */
      }
      await reload();
    })();
    // Online state is server-tracked; poll while this card is open.
    const timer = window.setInterval(() => void reload(), 10_000);
    return () => window.clearInterval(timer);
  }, [reload]);

  const onPair = async () => {
    try {
      setPair(await mintPairCode());
      setCopied(false);
      setCopiedBin(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
    }
  };

  const onCopy = async () => {
    if (!pair) return;
    try {
      await navigator.clipboard.writeText(pair.pair_command);
      setCopied(true);
    } catch {
      /* clipboard denied (http): the text is visible for manual copy */
    }
  };

  const onCopyBin = async (b: HostBinary) => {
    if (!pair) return;
    try {
      await navigator.clipboard.writeText(hostRunCommand(window.location.origin, pair.code, b));
      setCopiedBin(b.name);
    } catch {
      /* clipboard denied (http): the command is visible for manual copy */
    }
  };

  const onAssign = async (device: Device, userId: string) => {
    setNotice(null);
    try {
      await assignDevice(device.id, userId || null);
      await reload();
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
    }
  };

  const onDelete = async (device: Device) => {
    if (!window.confirm(`Forget device “${device.name}”? Its token stops working immediately.`)) {
      return;
    }
    try {
      await deleteDevice(device.id);
      await reload();
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
    }
  };

  const expiresSoon =
    pair && new Date(pair.expires_at).getTime() < Date.now() ? 'expired — mint a new one' : null;

  return (
    <Card header={<strong>Devices</strong>}>
      <div className={styles.body}>
        {isOwner && (
          <div className={styles.pairRow}>
            <Button variant="secondary" onClick={() => void onPair()}>
              Pair a new device
            </Button>
            {pair && (
              <span className={styles.hint}>
                code <code>{pair.code}</code>{' '}
                {expiresSoon ?? (
                  <>
                    expires {new Date(pair.expires_at).toLocaleTimeString()} — valid for one device
                  </>
                )}
              </span>
            )}
          </div>
        )}

        {pair && (
          <div className={styles.pairBox}>
            <p className={styles.hint}>
              On the device (Node.js 22+ — nothing else): paste this once. Or use a
              standalone build below, which needs no Node at all.
            </p>
            <div className={styles.cmdRow}>
              <code className={styles.cmd}>{pair.pair_command}</code>
              <Button variant="ghost" size="sm" onClick={() => void onCopy()}>
                {copied ? 'Copied' : 'Copy'}
              </Button>
            </div>
            {pair.binaries.length > 0 && (
              <>
                <p className={styles.binRowIntro}>No Node on that machine? Standalone builds:</p>
                <div className={styles.binGrid}>
                {pair.binaries.map((b) => (
                  <div key={b.name} className={styles.binCard}>
                    <a className={styles.downloadLink} href={b.url} download>
                      <span className={styles.binName}>{b.label}</span>
                      {b.size_label && <span className={styles.binSize}>{b.size_label}</span>}
                    </a>
                    <div className={styles.binCmdRow}>
                      <code className={styles.binCmd}>
                        {hostRunCommand(window.location.origin, pair.code, b)}
                      </code>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => void onCopyBin(b)}
                      >
                        {copiedBin === b.name ? 'Copied' : 'Copy'}
                      </Button>
                    </div>
                  </div>
                ))}
                </div>
              </>
            )}
            <p className={styles.hint}>
              No pi yet?{' '}
              <a className={styles.hintLink} href={pair.pi_download_url} target="_blank" rel="noreferrer">
                Download pi
              </a>{' '}
              — the host app installs it automatically on first run.
            </p>
          </div>
        )}

        {loadError && <p className={styles.errorText}>{loadError}</p>}
        {notice && <p className={styles.success}>{notice}</p>}

        {devices.length === 0 ? (
          <p className={styles.hint}>No devices paired yet.</p>
        ) : (
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Device</th>
                <th>Status</th>
                <th>Last seen</th>
                {isOwner && <th>Runs as</th>}
              </tr>
            </thead>
            <tbody>
              {devices.map((d) => (
                <tr key={d.id}>
                  <td>{d.name}</td>
                  <td>
                    <span className={d.online ? styles.dotOnline : styles.dotOffline} />{' '}
                    {d.online ? 'online' : 'offline'}
                  </td>
                  <td className={styles.muted}>{seenLabel(d.last_seen_at)}</td>
                  {isOwner && (
                    <td>
                      <Select
                        aria-label={`Run sessions on ${d.name} as`}
                        value={d.user_id ?? ''}
                        onValueChange={(value) => void onAssign(d, value)}
                        options={[
                          { value: '', label: 'unassigned' },
                          ...users.map((u) => ({ value: u.id, label: u.display_name || u.username })),
                        ]}
                      />
                      <Button
                        variant="ghost"
                        size="sm"
                        className={styles.removeBtn}
                        onClick={() => void onDelete(d)}
                      >
                        Forget
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {!isOwner && <p className={styles.hint}>Ask the owner to assign a device to you.</p>}
      </div>
    </Card>
  );
}
