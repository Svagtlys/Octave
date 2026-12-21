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
