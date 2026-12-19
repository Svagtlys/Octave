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

export interface PairCodeResponse {
  code: string;
  expires_at: string;
  /** `npx --yes @octave/pi-host pair <server> --code <code>` — copy-paste. */
  pair_command: string;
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
