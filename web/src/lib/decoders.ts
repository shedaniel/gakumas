import JMuxer from "jmuxer";
import { load } from "./storage";
import { KIND_HEVC, KIND_VP9, MEDIA_HEADER_BYTES, type MediaHeader } from "./proto";

/** Which pipeline turns media frames into pixels. */
export type DecodePath = "webcodecs" | "mse" | "jpeg";

/** Called when a frame reaches the screen, with its capture time (server clock, seconds) when known. */
export type OnDrawn = (ts?: number) => void;

export interface Renderer {
  readonly path: DecodePath;
  /** Frames handed to the decoder that have not come out yet, and how often it was restarted to catch up. */
  health?(): { backlog: number; resets: number };
  push(h: MediaHeader, buf: ArrayBuffer): void;
  close(): void;
}

/** WebCodecs is only exposed in secure contexts (https or localhost). */
export function canUseWebCodecs(): boolean {
  return window.isSecureContext && "VideoDecoder" in window;
}

function draw(canvas: HTMLCanvasElement, src: CanvasImageSource, w: number, h: number) {
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  canvas.getContext("2d")?.drawImage(src, 0, 0, w, h);
}

/** JPEG frames: latest wins, decoding never queues. */
export class JpegRenderer implements Renderer {
  readonly path = "jpeg";
  private busy = false;
  private pending: [MediaHeader, ArrayBuffer] | null = null;

  constructor(private canvas: HTMLCanvasElement, private onDrawn: OnDrawn) {}

  push(h: MediaHeader, buf: ArrayBuffer) {
    if (this.busy) {
      this.pending = [h, buf];
      return;
    }
    void this.decode(h, buf);
  }

  private async decode(h: MediaHeader, buf: ArrayBuffer) {
    this.busy = true;
    try {
      const bmp = await createImageBitmap(new Blob([buf.slice(MEDIA_HEADER_BYTES)], { type: "image/jpeg" }));
      draw(this.canvas, bmp, bmp.width, bmp.height);
      bmp.close();
      this.onDrawn(h.ts);
    } catch {
      // a corrupt frame is skipped
    } finally {
      this.busy = false;
      const next = this.pending;
      this.pending = null;
      if (next) void this.decode(...next);
    }
  }

  close() {}
}

const hex2 = (n: number) => n.toString(16).padStart(2, "0");

/** Offset of the first NAL unit (just past its start code) matching `isType`, or -1. */
function findNal(au: Uint8Array, isType: (header: number) => boolean): number {
  for (let i = 0; i + 3 < au.length; i++) {
    if (au[i] === 0 && au[i + 1] === 0 && au[i + 2] === 1 && isType(au[i + 3])) return i + 3;
  }
  return -1;
}

/** "avc1.PPCCLL" from the SPS of an Annex B access unit. */
function avcCodecString(au: Uint8Array): string | null {
  const i = findNal(au, (h) => (h & 0x1f) === 7);
  return i < 0 || i + 3 >= au.length ? null : `avc1.${hex2(au[i + 1])}${hex2(au[i + 2])}${hex2(au[i + 3])}`;
}

/** RFC 6381 "hev1.P.C.TL.B…" from the profile_tier_level of an HEVC SPS. */
function hevcCodecString(au: Uint8Array): string | null {
  const start = findNal(au, (h) => ((h >> 1) & 0x3f) === 33);
  if (start < 0) return null;
  const rbsp: number[] = [];
  for (let i = start; i < au.length && rbsp.length < 16; i++) {
    if (i >= start + 2 && au[i] === 3 && au[i - 1] === 0 && au[i - 2] === 0) continue;
    rbsp.push(au[i]);
  }
  if (rbsp.length < 15) return null;
  const ptl = rbsp.slice(3);
  const space = ["", "A", "B", "C"][ptl[0] >> 6];
  const tier = ptl[0] & 0x20 ? "H" : "L";
  let compat = ((ptl[1] << 24) | (ptl[2] << 16) | (ptl[3] << 8) | ptl[4]) >>> 0;
  let reversed = 0;
  for (let b = 0; b < 32; b++, compat >>>= 1) reversed = ((reversed << 1) | (compat & 1)) >>> 0;
  const constraints = ptl.slice(5, 11);
  while (constraints.length && constraints[constraints.length - 1] === 0) constraints.pop();
  const tail = constraints.map((c) => `.${c.toString(16).toUpperCase()}`).join("");
  return `hev1.${space}${ptl[0] & 0x1f}.${reversed.toString(16).toUpperCase()}.${tier}${ptl[11]}${tail}`;
}

const VP9_CODEC = "vp09.00.31.08";

function codecString(kind: number, frame: Uint8Array): string | null {
  if (kind === KIND_VP9) return VP9_CODEC;
  if (kind === KIND_HEVC) return hevcCodecString(frame);
  return avcCodecString(frame);
}

/** Which inter-frame codecs this browser can decode through WebCodecs. */
export async function webCodecsSupport(): Promise<{ hevc: boolean; vp9: boolean }> {
  if (!canUseWebCodecs()) return { hevc: false, vp9: false };
  const ok = (codec: string) =>
    VideoDecoder.isConfigSupported({ codec })
      .then((r) => !!r.supported)
      .catch(() => false);
  const [hevc, vp9] = await Promise.all([ok("hev1.1.6.L93.B0"), ok(VP9_CODEC)]);
  return { hevc, vp9 };
}

/** H.264, HEVC or VP9 through WebCodecs: lowest latency, decoded frames go straight to the canvas. */
export class WebCodecsRenderer implements Renderer {
  readonly path = "webcodecs";
  private decoder: VideoDecoder | null = null;
  private codec: string | null = null;
  private waitKey = true;
  private decoded = false;
  private inFlight = 0;
  private resets = 0;
  private static readonly MAX_BACKLOG = 6;

  constructor(
    private canvas: HTMLCanvasElement,
    private onDrawn: OnDrawn,
    private onUnsupported: () => void,
  ) {}

  private ensure(codec: string) {
    if (this.decoder && this.codec === codec && this.decoder.state === "configured") return;
    if (this.decoder?.state !== "closed") this.decoder?.close();
    this.codec = codec;
    this.inFlight = 0;
    this.decoder = new VideoDecoder({
      output: (frame) => {
        this.decoded = true;
        this.inFlight = Math.max(0, this.inFlight - 1);
        draw(this.canvas, frame, frame.displayWidth, frame.displayHeight);
        const ts = frame.timestamp / 1e6;
        frame.close();
        this.onDrawn(ts);
      },
      error: () => {
        this.waitKey = true;
        this.decoder = null;
        if (!this.decoded) this.onUnsupported();
      },
    });
    // Software VP9 is cheap at this size; some hardware VP9 paths fall further behind every frame.
    const config: VideoDecoderConfig = { codec, optimizeForLatency: true };
    if (codec.startsWith("vp09")) config.hardwareAcceleration = "prefer-software";
    this.decoder.configure(config);
  }

  push(h: MediaHeader, buf: ArrayBuffer) {
    const data = new Uint8Array(buf, MEDIA_HEADER_BYTES);
    if (h.key) {
      const codec = codecString(h.kind, data);
      if (codec) this.ensure(codec);
      this.waitKey = false;
    }
    if (this.waitKey || !this.decoder || this.decoder.state !== "configured") return;
    // Behind (frames piling up inside the decoder): drop it and restart from the next keyframe.
    if (!h.key && this.inFlight + this.decoder.decodeQueueSize > WebCodecsRenderer.MAX_BACKLOG) {
      this.decoder.close();
      this.decoder = null;
      this.waitKey = true;
      this.resets++;
      return;
    }
    this.inFlight++;
    this.decoder.decode(
      new EncodedVideoChunk({ type: h.key ? "key" : "delta", timestamp: Math.round(h.ts * 1e6), data }),
    );
  }

  health() {
    return { backlog: this.inFlight + (this.decoder?.decodeQueueSize ?? 0), resets: this.resets };
  }

  close() {
    if (this.decoder?.state !== "closed") this.decoder?.close();
  }
}

/**
 * H.264 through Media Source Extensions (works over plain http), muxed to fMP4 by jmuxer.
 * jmuxer only creates its SourceBuffer if the MediaSource is already open when the first frame
 * is parsed, so frames are held (from the latest keyframe on) until its onReady fires.
 */
export class MseRenderer implements Renderer {
  readonly path = "mse";
  private mux: JMuxer;
  private ready = false;
  private held: Uint8Array[] = [];
  private waitKey = true;
  private chase: number;

  constructor(private video: HTMLVideoElement, private fps: number, onDrawn: OnDrawn) {
    this.mux = new JMuxer({
      node: video,
      mode: "video",
      flushingTime: 0,
      maxDelay: 500,
      fps,
      live: true,
      debug: (() => {
        const v = load<number | boolean | string>("gk.debug", 0);
        return v === 1 || v === "1" || v === true;
      })(),
      onReady: () => {
        this.ready = true;
        for (const au of this.held) this.feed(au);
        this.held = [];
      },
    });
    // Playback drifts behind the newest frame; speed up a little to catch up, jump if far behind.
    this.chase = window.setInterval(() => {
      const b = video.buffered;
      if (b.length) {
        const behind = b.end(b.length - 1) - video.currentTime;
        if (behind > 0.5) video.currentTime = b.end(b.length - 1) - 0.02;
        video.playbackRate = behind > 0.15 ? 1.5 : behind > 0.06 ? 1.15 : 1;
      }
      if (video.paused) void video.play().catch(() => {});
    }, 100);
    video.onplaying = video.ontimeupdate = () => onDrawn();
  }

  private feed(au: Uint8Array) {
    this.mux.feed({ video: au, duration: 1000 / this.fps });
  }

  push(h: MediaHeader, buf: ArrayBuffer) {
    if (h.key) this.waitKey = false;
    if (this.waitKey) return;
    const au = new Uint8Array(buf, MEDIA_HEADER_BYTES);
    if (this.ready) {
      this.feed(au);
      return;
    }
    if (h.key) this.held = [];
    this.held.push(au);
  }

  close() {
    window.clearInterval(this.chase);
    this.video.onplaying = this.video.ontimeupdate = null;
    this.mux.destroy();
  }
}
