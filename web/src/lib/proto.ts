import { z } from "zod";

// Mirrors server/gk/proto.py.

export type Envelope<T = unknown> = {
  topic: string;
  seq: number;
  ts: number;
  payload: T;
};

export type GameState = "stopped" | "launching" | "running" | "exited" | "failed";

export type Region = { x: number; y: number; w: number; h: number; full: boolean };

export type Codec = "h264" | "hevc" | "vp9" | "jpeg";

export const CODEC_LABEL: Record<Codec, string> = { h264: "H.264", hevc: "HEVC", vp9: "VP9", jpeg: "JPEG" };

export type StreamSettings = {
  codec: Codec;
  fps: number;
  scale: number;
  bitrateKbps: number;
  jpegQuality: number;
  auto: boolean;
};

/** One viewer's encoder, as the game host runs it. */
export type StreamStatus = {
  settings: StreamSettings;
  effective: { bitrateKbps: number; jpegQuality: number; scale: number };
  size: [number, number];
  fps: number;
  kbps: number;
  /** Game sound on for this viewer (its own Opus encoder), and what that encoder sends. */
  audio?: boolean;
  audioKbps?: number;
};

export const DEFAULT_STREAM: StreamSettings = {
  codec: "h264",
  fps: 30,
  scale: 1,
  bitrateKbps: 2500,
  jpegQuality: 5,
  auto: true,
};

export type HostStatus = {
  game: {
    state: GameState;
    pid: number | null;
    uptime: number | null;
    lastExit: string | null;
    restarts: number;
    autorestart: boolean;
  };
  display: { name: string; alive: boolean };
  capture: {
    region: Region | null;
    /** The pulse source sound is recorded from, and why it last failed (null while it works). */
    audio?: { source: string; error: string | null };
    streams: Record<string, StreamStatus>;
  };
};

export type InputEvent =
  | { kind: "down" | "move" | "up" | "tap"; x: number; y: number }
  | { kind: "wheel"; dy: number }
  | { kind: "key"; key: string }
  | { kind: "text"; text: string };

export type ControlAction =
  | { action: "start"; update?: boolean }
  | { action: "stop" }
  | { action: "restart" }
  | { action: "autorestart"; value: boolean };

export const KIND_JPEG = 1;
export const KIND_H264 = 2;
export const KIND_VP9 = 3;
export const KIND_HEVC = 4;
/** One Opus packet, 48 kHz stereo, 20 ms. Width and height are 0. */
export const KIND_OPUS = 5;
export const FLAG_KEY = 1;
export const MEDIA_HEADER_BYTES = 14;

export type MediaHeader = { kind: number; key: boolean; width: number; height: number; ts: number };

export function parseMediaHeader(buf: ArrayBuffer): MediaHeader {
  const v = new DataView(buf);
  return {
    kind: v.getUint8(0),
    key: (v.getUint8(1) & FLAG_KEY) !== 0,
    width: v.getUint16(2, true),
    height: v.getUint16(4, true),
    ts: v.getFloat64(6, true),
  };
}

/** An input as the bus reports it. Action taps carry their hold (s); action wheels the position they scroll at. */
export type BusInput = (
  | { kind: "down" | "move" | "up"; x: number; y: number }
  | { kind: "tap"; x: number; y: number; hold?: number }
  | { kind: "wheel"; dy: number; x?: number; y?: number }
  | { kind: "key"; key: string }
  | { kind: "text"; text: string }
) & { source?: "human" | "action" };

/** Messages the gateway sends on /ws/rpc. */
export type InMessage =
  | { topic: "scene"; ts: number; payload: Scene }
  | { topic: "actions"; ts: number; payload: { procedures: Procedure[] } }
  | { topic: "action-run"; ts: number; payload: ActionRun }
  | { topic: "action-queue"; ts: number; payload: { items: ActionQueueItem[] } }
  | { topic: "hello"; ts: number; payload: { serverTime: number } }
  | { topic: "status"; ts: number; payload: HostStatus }
  | { topic: "layers"; ts: number; payload: Record<string, boolean> }
  | { topic: "pong"; ts: number; payload: { t: number; serverTime: number } }
  | { topic: "input"; ts: number; payload: BusInput }
  | { topic: "error"; ts: number; payload: { message: string } }
  | { topic: "open-url"; ts: number; payload: { url: string } }
  /** A real battle's assist feed (docs/architecture.md, Exam live feed); parsed by `ExamLive` in lib/exam.ts. */
  | { topic: "exam-live"; ts: number; payload: unknown }
  /** Live produce telemetry from `produce-play` (docs/architecture.md, Produce live feed); parsed by `ProduceLive` in lib/produce.ts. */
  | { topic: "produce"; ts: number; payload: unknown };

const num = z.number();
const point = z.object({ x: num, y: num });
const busInput = z
  .discriminatedUnion("kind", [
    point.extend({ kind: z.enum(["down", "move", "up"]) }),
    point.extend({ kind: z.literal("tap"), hold: num.optional() }),
    z.object({ kind: z.literal("wheel"), dy: num, x: num.optional(), y: num.optional() }),
    z.object({ kind: z.literal("key"), key: z.string() }),
    z.object({ kind: z.literal("text"), text: z.string() }),
  ])
  .and(z.object({ source: z.enum(["human", "action"]).optional() }));

const hostStatus = z.object({
  game: z.object({
    state: z.enum(["stopped", "launching", "running", "exited", "failed"]),
    pid: num.nullable(),
    uptime: num.nullable(),
    lastExit: z.string().nullable(),
    restarts: num,
    autorestart: z.boolean(),
  }),
  display: z.object({ name: z.string(), alive: z.boolean() }),
  capture: z.object({
    region: z.object({ x: num, y: num, w: num, h: num, full: z.boolean() }).nullable(),
    streams: z.record(
      z.string(),
      z.object({
        settings: z.object({
          codec: z.enum(["h264", "hevc", "vp9", "jpeg"]),
          fps: num,
          scale: num,
          bitrateKbps: num,
          jpegQuality: num,
          auto: z.boolean(),
        }),
        effective: z.object({ bitrateKbps: num, jpegQuality: num, scale: num }),
        size: z.tuple([num, num]),
        fps: num,
        kbps: num,
      }),
    ),
  }),
});

const sceneElement = z.object({
  kind: z.enum(["text", "timer", "button", "icon", "badge", "dialog", "tile"]),
  /** x, y, w, h normalised to the game frame (0..1). */
  box: z.tuple([num, num, num, num]),
  text: z.string().default(""),
  score: num.default(1),
  fill: z.tuple([num, num, num]).optional(),
  state: z.enum(["primary", "secondary", "dim"]).optional(),
  badge: z.boolean().default(false),
});
export type SceneElement = z.infer<typeof sceneElement>;
export type ElementKind = SceneElement["kind"];

const scene = z.object({ ts: num, size: z.tuple([num, num]), ms: num, elements: z.array(sceneElement) });
/** What perception recognised on one settled frame. */
export type Scene = z.infer<typeof scene>;

const procParam = z.object({
  name: z.string(),
  label: z.string(),
  default: z.coerce.string(),
  choices: z.array(z.coerce.string()).default([]),
  options: z.array(z.coerce.string()).default([]),
  many: z.boolean().default(false),
});
/**
 * A setting chosen when a procedure starts. `choices` are the only values the server takes; `options` are
 * values it suggests from its data (the idols), not enforced. `many`: a comma separated list of them.
 * Neither list means free text.
 */
export type ProcParam = z.infer<typeof procParam>;

const procedure = z.object({
  id: z.string(),
  label: z.string(),
  hint: z.string().nullish(),
  params: z.array(procParam).default([]),
});
/** A procedure gk-actions can run; `hint` is its status as the home screen last showed it. */
export type Procedure = z.infer<typeof procedure>;

/** Unknown step kinds read as "info", so a new kind on the server never breaks parsing. */
const stepKind = z.enum(["info", "tap", "done", "warn", "error"]).catch("info");

const actionRun = z.object({
  id: num,
  proc: z.string(),
  label: z.string(),
  state: z.enum(["running", "done", "failed", "cancelled"]),
  started: num,
  steps: z.array(z.object({ ts: num, text: z.string(), kind: stepKind })),
  point: z.tuple([num, num]).optional(),
  args: z.record(z.string(), z.coerce.string()).default({}),
});
/** Progress of one procedure run: its steps so far and, while running, where it is about to tap. */
export type ActionRun = z.infer<typeof actionRun>;

const actionQueueItem = z.object({
  id: z.string(),
  proc: z.string(),
  label: z.string().default(""),
  args: z.record(z.string(), z.coerce.string()).default({}),
  queued_at: num,
});
/** One pending procedure in gk-actions' FIFO run queue. */
export type ActionQueueItem = z.infer<typeof actionQueueItem>;

const inMessage = z.discriminatedUnion("topic", [
  z.object({ topic: z.literal("actions"), ts: num, payload: z.object({ procedures: z.array(procedure) }) }),
  z.object({ topic: z.literal("action-run"), ts: num, payload: actionRun }),
  z.object({ topic: z.literal("action-queue"), ts: num, payload: z.object({ items: z.array(actionQueueItem) }) }),
  z.object({ topic: z.literal("scene"), ts: num, payload: scene }),
  z.object({ topic: z.literal("hello"), ts: num, payload: z.object({ serverTime: num }) }),
  z.object({ topic: z.literal("status"), ts: num, payload: hostStatus }),
  z.object({ topic: z.literal("layers"), ts: num, payload: z.record(z.string(), z.boolean()) }),
  z.object({ topic: z.literal("pong"), ts: num, payload: z.object({ t: num, serverTime: num }) }),
  z.object({ topic: z.literal("input"), ts: num, payload: busInput }),
  z.object({ topic: z.literal("error"), ts: num, payload: z.object({ message: z.string() }) }),
  z.object({ topic: z.literal("open-url"), ts: num, payload: z.object({ url: z.string() }) }),
  z.object({ topic: z.literal("exam-live"), ts: z.number().catch(0), payload: z.unknown() }),
  z.object({ topic: z.literal("produce"), ts: z.number().catch(0), payload: z.unknown() }),
]);

/** Parses one /ws/rpc text frame. Unknown topics and malformed frames return null. */
export function parseInMessage(text: string): InMessage | null {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return null;
  }
  const r = inMessage.safeParse(raw);
  return r.success ? r.data : null;
}

const mediaHello = z.object({ stream: z.number() });

/** The stream id the gateway assigns on /ws/media, or null for any other text frame. */
export function parseMediaHello(text: string): number | null {
  try {
    const r = mediaHello.safeParse(JSON.parse(text));
    return r.success ? r.data.stream : null;
  } catch {
    return null;
  }
}

/** Rarity scale for skill cards, P items and P drinks. `legend` is the purple top tier, `trouble` the dark-striped curse cards. */
export const RARITIES = ["N", "R", "SR", "SSR", "legend", "trouble"] as const;
export const Rarity = z.enum(RARITIES);
export type Rarity = z.infer<typeof Rarity>;

/** Structured fields of a skill card (`server/gk/agent/cards.py`). Every field is optional so older catalogues still load. */
export const ZukanCard = z
  .object({
    rarity: Rarity.nullable().catch(null),
    card_type: z.enum(["active", "mental", "trouble"]).nullable().catch(null),
    plan: z.string().nullable(),
    upgraded: z.boolean(),
    /** `stamina` (green heart), `stamina_direct` (red heart) or `resource` (blue diamond, e.g. やる気). */
    cost: z
      .object({
        kind: z.enum(["stamina", "stamina_direct", "resource"]).nullable().catch(null),
        value: z.number().nullable(),
        resource: z.string().nullable(),
      })
      .partial(),
    parameter: z.number().nullable(),
    times: z.number().nullable(),
    genki: z.number().nullable(),
    once_per_lesson: z.boolean(),
    unique: z.boolean(),
    customizable: z.boolean(),
    unlock_plv: z.number().nullable(),
  })
  .partial();
export type ZukanCard = z.infer<typeof ZukanCard>;

/** One P図鑑 entry from `GET /api/zukan` (written by `server/gk/agent/zukan.py`). Every text field comes from OCR. */
export const ZukanEntry = z.object({
  id: z.number(),
  name: z.string(),
  effects: z.array(z.string()),
  /** Limits such as 重複不可 and レッスン中1回. */
  tags: z.array(z.string()).optional(),
  /** Plan type under the icon: フリー / センス / ロジック / アノマリー, or "" when OCR missed it. */
  type: z.string(),
  unlock: z.string().nullable(),
  /** Effects were cut short and no full-text sheet replaced them. */
  truncated: z.boolean().optional(),
  /** 強化 skill card (name ends in "+"). */
  upgraded: z.boolean(),
  /** Paths under `/zukan/`. */
  icon: z.string(),
  panel: z.string(),
  /** Skill cards only. */
  card: ZukanCard.optional(),
  /** P items and P drinks only. */
  rarity: Rarity.nullable().optional().catch(null),
});
export type ZukanEntry = z.infer<typeof ZukanEntry>;

export const Zukan = z.object({
  updated: z.number(),
  kinds: z.object({ card: z.array(ZukanEntry), item: z.array(ZukanEntry), drink: z.array(ZukanEntry) }),
});
export type Zukan = z.infer<typeof Zukan>;
