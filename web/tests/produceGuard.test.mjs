import assert from "node:assert/strict";
import test from "node:test";
import {
  AccountGuardSummary,
  ProduceGuardEntry,
  ProduceRunSummary,
  ProduceRunTiming,
  accountGuardCapabilityKind,
  formatDenyCounts,
} from "../src/lib/produceSchemas.ts";

test("ProduceGuardEntry parses account_guard shadow denial and preserves backwards compatibility", () => {
  const shadow = ProduceGuardEntry.parse({
    ts: 1798799922.98,
    decision: "allow",
    label: "プロデュース",
    reason: "return to memory_a プロデュース tab",
    block_reason: null,
    account_guard: {
      allowed: false,
      mode: "shadow",
      lease: "post_produce",
      deny: "capability",
      reason: "control incompatible with capability",
      capability: { kind: "finish_memory" },
      danger: { dangerous: false, categories: [], matches: [], in_consult_shop: false },
    },
  });
  assert.equal(shadow.decision, "allow");
  assert.equal(shadow.account_guard?.allowed, false);
  assert.equal(shadow.account_guard?.mode, "shadow");
  assert.equal(shadow.account_guard?.deny, "capability");
  assert.equal(accountGuardCapabilityKind(shadow.account_guard?.capability), "finish_memory");
  assert.equal(accountGuardCapabilityKind("advance_dialog"), "advance_dialog");
  assert.equal(accountGuardCapabilityKind(null), null);

  // Legacy entry without account_guard or block_reason parses cleanly
  const legacy = ProduceGuardEntry.parse({
    ts: 100,
    decision: "allow",
    label: "次へ",
    tap_reason: "dismiss popup",
  });
  assert.equal(legacy.account_guard ?? null, null);
  assert.equal(legacy.block_reason ?? null, null);
});

test("ProduceRunSummary, ProduceRunTiming, and AccountGuardSummary parse telemetry with legacy defaults", () => {
  const summary = ProduceRunSummary.parse({
    run_id: "20270101-053951-test",
    status: "done",
    idol: "葛城リーリヤ【白線】",
    final_rank: "SS+",
    final_score: 18678,
    segments: 5,
    campaign_origin: "20270101-032652-origin",
    ag_mode: "shadow",
    ag_checks: 46,
    ag_denies: 10,
    ag_deny_counts: { capability: 8, target: 2 },
    idol_pb_score: 18819,
    idol_pb_rank: "SS+",
    idol_pb_run_id: "20270101-pb",
    pb_delta: -141,
    is_pb: false,
  });
  assert.equal(summary.segments, 5);
  assert.equal(summary.ag_mode, "shadow");
  assert.equal(summary.ag_denies, 10);
  assert.equal(formatDenyCounts(summary.ag_deny_counts), "capability ×8, target ×2");
  assert.equal(summary.pb_delta, -141);
  assert.equal(summary.is_pb, false);

  const legacySummary = ProduceRunSummary.parse({ run_id: "old-run" });
  assert.equal(legacySummary.segments, 1);
  assert.equal(legacySummary.ag_checks, 0);
  assert.equal(legacySummary.ag_denies, 0);
  assert.deepEqual(legacySummary.ag_deny_counts, {});
  assert.equal(legacySummary.is_pb, false);
  assert.equal(legacySummary.pb_delta ?? null, null);

  const timing = ProduceRunTiming.parse({
    segments: 5,
    campaign_origin: "20270101-032652-origin",
    active_s: 4350.0,
    irl_s: 8700.0,
    active_pct: 50.0,
    battle_s: 1542.0,
    think_s: 1158.0,
    setup_s: 156.0,
    wait_s: 636.0,
    scene_s: 726.0,
    mem_s: 126.0,
  });
  assert.equal(timing.active_pct, 50.0);
  assert.equal(timing.battle_s, 1542.0);

  const agSum = AccountGuardSummary.parse({
    mode: "shadow",
    checks: 323,
    denies: 20,
    deny_counts: { capability: 16, target: 4 },
    segment_checks: 46,
    segment_denies: 10,
    segments: 5,
  });
  assert.equal(agSum.denies, 20);
  assert.equal(agSum.segment_denies, 10);
  assert.equal(agSum.segments, 5);
});
