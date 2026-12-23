// Speech-to-text: one mic clip in, transcript text out. The composer
// decides where it lands (editable — never auto-sent).

interface ApiErrorBody {
  detail?: string;
}

export async function transcribeClip(blob: Blob, model?: string): Promise<string> {
  const form = new FormData();
  form.append('file', blob, 'clip.wav');
  if (model) form.append('model', model);
  const res = await fetch(
    `${import.meta.env.VITE_API_URL ?? ''}/api/speech/transcribe`,
    {
      method: 'POST',
      credentials: 'include',
      body: form,
    }
  );
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as ApiErrorBody;
      if (body.detail) detail = body.detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  const data = (await res.json()) as { text: string };
  return data.text;
}


// ---- text-to-speech (kokoro-v1) ----

export interface VoiceOption {
  id: string;
  label: string;
}

export interface VoicesResult {
  voices: VoiceOption[];
  default_voice: string;
}

/** Synthesize one span to an audio Blob (mp3). The caller plays it; only
 *  one clip ever plays at a time (see playBlob). */
export async function synthesizeAudio(text: string, voice?: string): Promise<Blob> {
  const res = await fetch(`${import.meta.env.VITE_API_URL ?? ''}/api/speech/synthesize`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, ...(voice ? { voice } : {}) }),
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as ApiErrorBody;
      if (body.detail) detail = body.detail;
    } catch {
      /* audio error body may be non-JSON */
    }
    throw new Error(detail);
  }
  return res.blob();
}

export async function listVoices(): Promise<VoicesResult> {
  const res = await fetch(`${import.meta.env.VITE_API_URL ?? ''}/api/speech/voices`, {
    credentials: 'include',
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as VoicesResult;
}

// A module-singleton player: starting a clip stops the previous one, so a
// fresh read-aloud (or an auto-read) never overlaps whatever is speaking.
let currentAudio: HTMLAudioElement | null = null;

export function stopSpeaking(): void {
  if (currentAudio) {
    currentAudio.pause();
    currentAudio.currentTime = 0;
    currentAudio = null;
  }
}

export async function playBlob(blob: Blob): Promise<void> {
  stopSpeaking();
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  currentAudio = audio;
  await new Promise<void>((resolve, reject) => {
    audio.onended = () => {
      if (currentAudio === audio) currentAudio = null;
      URL.revokeObjectURL(url);
      resolve();
    };
    audio.onerror = () => {
      if (currentAudio === audio) currentAudio = null;
      URL.revokeObjectURL(url);
      reject(new Error('playback failed'));
    };
    void audio.play().catch(reject);
  });
}
