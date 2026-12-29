import type { BoxV1, BoxV1ValidationReport } from "./types.ts";

export const BOX_V1_SCHEMA = "box_v1";
export const BOX_V1_VERSION = 1;
export const FRAGMENT_PREFIX = "#box=v1.";
export const SHARE_PREFIX = "v1.";

const MAX_SUPPORT_LEVEL = 60;
const MAX_LIMIT_BREAK = 4;
const MAX_TRAINING_LEVEL = 6;
const MAX_MEMORY_STAT = 9999;

const VALID_PLANS = new Set([
  "S",
  "センス",
  "L",
  "ロジック",
  "A",
  "アノマリー",
  "F",
  "フリー",
]);

const VALID_PHASES = new Set(["mid", "EndAuditionMid", "start", "ProduceStart"]);
const BASE64URL_RE = /^[A-Za-z0-9_-]+$/;

export class BoxV1DecodeError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "BoxV1DecodeError";
  }
}

function isPlainObject(val: unknown): val is Record<string, unknown> {
  return typeof val === "object" && val !== null && !Array.isArray(val);
}

function isValidId(val: unknown, prefix?: string): val is string {
  if (typeof val !== "string" || val.length === 0 || val.length > 256) {
    return false;
  }
  if (prefix !== undefined && (!val.startsWith(prefix) || val.length === prefix.length)) {
    return false;
  }
  for (let i = 0; i < val.length; i++) {
    const code = val.charCodeAt(i);
    if (code < 33 || code > 126 || code === 34 || code === 92) {
      return false;
    }
  }
  return true;
}

function isIntInRange(val: unknown, min: number, max: number): val is number {
  return typeof val === "number" && Number.isInteger(val) && val >= min && val <= max;
}

/**
 * Fail-closed structural validation matching `crates/gk-produce/src/box_v1.rs` and `tools/box_v1.py`.
 */
export function validateBoxV1(data: unknown): BoxV1 {
  if (!isPlainObject(data)) {
    throw new BoxV1DecodeError("box_v1 payload must be a JSON object");
  }

  const schema = data.schema;
  const version = data.v;
  if (schema !== undefined && schema !== BOX_V1_SCHEMA) {
    throw new BoxV1DecodeError(`unsupported box_v1 schema: ${String(schema)}`);
  }
  if (version !== undefined && (typeof version !== "number" || version !== BOX_V1_VERSION)) {
    throw new BoxV1DecodeError(`unsupported box_v1 version v=${String(version)}`);
  }
  if (schema === undefined && version === undefined) {
    throw new BoxV1DecodeError("missing required schema='box_v1' or v=1");
  }

  if (data.idols !== undefined) {
    if (!Array.isArray(data.idols)) {
      throw new BoxV1DecodeError("idols must be an array");
    }
    data.idols.forEach((idol, i) => {
      if (!Array.isArray(idol) || (idol.length !== 2 && idol.length !== 3)) {
        throw new BoxV1DecodeError(`idols[${i}] must be a 2- or 3-element tuple`);
      }
      if (!isValidId(idol[0], "i_card-")) {
        throw new BoxV1DecodeError(`idols[${i}].id invalid: ${String(idol[0])}`);
      }
      if (!isIntInRange(idol[1], 0, MAX_LIMIT_BREAK)) {
        throw new BoxV1DecodeError(`idols[${i}].lb out of bounds: ${String(idol[1])}`);
      }
      if (idol.length === 3 && idol[2] !== null && idol[2] !== undefined) {
        if (!isIntInRange(idol[2], 0, MAX_TRAINING_LEVEL)) {
          throw new BoxV1DecodeError(`idols[${i}].training_lv out of bounds: ${String(idol[2])}`);
        }
      }
    });
  }

  for (const field of ["supports", "friend_rentals"] as const) {
    const arr = data[field];
    if (arr === undefined) continue;
    if (!Array.isArray(arr)) {
      throw new BoxV1DecodeError(`${field} must be an array`);
    }
    arr.forEach((sup, i) => {
      if (!Array.isArray(sup) || (sup.length !== 2 && sup.length !== 3)) {
        throw new BoxV1DecodeError(`${field}[${i}] must be a 2- or 3-element tuple`);
      }
      if (!isValidId(sup[0], "s_card-")) {
        throw new BoxV1DecodeError(`${field}[${i}].id invalid: ${String(sup[0])}`);
      }
      if (sup[1] !== null && sup[1] !== undefined) {
        if (!isIntInRange(sup[1], 1, MAX_SUPPORT_LEVEL)) {
          throw new BoxV1DecodeError(`${field}[${i}].lv out of bounds: ${String(sup[1])}`);
        }
      }
      if (sup.length === 3 && sup[2] !== null && sup[2] !== undefined) {
        if (!isIntInRange(sup[2], 0, MAX_LIMIT_BREAK)) {
          throw new BoxV1DecodeError(`${field}[${i}].lb out of bounds: ${String(sup[2])}`);
        }
      }
    });
  }

  if (data.memories !== undefined) {
    if (!Array.isArray(data.memories)) {
      throw new BoxV1DecodeError("memories must be an array");
    }
    data.memories.forEach((mem, i) => {
      if (!isPlainObject(mem)) {
        throw new BoxV1DecodeError(`memories[${i}] must be an object`);
      }
      if (mem.i !== undefined && mem.i !== null && !isValidId(mem.i, "i_card-")) {
        throw new BoxV1DecodeError(`memories[${i}].i invalid: ${String(mem.i)}`);
      }
      if (mem.p !== undefined && mem.p !== null) {
        if (typeof mem.p !== "string" || !VALID_PLANS.has(mem.p.trim())) {
          throw new BoxV1DecodeError(`memories[${i}].p invalid: ${String(mem.p)}`);
        }
      }
      if (mem.s !== undefined && mem.s !== null) {
        if (!Array.isArray(mem.s) || mem.s.length !== 3) {
          throw new BoxV1DecodeError(`memories[${i}].s must be [vo, da, vi]`);
        }
        mem.s.forEach((val, ax) => {
          if (!isIntInRange(val, 0, MAX_MEMORY_STAT)) {
            throw new BoxV1DecodeError(`memories[${i}].s[${ax}] out of bounds: ${String(val)}`);
          }
        });
      }
      if (mem.a !== undefined) {
        if (!Array.isArray(mem.a)) {
          throw new BoxV1DecodeError(`memories[${i}].a must be an array`);
        }
        mem.a.forEach((ab, j) => {
          if (!isValidId(ab)) {
            throw new BoxV1DecodeError(`memories[${i}].a[${j}] invalid: ${String(ab)}`);
          }
        });
      }
      if (mem.c !== undefined) {
        if (!Array.isArray(mem.c)) {
          throw new BoxV1DecodeError(`memories[${i}].c must be an array`);
        }
        mem.c.forEach((card, j) => {
          if (!Array.isArray(card) || card.length < 1 || card.length > 4) {
            throw new BoxV1DecodeError(`memories[${i}].c[${j}] must be a 1..4-element tuple`);
          }
          if (!isValidId(card[0], "p_card-")) {
            throw new BoxV1DecodeError(`memories[${i}].c[${j}].id invalid: ${String(card[0])}`);
          }
        });
      }
      if (mem.t !== undefined) {
        if (!Array.isArray(mem.t)) {
          throw new BoxV1DecodeError(`memories[${i}].t must be an array`);
        }
        mem.t.forEach((item, j) => {
          if (!isValidId(item, "pitem_")) {
            throw new BoxV1DecodeError(`memories[${i}].t[${j}] invalid: ${String(item)}`);
          }
        });
      }
      if (mem.ph !== undefined && mem.ph !== null) {
        if (typeof mem.ph !== "string" || !VALID_PHASES.has(mem.ph.trim())) {
          throw new BoxV1DecodeError(`memories[${i}].ph invalid: ${String(mem.ph)}`);
        }
      }
    });
  }

  return data as BoxV1;
}

function base64UrlToBytes(b64: string): Uint8Array {
  if (!b64) {
    throw new BoxV1DecodeError("empty box_v1 payload");
  }
  if (!BASE64URL_RE.test(b64) || b64.length % 4 === 1) {
    throw new BoxV1DecodeError("invalid base64url payload");
  }
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const std = b64.replace(/-/g, "+").replace(/_/g, "/") + pad;
  let binary: string;
  try {
    binary = atob(std);
  } catch (err) {
    throw new BoxV1DecodeError(`invalid base64url payload: ${String(err)}`);
  }
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function inflateRaw(compressed: Uint8Array): Promise<Uint8Array> {
  if (typeof DecompressionStream === "undefined") {
    throw new BoxV1DecodeError(
      "Browser does not support DecompressionStream('deflate-raw'); please upload a plain box_v1.json file instead."
    );
  }
  try {
    const stream = new ReadableStream<BufferSource>({
      start(controller) {
        controller.enqueue(compressed as BufferSource);
        controller.close();
      },
    }).pipeThrough(new DecompressionStream("deflate-raw"));
    const buf = await new Response(stream).arrayBuffer();
    return new Uint8Array(buf);
  } catch (err) {
    throw new BoxV1DecodeError(`invalid deflate-raw payload: ${String(err)}`);
  }
}

async function deflateRaw(raw: Uint8Array): Promise<Uint8Array> {
  if (typeof CompressionStream === "undefined") {
    throw new BoxV1DecodeError("Browser does not support CompressionStream('deflate-raw')");
  }
  const stream = new ReadableStream<BufferSource>({
    start(controller) {
      controller.enqueue(raw as BufferSource);
      controller.close();
    },
  }).pipeThrough(new CompressionStream("deflate-raw"));
  const buf = await new Response(stream).arrayBuffer();
  return new Uint8Array(buf);
}

/**
 * Decode `#box=v1.<b64>`, `v1.<b64>`, or a full URL containing `#box=v1.<b64>` fail-closed
 * using native browser `DecompressionStream('deflate-raw')` + `base64url`.
 */
export async function decodeBoxV1Fragment(encoded: string): Promise<BoxV1> {
  let s = encoded.trim();
  const hashIdx = s.indexOf("#box=");
  if (hashIdx !== -1) {
    s = s.slice(hashIdx + "#box=".length);
  } else if (s.startsWith("box=")) {
    s = s.slice("box=".length);
  }

  if (!s.startsWith(SHARE_PREFIX)) {
    throw new BoxV1DecodeError(
      `unsupported box fragment prefix (expected '${SHARE_PREFIX}...')`
    );
  }

  const b64 = s.slice(SHARE_PREFIX.length);
  const compressed = base64UrlToBytes(b64);
  const rawBytes = await inflateRaw(compressed);

  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(rawBytes);
  } catch (err) {
    throw new BoxV1DecodeError(`invalid UTF-8 inside box_v1 payload: ${String(err)}`);
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    throw new BoxV1DecodeError(`invalid JSON inside box_v1 payload: ${String(err)}`);
  }

  return validateBoxV1(parsed);
}

/**
 * Validate, minify, raw-DEFLATE, and base64url-encode a `box_v1` payload.
 */
export async function encodeBoxV1Fragment(
  payload: BoxV1,
  prefix: typeof FRAGMENT_PREFIX | typeof SHARE_PREFIX = FRAGMENT_PREFIX
): Promise<string> {
  const valid = validateBoxV1(payload);
  const raw = new TextEncoder().encode(JSON.stringify(valid));
  const compressed = await deflateRaw(raw);
  return `${prefix}${bytesToBase64Url(compressed)}`;
}

/**
 * Parse and validate a raw `box_v1` JSON string (e.g. from local `.json` upload).
 */
export function parseBoxV1Json(raw: string): BoxV1 {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new BoxV1DecodeError(`invalid JSON file: ${String(err)}`);
  }
  return validateBoxV1(parsed);
}

/**
 * Build a structural validation report matching `BoxV1ValidationReport` when WASM is unavailable.
 */
export function buildStructuralReport(box: BoxV1): BoxV1ValidationReport {
  return {
    valid: true,
    schema: box.schema ?? BOX_V1_SCHEMA,
    version: box.v ?? BOX_V1_VERSION,
    exported_at: box.exported_at,
    master_rev: box.master_rev,
    idols: box.idols?.length ?? 0,
    supports: box.supports?.length ?? 0,
    memories: box.memories?.length ?? 0,
    friend_rentals: box.friend_rentals?.length ?? 0,
    warnings: [],
    source: "structural",
  };
}

export function summarizeMemoriesByPlan(box: BoxV1): Record<"S" | "L" | "A" | "other", number> {
  const counts = { S: 0, L: 0, A: 0, other: 0 };
  for (const m of box.memories ?? []) {
    const p = m.p?.trim();
    if (p === "S" || p === "センス") counts.S += 1;
    else if (p === "L" || p === "ロジック") counts.L += 1;
    else if (p === "A" || p === "アノマリー") counts.A += 1;
    else counts.other += 1;
  }
  return counts;
}
