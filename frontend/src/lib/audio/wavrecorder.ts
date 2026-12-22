// Mic capture that produces engine-friendly audio: 16 kHz mono 16-bit
// PCM WAV, assembled in the browser. Lemonade's whisper backend can't
// demux webm/opus, and the container has no ffmpeg to convert — so the
// conversion happens where the audio already lives.

const TARGET_RATE = 16000;

export class MicRecorder {
  private stream: MediaStream;
  private ctx: AudioContext;
  private source: MediaStreamAudioSourceNode;
  private processor: ScriptProcessorNode;
  private chunks: Float32Array[] = [];
  private samples = 0;
  private stopped = false;

  private constructor(stream: MediaStream, ctx: AudioContext) {
    this.stream = stream;
    this.ctx = ctx;
    this.source = ctx.createMediaStreamSource(stream);
    // 2^12 buffer: low CPU, ~100 ms latency at 48 kHz — fine for dictation.
    this.processor = ctx.createScriptProcessor(4096, 1, 1);
    this.processor.onaudioprocess = (e) => {
      const input = e.inputBuffer.getChannelData(0);
      this.chunks.push(new Float32Array(input));
      this.samples += input.length;
    };
    this.source.connect(this.processor);
    this.processor.connect(this.ctx.destination);
  }

  static async open(): Promise<MicRecorder> {
    // The context MUST be constructed synchronously in the user-gesture
    // task — awaiting getUserMedia first burns the activation and Chrome
    // parks the context in `suspended`, so onaudioprocess never fires and
    // whisper gets a header-only WAV ("[BLANK_AUDIO]").
    const ctx = new AudioContext();
    if (ctx.state === 'suspended') await ctx.resume();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    return new MicRecorder(stream, ctx);
  }

  /** Seconds captured so far (for a UI timer / length cap). */
  get seconds(): number {
    return this.samples / this.ctx.sampleRate;
  }

  /** Stops capture and returns the clip as a 16 kHz mono WAV blob. */
  stop(): Blob {
    if (this.stopped) return new Blob([], { type: 'audio/wav' });
    this.stopped = true;
    const rate = this.ctx.sampleRate;
    const merged = new Float32Array(this.samples);
    let off = 0;
    for (const c of this.chunks) {
      merged.set(c, off);
      off += c.length;
    }
    this.processor.disconnect();
    this.source.disconnect();
    this.stream.getTracks().forEach((t) => t.stop());
    void this.ctx.close();
    return encodeWav(resample(merged, rate, TARGET_RATE), TARGET_RATE);
  }
}

function resample(input: Float32Array, from: number, to: number): Float32Array {
  if (from === to) return input;
  const outLen = Math.floor((input.length * to) / from);
  const out = new Float32Array(outLen);
  // Box-average decimation: robust to non-integer ratios, no aliasing
  // drama for speech.
  const ratio = from / to;
  for (let i = 0; i < outLen; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(Math.floor((i + 1) * ratio), input.length);
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = end > start ? sum / (end - start) : 0;
  }
  return out;
}

function encodeWav(samples: Float32Array, rate: number): Blob {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buf);
  const text = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  text(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, 'WAVE');
  text(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buf], { type: 'audio/wav' });
}
