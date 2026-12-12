import assert from "node:assert/strict";
import test from "node:test";
import { describeStep, recentStepRows } from "../src/lib/produceDecision.ts";

const read = (step, extra = {}) => ({ step, screen: "unknown", week: 5, ts: 1797073528 + step, ...extra });

test("saved 110428 checks retain both neighboring observations without guessing the missing screen", () => {
  const events = [
    read(16, { screen: "week_schedule", recommendation: {kind: "confirm_selected"}, planned_tap: { label: "SELECT" } }),
    read(17), read(18),
    read(19, { screen: "popup_reward", recommendation: {action: "dismiss_popup", item: "仲良しアルバム"},
               planned_tap: {label: "次へ", reason: "dismiss reward popup (pitem_popup)"} }),
  ];
  const [reward, wait, schedule] = recentStepRows(events);
  assert.equal(wait.badge, "Wait");
  assert.equal(wait.summary, "Between Schedule and Reward");
  assert.equal(wait.count, 2);
  assert.equal(wait.ev.step, 17);
  assert.equal(wait.last.step, 18);
  assert.equal(reward.summary, "Plan · 仲良しアルバム");
  assert.match(schedule.summary, /Plan/);
  assert.equal(events.length, 4);
  assert.equal(events[1].screen, "unknown");
});

test("grouping respects distinct waits, weeks, gaps, plans, errors and stops", () => {
  const entries = [
    read(1), read(2, {week: 6}), read(4, {week: 6}), read(5, {wait_kind: "loading/transition"}),
    read(6, {wait_kind: "in-produce transition"}), read(7, {planned_tap: {label: "次へ"}}),
    read(8, {reason: "Read limit reached"}), read(9, {event: "failed", error: "Timed out"}),
    read(10, {event: "guard_blocked", category: "blind_confirm", reason: "Unverified button"}),
    read(11, {event: "stopped", reason: "cancelled"}),
  ];
  const rows = recentStepRows(entries);
  assert.equal(rows.length, entries.length);
  assert.equal(rows[0].badge, "Stopped");
  assert.equal(rows[1].badge, "Blocked");
  assert.equal(rows[1].detail, "Unverified button");
  assert.equal(rows[2].summary, "Timed out");
  assert.equal(rows[3].summary, "Read limit reached");
  assert.equal(rows[4].badge, "Plan");
  assert.equal(rows[4].summary, "次へ");
  assert.equal(rows[5].summary, "Screen transition");
  assert.equal(rows[6].summary, "Loading or changing screens");
});

test("incomplete evidence stays explicit and unrecognized event types are readable", () => {
  assert.equal(describeStep(read(1)).summary, "Screen unreadable");
  assert.equal(describeStep(read(1), "Schedule").summary, "After Schedule");
  assert.equal(describeStep(read(1), undefined, "Reward").summary, "Before Reward");
  assert.equal(describeStep({event: "deck_refresh"}).summary, "Deck refresh");
  assert.equal(describeStep({screen: "new_battle_phase"}).summary, "New battle phase");
  assert.equal(describeStep({screen: "exam_ranking"}).badge, "Exam ranking");
  assert.equal(describeStep({screen: "consult"}).summary, "No action recorded");
  assert.equal(describeStep({screen: "unknown", recommendation: {action: "wait_result"}}).summary, "Wait result");
  assert.equal(describeStep({screen: "unknown", planned_tap: {reason: "Awaiting details"}}).summary, "Awaiting details");
  assert.equal(describeStep({screen: "unknown", wait_kind: "post-produce reveal/transition"}).summary, "Results transition");
});
