import { CirclePause, CornerDownLeft, MonitorX, RotateCw, Space, Undo2, Volume, Volume1, Volume2, VolumeX } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Slider } from "@/components/ui/slider";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { AudioPlayer, canPlayAudio } from "@/lib/audio";
import { useStored } from "@/lib/storage";
import {
  canUseWebCodecs,
  JpegRenderer,
  MseRenderer,
  WebCodecsRenderer,
  type DecodePath,
  type Renderer,
} from "@/lib/decoders";
import {
  KIND_H264,
  KIND_HEVC,
  KIND_JPEG,
  KIND_OPUS,
  KIND_VP9,
  parseMediaHeader,
  parseMediaHello,
  type InputEvent,
  type StreamSettings,
} from "@/lib/proto";

const HIDDEN_PAUSE_MS = 60_000;
const IDLE_PAUSE_MS = 15 * 60_000;

function videoCodecName(kind: number): string | null {
  if (kind === KIND_H264) return "H.264";
  if (kind === KIND_HEVC) return "HEVC";
  if (kind === KIND_VP9) return "VP9";
  return null;
}

export type StreamStats = {
  path: DecodePath | null;
  width: number;
  height: number;
  fps: number;
  kbps: number;
  ageMs: number | null;
  backlog: number | null;
  resets: number;
  /** Game sound, while it is on: received kbps and how far ahead of the speaker it is queued. */
  audio: { kbps: number; queuedMs: number } | null;
};

const KEYS = [
  { key: "Escape", label: "Back", hint: "Esc", icon: <Undo2 /> },
  { key: "Return", label: "Enter", hint: "↵", icon: <CornerDownLeft /> },
  { key: "space", label: "Space", hint: "␣", icon: <Space /> },
];

/** Floating key buttons, revealed while the pointer is over the stage. */
function KeyDock({ onKey, disabled }: { onKey: (key: string) => void; disabled: boolean }) {
  return (
    <div className="pointer-events-none absolute top-3 right-3 flex flex-col gap-1.5 opacity-0 transition-opacity duration-200 ease-out group-hover/stage:pointer-events-auto group-hover/stage:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100 motion-reduce:transition-none [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
      {KEYS.map((k) => (
        <Tooltip key={k.key}>
          <TooltipTrigger asChild>
            <Button
              size="icon"
              variant="ghost"
              aria-label={k.label}
              disabled={disabled}
              onClick={() => onKey(k.key)}
              className={STAGE_BUTTON}
            >
              {k.icon}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">
            {k.label} <kbd className="ml-1 font-mono opacity-70">{k.hint}</kbd>
          </TooltipContent>
        </Tooltip>
      ))}
    </div>
  );
}

export const PATH_LABEL: Record<DecodePath, string> = { webcodecs: "WebCodecs", mse: "MSE", jpeg: "JPEG" };

type Props = {
  clockOffset: number;
  settings: StreamSettings;
  onStreamId: (id: number | null) => void;
  onInput: (ev: InputEvent) => void;
  onStats: (s: StreamStats) => void;
  interactive: boolean;
  /** Drawn over the game picture, in its coordinates. */
  overlay?: ReactNode;
  /** Pointer position over the picture (0..1), null when it leaves. Never sent to the game. */
  onHover?: (p: { x: number; y: number } | null) => void;
};

const STAGE_BUTTON =
  "size-9 rounded-full bg-black/45 text-white/85 backdrop-blur-md hover:bg-black/65 hover:text-white active:scale-95";

const REVEAL_MS = 3000;

/**
 * Speaker toggle in the stage's corner, with a volume slider that slides out to its left on hover,
 * keyboard focus, or a tap. Sound starts muted: browsers only play it after a click. On touch, the
 * first tap on a playing speaker reveals the slider instead of muting.
 */
function SoundButton({
  on,
  onToggle,
  volume,
  onVolume,
}: {
  on: boolean;
  onToggle: () => void;
  volume: number;
  onVolume: (v: number) => void;
}) {
  const supported = canPlayAudio();
  const [open, setOpen] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const touch = useRef(false);
  const reveal = useCallback(() => {
    setOpen(true);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(false), REVEAL_MS);
  }, []);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const label = !supported
    ? window.isSecureContext
      ? "Sound unsupported here"
      : "Sound needs HTTPS"
    : on
      ? "Mute"
      : "Sound";
  const Icon = !on ? VolumeX : volume === 0 ? Volume : volume < 50 ? Volume1 : Volume2;
  return (
    <div
      data-open={open}
      className="group/vol absolute right-3 bottom-2 flex flex-row-reverse items-center rounded-full bg-black/45 backdrop-blur-md"
    >
      <Tooltip>
        <TooltipTrigger asChild>
          <span>
            <Button
              size="icon"
              variant="ghost"
              aria-label={label}
              aria-pressed={on}
              disabled={!supported}
              onPointerDown={(e) => (touch.current = e.pointerType !== "mouse")}
              onClick={() => {
                const revealOnly = touch.current && on && !open;
                if (touch.current) reveal();
                touch.current = false;
                if (!revealOnly) onToggle();
              }}
              className="size-9 rounded-full text-white/85 hover:bg-black/35 hover:text-white active:scale-95"
            >
              <Icon />
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent side="top">{label}</TooltipContent>
      </Tooltip>
      {supported && (
        <div className="w-0 overflow-hidden opacity-0 transition-[width,opacity] duration-200 ease-out group-hover/vol:w-24 group-hover/vol:opacity-100 group-has-[:focus-visible]/vol:w-24 group-has-[:focus-visible]/vol:opacity-100 group-data-[open=true]/vol:w-24 group-data-[open=true]/vol:opacity-100 motion-reduce:transition-none">
          <div className="flex h-9 w-24 items-center pr-1 pl-3.5">
            <Slider
              aria-label="Volume"
              min={0}
              max={100}
              step={1}
              value={[volume]}
              onValueChange={([v]) => {
                onVolume(v);
                if (open) reveal();
              }}
              onValueCommit={() => open && reveal()}
              onPointerDown={(e) => {
                if (e.pointerType !== "mouse") reveal();
              }}
              className="[&_[data-slot=slider-range]]:bg-white [&_[data-slot=slider-thumb]]:border-white [&_[data-slot=slider-track]]:bg-white/25"
            />
          </div>
        </div>
      )}
    </div>
  );
}

/** Pauses the stream after a while in a background tab or without any interaction. */
function useAutoPause(paused: boolean, pause: () => void) {
  useEffect(() => {
    if (paused) return;
    let last = Date.now();
    let hiddenTimer: number | undefined;
    const touch = () => (last = Date.now());
    const onVisibility = () => {
      window.clearTimeout(hiddenTimer);
      if (document.hidden) hiddenTimer = window.setTimeout(pause, HIDDEN_PAUSE_MS);
      else touch();
    };
    const events = ["pointerdown", "pointermove", "keydown", "wheel"] as const;
    for (const ev of events) window.addEventListener(ev, touch, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);
    onVisibility();
    const check = window.setInterval(() => Date.now() - last > IDLE_PAUSE_MS && pause(), 30_000);
    return () => {
      for (const ev of events) window.removeEventListener(ev, touch);
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearTimeout(hiddenTimer);
      window.clearInterval(check);
    };
  }, [paused, pause]);
}

/** Plays this viewer's media socket and turns pointer gestures into normalised input events. */
export function LiveView({ clockOffset, settings, onStreamId, onInput, onStats, interactive, overlay, onHover }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const [path, setPath] = useState<DecodePath | null>(null);
  const [hasFrame, setHasFrame] = useState(false);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [fit, setFit] = useState({ w: 0, h: 0 });
  const [hud, setHud] = useState<StreamStats | null>(null);
  const [paused, setPaused] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const audioRef = useRef<AudioPlayer | null>(null);
  const [sound, setSound] = useState(false);
  const [volume, setVolume] = useStored("sound.volume", 70);
  const volumeRef = useRef(volume);
  volumeRef.current = volume;
  const live = useRef({ clockOffset, settings, onStats, onStreamId, sound });
  live.current = { clockOffset, settings, onStats, onStreamId, sound };
  const pause = useCallback(() => setPaused(true), []);
  useAutoPause(paused, pause);

  useEffect(() => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ settings }));
  }, [settings]);

  // The game host runs this viewer's Opus encoder only while sound is on.
  const toggleSound = useCallback(() => {
    const on = !audioRef.current;
    audioRef.current?.close();
    audioRef.current = on ? new AudioPlayer(volumeRef.current / 100) : null;
    setSound(on);
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ settings: { audio: on } }));
  }, []);

  // Volume is applied in the browser; 0 keeps the stream and plays it silently.
  const changeVolume = useCallback(
    (v: number) => {
      setVolume(v);
      volumeRef.current = v;
      if (audioRef.current) audioRef.current.setVolume(v / 100);
      else if (v > 0) toggleSound();
    },
    [setVolume, toggleSound],
  );

  useEffect(
    () => () => {
      audioRef.current?.close();
      audioRef.current = null;
    },
    [],
  );

  useEffect(() => {
    if (paused) {
      setHasFrame(false);
      setHud(null);
      live.current.onStreamId(null);
      return;
    }
    let stopped = false;
    let ws: WebSocket | null = null;
    let retry: number | undefined;
    let renderer: Renderer | null = null;
    let kind = 0;
    const recv: [number, number][] = [];
    let lastAge: number | null = null;
    let lastSize = { w: 0, h: 0 };
    let shownAge: number | null = null;
    const drawn = (ts?: number) => {
      setHasFrame(true);
      if (ts !== undefined) shownAge = (Date.now() / 1000 + live.current.clockOffset - ts) * 1000;
    };

    const rendererFor = (k: number): Renderer | null => {
      const canvas = canvasRef.current;
      const video = videoRef.current;
      if (!canvas || !video) return null;
      if (k === KIND_JPEG) return new JpegRenderer(canvas, drawn);
      const name = videoCodecName(k);
      if (!name) return null;
      if (canUseWebCodecs()) return new WebCodecsRenderer(canvas, drawn, () => setBlocked(`${name} unsupported here`));
      if (k === KIND_H264) return new MseRenderer(video, live.current.settings.fps, drawn);
      setBlocked(`${name} needs HTTPS`);
      return null;
    };

    const onFrame = (buf: ArrayBuffer) => {
      const h = parseMediaHeader(buf);
      if (h.kind === KIND_OPUS) {
        audioRef.current?.push(h, buf);
        return h.ts;
      }
      if (h.kind !== kind) {
        renderer?.close();
        kind = h.kind;
        setBlocked(null);
        shownAge = null;
        renderer = rendererFor(kind);
        setPath(renderer?.path ?? null);
        setHasFrame(false);
      }
      if (h.width !== lastSize.w || h.height !== lastSize.h) {
        lastSize = { w: h.width, h: h.height };
        setSize(lastSize);
      }
      renderer?.push(h, buf);
      const now = performance.now();
      recv.push([now, buf.byteLength]);
      lastAge = (Date.now() / 1000 + live.current.clockOffset - h.ts) * 1000;
      return h.ts;
    };

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const prefs = encodeURIComponent(JSON.stringify({ ...live.current.settings, audio: live.current.sound }));
      ws = new WebSocket(`${proto}//${location.host}/ws/media?s=${prefs}`);
      wsRef.current = ws;
      ws.binaryType = "arraybuffer";
      ws.onmessage = (e) => {
        if (!(e.data instanceof ArrayBuffer)) {
          const id = parseMediaHello(String(e.data));
          if (id !== null) live.current.onStreamId(id);
          return;
        }
        const ts = onFrame(e.data);
        // Acks let the gateway see how far behind this viewer is, even behind a buffering proxy.
        if (ws?.readyState === WebSocket.OPEN) ws.send(`{"ack":${ts}}`);
      };
      ws.onclose = (e) => {
        renderer?.close();
        renderer = null;
        kind = 0;
        live.current.onStreamId(null);
        if (e.code === 4000) setPaused(true);
        else if (!stopped) retry = window.setTimeout(connect, 1500);
      };
    };
    connect();

    const tick = window.setInterval(() => {
      const now = performance.now();
      while (recv.length && now - recv[0][0] > 2000) recv.shift();
      const bytes = recv.reduce((a, [, n]) => a + n, 0);
      const stats = {
        path: renderer?.path ?? null,
        width: lastSize.w,
        height: lastSize.h,
        fps: recv.length / 2,
        kbps: Math.round((bytes * 8) / 2 / 1000),
        ageMs: shownAge ?? lastAge,
        backlog: renderer?.health?.().backlog ?? null,
        resets: renderer?.health?.().resets ?? 0,
        audio: audioRef.current?.stats() ?? null,
      };
      setHud(stats);
      live.current.onStats(stats);
    }, 500);

    return () => {
      stopped = true;
      window.clearTimeout(retry);
      window.clearInterval(tick);
      ws?.close();
      wsRef.current = null;
      renderer?.close();
    };
  }, [paused]);

  // Fit the surface into the stage while keeping the frame's aspect ratio.
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const update = () => {
      const fw = size.w || 9;
      const fh = size.h || 16;
      const scale = Math.min((box.clientWidth - 24) / fw, (box.clientHeight - 24) / fh);
      setFit({ w: Math.max(0, Math.floor(fw * scale)), h: Math.max(0, Math.floor(fh * scale)) });
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(box);
    return () => ro.disconnect();
  }, [size.w, size.h]);

  const down = useRef(false);
  const lastMove = useRef(0);
  const norm = (e: React.PointerEvent) => {
    const r = e.currentTarget.getBoundingClientRect();
    return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  };
  const release = (e: React.PointerEvent) => {
    if (!down.current) return;
    down.current = false;
    onInput({ kind: "up", ...norm(e) });
  };
  const useVideo = path === "mse";

  return (
    <div
      ref={boxRef}
      className="group/stage relative flex min-h-0 flex-1 items-center justify-center overflow-hidden bg-stage"
    >
      <div
        style={{ width: fit.w, height: fit.h }}
        className={`relative touch-none select-none ${interactive ? "cursor-crosshair" : "cursor-not-allowed"}`}
        onContextMenu={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          if (!interactive || e.button !== 0) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          down.current = true;
          onInput({ kind: "down", ...norm(e) });
        }}
        onPointerMove={(e) => {
          if (e.pointerType === "mouse") onHover?.(norm(e));
          if (!down.current) return;
          const now = performance.now();
          if (now - lastMove.current < 16) return;
          lastMove.current = now;
          onInput({ kind: "move", ...norm(e) });
        }}
        onPointerLeave={() => onHover?.(null)}
        onPointerUp={release}
        onPointerCancel={release}
        onWheel={(e) => {
          if (interactive) onInput({ kind: "wheel", dy: e.deltaY });
        }}
      >
        <canvas ref={canvasRef} className={`absolute inset-0 size-full rounded-md ${useVideo ? "hidden" : ""}`} />
        <video
          ref={videoRef}
          muted
          autoPlay
          playsInline
          disablePictureInPicture
          className={`pointer-events-none absolute inset-0 size-full rounded-md ${useVideo ? "" : "hidden"}`}
        />
        {hasFrame && overlay}
      </div>
      {paused ? (
        <div className="absolute flex animate-in flex-col items-center gap-3 duration-200 fade-in-0">
          <CirclePause className="size-8 text-white/50" />
          <Button size="sm" onClick={() => setPaused(false)}>
            <RotateCw data-icon="inline-start" /> Reconnect
          </Button>
        </div>
      ) : blocked ? (
        <div className="absolute flex animate-in flex-col items-center gap-2 text-[13px] text-white/70 duration-200 fade-in-0">
          <MonitorX className="size-6 opacity-70" />
          {blocked}
        </div>
      ) : (
        !hasFrame && <div className="absolute text-[13px] text-white/50">Waiting for frames…</div>
      )}
      <KeyDock disabled={!interactive} onKey={(key) => onInput({ kind: "key", key })} />
      <SoundButton on={sound} onToggle={toggleSound} volume={volume} onVolume={changeVolume} />
      {hud && (
        <div className="pointer-events-none absolute bottom-2 left-3 font-mono text-[11px] text-white/70">
          {hud.width}×{hud.height} · {hud.fps.toFixed(0)} fps · {hud.kbps} kbps
          {hud.ageMs !== null && ` · ${Math.max(0, hud.ageMs).toFixed(0)} ms`}
          {hud.path && ` · ${PATH_LABEL[hud.path]}`}
        </div>
      )}
    </div>
  );
}
