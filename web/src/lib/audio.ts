import { MEDIA_HEADER_BYTES, type MediaHeader } from "./proto";

const RATE = 48000;
const MIN_LEAD = 0.03; // s of sound queued ahead of the playhead
const MAX_LEAD = 0.25;
const SLACK = 0.06; // queued this far past the lead: drop packets to catch up
const SHRINK_AFTER = 10; // s without an underrun before the lead shrinks again
const RAMP = 0.015; // s time constant of volume changes, so a drag doesn't click

/** Slider position (0–1) to gain: squared, so the slider's middle sounds like the middle. */
const gainOf = (volume: number) => Math.min(1, Math.max(0, volume)) ** 2;

/** WebCodecs audio is only exposed in secure contexts (https or localhost). */
export function canPlayAudio(): boolean {
  return window.isSecureContext && "AudioDecoder" in window && "AudioContext" in window;
}

/**
 * Plays the game's Opus packets as they arrive. Decoded chunks are scheduled back to back a short
 * lead ahead of the playhead, so sound stays as close to live as the video (drawn on decode). An
 * underrun widens the lead; a backlog drops packets. Create it from a click: browsers only start
 * an AudioContext from a user gesture.
 */
export class AudioPlayer {
  private ctx = new AudioContext({ latencyHint: "interactive", sampleRate: RATE });
  private gain = this.ctx.createGain();
  private decoder: AudioDecoder;
  private next = 0;
  private lead = MIN_LEAD * 2;
  private calmSince = 0;
  private bytes: [number, number][] = [];

  constructor(volume: number) {
    this.gain.gain.value = gainOf(volume);
    this.gain.connect(this.ctx.destination);
    this.decoder = new AudioDecoder({ output: (d) => this.play(d), error: () => this.reset() });
    this.reset();
    void this.ctx.resume();
  }

  private reset() {
    if (this.decoder.state === "closed") {
      this.decoder = new AudioDecoder({ output: (d) => this.play(d), error: () => this.reset() });
    }
    this.decoder.configure({ codec: "opus", sampleRate: RATE, numberOfChannels: 2 });
    this.next = 0;
  }

  push(h: MediaHeader, buf: ArrayBuffer) {
    this.bytes.push([performance.now(), buf.byteLength]);
    if (this.decoder.state !== "configured") return;
    this.decoder.decode(
      new EncodedAudioChunk({
        type: "key",
        timestamp: Math.round(h.ts * 1e6),
        data: new Uint8Array(buf, MEDIA_HEADER_BYTES),
      }),
    );
  }

  private play(d: AudioData) {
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

    const now = this.ctx.currentTime;
    if (this.next < now) {
      if (this.next > 0) this.lead = Math.min(MAX_LEAD, this.lead + 0.02);
      this.calmSince = now;
      this.next = now + this.lead;
    } else if (this.next - now > this.lead + SLACK) {
      return; // behind: let the queue drain
    } else if (now - this.calmSince > SHRINK_AFTER && this.lead > MIN_LEAD) {
      this.lead = Math.max(MIN_LEAD, this.lead - 0.01);
      this.calmSince = now;
    }
    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.gain);
    src.start(this.next);
    this.next += buffer.duration;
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
    const queued = Math.max(0, this.next - this.ctx.currentTime) + (this.ctx.outputLatency || 0);
    return { kbps: Math.round((total * 8) / 2 / 1000), queuedMs: Math.round(queued * 1000) };
  }

  close() {
    if (this.decoder.state !== "closed") this.decoder.close();
    void this.ctx.close();
  }
}
