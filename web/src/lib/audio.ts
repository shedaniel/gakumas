import { AudioPlayout } from "./audioPlayout";
import { MEDIA_HEADER_BYTES, type MediaHeader } from "./proto";

const RATE = 48000;
const RAMP = 0.015;

/** Slider position (0–1) to gain: squared, so the slider's middle sounds like the middle. */
const gainOf = (volume: number) => Math.min(1, Math.max(0, volume)) ** 2;

/** WebCodecs audio is only exposed in secure contexts (https or localhost). */
export function canPlayAudio(): boolean {
  return window.isSecureContext && "AudioDecoder" in window && "AudioContext" in window;
}

/**
 * Audio queues independently of the video. Create it from a click because browsers
 * only start an AudioContext from a user gesture.
 */
export class AudioPlayer {
  private ctx = new AudioContext({ latencyHint: "interactive", sampleRate: RATE });
  private gain = this.ctx.createGain();
  private envelope = this.ctx.createGain();
  private clock = new AudioPlayout();
  private decoder: AudioDecoder;
  private closed = false;
  private bytes: [number, number][] = [];

  constructor(volume: number) {
    this.gain.gain.value = gainOf(volume);
    this.envelope.connect(this.gain);
    this.gain.connect(this.ctx.destination);
    this.decoder = new AudioDecoder({ output: (d) => this.play(d), error: () => this.reset() });
    this.reset();
    void this.ctx.resume();
  }

  private reset() {
    if (this.closed) return;
    if (this.decoder.state === "closed") {
      this.decoder = new AudioDecoder({ output: (d) => this.play(d), error: () => this.reset() });
    }
    this.decoder.configure({ codec: "opus", sampleRate: RATE, numberOfChannels: 2 });
    this.clock.interrupt();
  }

  push(h: MediaHeader, buf: ArrayBuffer) {
    this.bytes.push([performance.now(), buf.byteLength]);
    if (this.decoder.state !== "configured") return;
    // Abort stale undecoded work after a long main-thread or decoder stall.
    if (this.decoder.decodeQueueSize >= 30) {
      this.decoder.reset();
      this.reset();
    }
    this.decoder.decode(
      new EncodedAudioChunk({
        type: "key",
        timestamp: Math.round(h.ts * 1e6),
        data: new Uint8Array(buf, MEDIA_HEADER_BYTES),
      }),
    );
  }

  private play(d: AudioData) {
    if (this.closed || this.ctx.state !== "running") {
      d.close();
      return;
    }
    const buffer = this.ctx.createBuffer(d.numberOfChannels, d.numberOfFrames, d.sampleRate);
    if (d.format === "f32-planar") {
      for (let c = 0; c < d.numberOfChannels; c++) {
        d.copyTo(buffer.getChannelData(c), { planeIndex: c });
      }
    } else {
      const all = new Float32Array(d.numberOfFrames * d.numberOfChannels);
      d.copyTo(all, { planeIndex: 0, format: "f32" });
      for (let c = 0; c < d.numberOfChannels; c++) {
        const ch = buffer.getChannelData(c);
        for (let i = 0; i < d.numberOfFrames; i++) ch[i] = all[i * d.numberOfChannels + c];
      }
    }
    d.close();

    const slot = this.clock.schedule(this.ctx.currentTime, buffer.duration, this.ctx.sampleRate);
    if (!slot) return;
    const { start, end, rate, fade, cancelFade } = slot;
    // Every tail is safe to end in silence. With a contiguous successor we cancel
    // only that pending fade, leaving the samples and the volume slider untouched.
    const level = this.envelope.gain;
    if (cancelFade) {
      level.cancelScheduledValues(cancelFade);
    } else {
      level.setValueAtTime(0, start);
      level.linearRampToValueAtTime(1, start + fade);
    }
    level.setValueAtTime(1, end - fade);
    level.linearRampToValueAtTime(0, end);

    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.playbackRate.value = rate;
    src.connect(this.envelope);
    src.start(start);
    src.stop(end);
  }

  /** Glides to a new volume (0–1). At 0 packets still decode and play, silently. */
  setVolume(volume: number) {
    const g = this.gain.gain;
    const t = this.ctx.currentTime;
    g.cancelScheduledValues(t);
    g.setValueAtTime(g.value, t);
    g.setTargetAtTime(gainOf(volume), t, RAMP);
  }

  /** Received kbps over the last 2 s, and how far ahead of the playhead sound is queued (ms). */
  stats() {
    const now = performance.now();
    while (this.bytes.length && now - this.bytes[0][0] > 2000) this.bytes.shift();
    const total = this.bytes.reduce((a, [, n]) => a + n, 0);
    const queued = Math.max(0, this.clock.next - this.ctx.currentTime) + (this.ctx.outputLatency || 0);
    return {
      kbps: Math.round((total * 8) / 2 / 1000),
      queuedMs: Math.round(queued * 1000),
      targetMs: Math.round(this.clock.target * 1000),
      underruns: this.clock.underruns,
      dropped: this.clock.dropped,
    };
  }

  close() {
    this.closed = true;
    if (this.decoder.state !== "closed") this.decoder.close();
    void this.ctx.close();
  }
}
