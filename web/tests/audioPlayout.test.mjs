import assert from "node:assert/strict";
import test from "node:test";
import { AudioPlayout } from "../src/lib/audioPlayout.ts";

const schedule = (clock, now) => clock.schedule(now, 0.02, 48000);

function contiguous(previous, slot) {
  assert.ok(slot);
  if (previous) {
    assert.equal(slot.start, previous.end);
    assert.equal(slot.cancelFade, previous.end - previous.fade);
  }
  assert.ok(Math.abs(slot.rate - 1) < 0.005);
  assert.ok(Math.abs((slot.end - slot.start) * slot.rate - 0.02) < 1e-10);
}

test("prebuffers even at context time zero and survives 240 ms bursts intact", () => {
  const clock = new AudioPlayout();
  let last;
  for (let i = 0; i < 3000; i++) {
    const now = Math.floor(i / 12) * 0.24;
    const slot = schedule(clock, now);
    contiguous(last, slot);
    if (!i) assert.equal(slot.start, 0.28);
    last = slot;
  }
  assert.equal(clock.dropped, 0);
  assert.equal(clock.underruns, 0);
});

test("one long gap widens the target, leaves the old fade and resumes contiguously", () => {
  const clock = new AudioPlayout();
  for (let i = 0; i < 50; i++) schedule(clock, i * 0.02);
  const restart = schedule(clock, 1.4);
  assert.equal(clock.underruns, 1);
  assert.equal(clock.target, 0.32);
  assert.equal(restart.cancelFade, 0);
  assert.equal(restart.start, 1.56);
  let last = restart;
  for (let i = 1; i < 3000; i++) {
    const slot = schedule(clock, 1.4 + i * 0.02);
    contiguous(last, slot);
    last = slot;
  }
  assert.equal(clock.underruns, 1);
  assert.equal(clock.target, 0.26);
  assert.equal(clock.dropped, 0);
});

test("a delayed burst after a refill does not get buffered twice and cut", () => {
  const clock = new AudioPlayout();
  let last;
  for (let i = 0; i < 200; i++) {
    const now = i >= 50 && i < 70 ? 1.38 : i * 0.02;
    const slot = schedule(clock, now);
    if (i === 50) assert.equal(slot.cancelFade, 0);
    else contiguous(last, slot);
    last = slot;
  }
  assert.equal(clock.underruns, 1);
  assert.equal(clock.dropped, 0);
});

test("a frozen clock bounds backlog and recovers with one fade at the cut", () => {
  const clock = new AudioPlayout();
  for (let i = 0; i < 200; i++) schedule(clock, 0);
  assert.ok(clock.dropped > 0);
  assert.ok(clock.next <= 0.6);
  assert.equal(schedule(clock, 0.1), null);
  const restart = schedule(clock, 0.36);
  assert.equal(restart.cancelFade, 0);
  contiguous(restart, schedule(clock, 0.38));
  clock.interrupt();
  assert.equal(schedule(clock, 0.4).cancelFade, 0);
});

test("clock skew in either direction stays bounded with no cuts", () => {
  for (const interval of [0.01996, 0.02004]) {
    const clock = new AudioPlayout();
    let last;
    for (let i = 0; i < 30000; i++) {
      const now = interval * i;
      const slot = schedule(clock, now);
      contiguous(last, slot);
      assert.ok(slot.start - now > 0.18 && slot.start - now < 0.36);
      last = slot;
    }
    assert.equal(clock.underruns, 0);
    assert.equal(clock.dropped, 0);
  }
});

test("repeated stalls cannot make the target grow indefinitely", () => {
  const clock = new AudioPlayout();
  for (let i = 0; i < 100; i++) {
    const slot = schedule(clock, i);
    assert.ok(slot.start - i < 0.401);
    assert.equal(slot.cancelFade, 0);
  }
  assert.equal(clock.target, 0.4);
});
