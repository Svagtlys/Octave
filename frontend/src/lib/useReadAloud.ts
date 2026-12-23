// Read-aloud: plays any transcript span through the kokoro TTS endpoint.
// A single hook owns the "what's speaking" state (only one clip at a time),
// the chosen voice, and the auto-read preference — all persisted to
// localStorage so the setting survives reloads and is per-browser.
// (Server-side per-user voice prefs are the follow-up noted in TODO.)

import { useCallback, useState } from 'react';
import {
  playBlob,
  stopSpeaking,
  synthesizeAudio,
} from './api/speech';

export type AutoRead = 'off' | 'last';

const VOICE_KEY = 'octave.ttsVoice';
const AUTO_KEY = 'octave.autoRead';

function readVoice(): string | null {
  try {
    return localStorage.getItem(VOICE_KEY);
  } catch {
    return null;
  }
}

function readAuto(): AutoRead {
  try {
    return localStorage.getItem(AUTO_KEY) === 'last' ? 'last' : 'off';
  } catch {
    return 'off';
  }
}

export function useReadAloud() {
  const [speakingKey, setSpeakingKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [voice, setVoiceState] = useState<string | null>(readVoice);
  const [autoRead, setAutoReadState] = useState<AutoRead>(readAuto);

  const setVoice = useCallback((v: string | null) => {
    setVoiceState(v);
    try {
      if (v) localStorage.setItem(VOICE_KEY, v);
      else localStorage.removeItem(VOICE_KEY);
    } catch {
      /* storage disabled — session-only pref */
    }
  }, []);

  const setAutoRead = useCallback((v: AutoRead) => {
    setAutoReadState(v);
    try {
      localStorage.setItem(AUTO_KEY, v);
    } catch {
      /* storage disabled */
    }
  }, []);

  const stop = useCallback(() => {
    stopSpeaking();
    setSpeakingKey(null);
  }, []);

  /** Speak `text`, tagged by `key` so the UI can show which row is live. */
  const speak = useCallback(
    async (key: string, text: string) => {
      if (speakingKey === key) {
        stop();
        return;
      }
      setError(null);
      setSpeakingKey(key);
      try {
        const blob = await synthesizeAudio(text, voice ?? undefined);
        // The user may have started another clip / hit stop meanwhile.
        await playBlob(blob);
      } catch (e) {
        setError(e instanceof Error ? e.message : 'could not play audio');
      } finally {
        setSpeakingKey((cur) => (cur === key ? null : cur));
      }
    },
    [speakingKey, voice, stop]
  );

  return { speakingKey, error, voice, setVoice, autoRead, setAutoRead, speak, stop };
}
