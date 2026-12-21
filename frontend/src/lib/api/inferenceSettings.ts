// Inference engine settings API surface (issue #57). Mirrors the backend
// contract in backend/src/octave/routes/settings_inference.py. The API key
// never crosses the wire inbound — GET exposes only api_key_set (no key
// material, not even a hint); a blank api_key on update keeps the stored
// key, and only clear_api_key removes it.
import { get, put } from './client';

export interface InferenceConfig {
  source: 'db' | 'env';
  adapter: string;
  base_url: string;
  default_model: string | null;
  api_key_set: boolean;
}

export interface UpdateInferenceConfigInput {
  adapter: string;
  base_url: string;
  default_model: string | null;
  /** Omitted or empty = keep the stored key. */
  api_key?: string | null;
  clear_api_key?: boolean;
}

export interface ModelOption {
  id: string;
  owned_by: string | null;
  /** Engine-reported labels (Lemonade vocabulary: coder, vision, mtp…).
   *  Absent for engines that don't report them. Display-only. */
  labels?: string[];
}

export interface ModelListResult {
  models: ModelOption[];
  tags_probed: boolean;
  tags_derived_for: number;
}

export interface ProbeFields {
  tags_probed: boolean;
  tags_derived_for: number;
  /** False: saved default model is not in the engine catalog. None:
   * engine unreachable at save time (not a verdict). */
  default_model_known?: boolean | null;
}

export interface InferenceConfigUpdate extends InferenceConfig, ProbeFields {}

export async function fetchInferenceSettings(): Promise<InferenceConfig> {
  return get<InferenceConfig>('/api/settings/inference');
}

export async function updateInferenceSettings(
  input: UpdateInferenceConfigInput
): Promise<InferenceConfigUpdate> {
  return put<InferenceConfigUpdate>('/api/settings/inference', input);
}

export async function fetchInferenceModels(): Promise<ModelListResult> {
  return get<ModelListResult>('/api/settings/inference/models');
}

export async function fetchInferenceAdapters(): Promise<string[]> {
  const res = await get<{ adapters: string[] }>('/api/settings/inference/adapters');
  return res.adapters;
}
