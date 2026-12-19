// Device pairing & dial-in hosts (Phase 6a). Mirrors the backend contract
// in backend/src/octave/routes/devices.py. Device tokens never appear
// here — they are shown once at pair time, by the device itself.
import { deleteRequest, get, post, put } from './client';

export interface Device {
  id: string;
  name: string;
  enabled: boolean;
  user_id: string | null;
  last_seen_at: string | null;
  online: boolean;
}

export interface DeviceListResponse {
  devices: Device[];
}

export interface HostBinary {
  name: string;
  label: string;
  url: string;
  /** "114 MB" — absent if the server could not stat the file. */
  size_label?: string;
  /** How to make it runnable after download (chmod note on Unix). */
  run_hint?: string;
}

export interface PairCodeResponse {
  code: string;
  expires_at: string;
  /** curl the host runtime from this server, then pair — copy-paste. */
  pair_command: string;
  /** The host runtime as one self-contained file (needs Node 22+). */
  host_script_url: string;
  /** Compiled no-Node-needed builds this server offers; empty if none. */
  binaries: HostBinary[];
  pi_download_url: string;
}

export async function fetchDevices(): Promise<Device[]> {
  const res = await get<DeviceListResponse>('/api/devices');
  return res.devices;
}

export async function mintPairCode(): Promise<PairCodeResponse> {
  return post<PairCodeResponse>('/api/devices/pair-codes', {});
}

export async function assignDevice(
  deviceId: string,
  userId: string | null,
): Promise<void> {
  await put<unknown>(`/api/devices/${deviceId}/assign`, { user_id: userId });
}

export async function deleteDevice(deviceId: string): Promise<void> {
  await deleteRequest<unknown>(`/api/devices/${deviceId}`);
}
