import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import {
  BoxV1DecodeError,
  FRAGMENT_PREFIX,
  SHARE_PREFIX,
  decodeBoxV1Fragment,
  encodeBoxV1Fragment,
  parseBoxV1Json,
  summarizeMemoriesByPlan,
  validateBoxV1,
} from "./boxV1.ts";
import type { BoxV1 } from "./types.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../..");
const BOX_V1_PY = path.join(REPO_ROOT, "tools/box_v1.py");

function pyEncode(payload: BoxV1, share = false): string {
  const args = [BOX_V1_PY, "encode"];
  if (share) args.push("--share");
  return execFileSync("python3", args, {
    input: JSON.stringify(payload),
    encoding: "utf-8",
  }).trim();
}

function pyDecode(fragment: string): BoxV1 {
  const out = execFileSync("python3", [BOX_V1_PY, "decode", fragment], {
    encoding: "utf-8",
  }).trim();
  return JSON.parse(out) as BoxV1;
}

const SAMPLE_BOX: BoxV1 = {
  schema: "box_v1",
  exported_at: "2026-12-29T16:00:00Z",
  master_rev: "2026-12-27",
  idols: [
    ["i_card-kllj-3-004", 2, 6],
    ["i_card-kllj-3-001", 1],
  ],
  supports: [
    ["s_card-3-0017", 50, 2],
    ["s_card-3-0110", 45, 4],
    ["s_card-3-0030", null, null],
  ],
  memories: [
    {
      i: "i_card-kllj-1-001",
      p: "S",
      s: [1123, 2209, 2137],
      a: [
        "ability-001-p_memory_skill-common-p_trigger-start_lesson-03-001",
        "ability-p_cd-memory-vocal-450-001",
      ],
      c: [
        ["p_card-01-men-2_011", 1, 0, 1],
        ["p_card-01-ido-3_246", 1, 0],
        ["p_card-01-act-2_001", 1, [0, 1]],
      ],
      t: ["pitem_01-3-346-0", "pitem_00-3-027-0"],
      ph: "mid",
      r: "SS+",
      idx: 115,
    },
    {
      p: "ロジック",
      s: [1000, 900, 1200],
      c: [["p_card-02-act-3_004", 0, 0]],
    },
  ],
  friend_rentals: [["s_card-3-0069", 60, 4]],
};

describe("box_v1 browser wire codec (cross-checked with tools/box_v1.py)", () => {
  it("decodes real #box=v1.<payload> fragment produced by tools/box_v1.py", async () => {
    const fragment = pyEncode(SAMPLE_BOX, false);
    assert.ok(fragment.startsWith(FRAGMENT_PREFIX));

    const decoded = await decodeBoxV1Fragment(fragment);
    assert.deepEqual(decoded, SAMPLE_BOX);
  });

  it("decodes real v1.<payload> share string and full URL containing #box=v1.<payload>", async () => {
    const share = pyEncode(SAMPLE_BOX, true);
    assert.ok(share.startsWith(SHARE_PREFIX));

    assert.deepEqual(await decodeBoxV1Fragment(share), SAMPLE_BOX);
    assert.deepEqual(
      await decodeBoxV1Fragment(`https://example.github.io/gakumas/#box=${share}`),
      SAMPLE_BOX
    );
  });

  it("round-trips TypeScript encodeBoxV1Fragment -> Python tools/box_v1.py decode", async () => {
    const fragment = await encodeBoxV1Fragment(SAMPLE_BOX, FRAGMENT_PREFIX);
    assert.ok(fragment.startsWith(FRAGMENT_PREFIX));

    const decodedByPy = pyDecode(fragment);
    assert.deepEqual(decodedByPy, SAMPLE_BOX);

    const decodedByTs = await decodeBoxV1Fragment(fragment);
    assert.deepEqual(decodedByTs, SAMPLE_BOX);
  });

  it("accepts numeric v=1 payloads and summarizes memory plans", () => {
    const minimal: BoxV1 = { v: 1, supports: [["s_card-3-0017", 50, 2]], memories: [] };
    assert.deepEqual(validateBoxV1(minimal), minimal);
    assert.deepEqual(parseBoxV1Json(JSON.stringify(minimal)), minimal);
    assert.deepEqual(summarizeMemoriesByPlan(SAMPLE_BOX), { S: 1, L: 1, A: 0, other: 0 });
  });

  it("rejects wrong prefix, empty payload, and corrupt base64url fail-closed", async () => {
    await assert.rejects(() => decodeBoxV1Fragment("#box=v2.abc"), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("v2.abc"), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("not-a-fragment"), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("#box=v1."), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("#box=v1.!!!not_b64!!!"), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("#box=v1.a"), BoxV1DecodeError);
    await assert.rejects(() => decodeBoxV1Fragment("#box=v1.AAAA"), BoxV1DecodeError);
  });

  it("rejects invalid JSON inside valid deflate-raw bytes", async () => {
    const badJsonBytes = new TextEncoder().encode("{not valid json");
    const stream = new ReadableStream<BufferSource>({
      start(c) {
        c.enqueue(badJsonBytes as BufferSource);
        c.close();
      },
    }).pipeThrough(new CompressionStream("deflate-raw"));
    const compressed = new Uint8Array(await new Response(stream).arrayBuffer());
    const b64 = Buffer.from(compressed)
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/g, "");

    await assert.rejects(
      () => decodeBoxV1Fragment(`#box=v1.${b64}`),
      (err: unknown) =>
        err instanceof BoxV1DecodeError && /invalid JSON/i.test(err.message)
    );
  });

  it("rejects v != 1, unsupported schema, missing version, and out-of-bounds fields", () => {
    assert.throws(() => validateBoxV1({ v: 2, supports: [] }), BoxV1DecodeError);
    assert.throws(() => validateBoxV1({ schema: "box_v2", supports: [] }), BoxV1DecodeError);
    assert.throws(() => validateBoxV1({ supports: [] }), BoxV1DecodeError);
    assert.throws(() => validateBoxV1([]), BoxV1DecodeError);
    assert.throws(
      () => validateBoxV1({ schema: "box_v1", supports: [["bad_id", 50, 2]] }),
      BoxV1DecodeError
    );
    assert.throws(
      () => validateBoxV1({ schema: "box_v1", supports: [["s_card-3-0017", 61, 4]] }),
      BoxV1DecodeError
    );
    assert.throws(
      () => validateBoxV1({ schema: "box_v1", supports: [["s_card-3-0017", 50, 5]] }),
      BoxV1DecodeError
    );
    assert.throws(
      () => validateBoxV1({ schema: "box_v1", idols: [["i_card-kllj-3-004", 2, 7]] }),
      BoxV1DecodeError
    );
  });
});
