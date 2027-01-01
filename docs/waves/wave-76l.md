# Wave 76L — Produce stat cap mistaken for yen

## Goal and commit

Keep genuine prices blocked while recognizing a slash misread under a Produce stat. Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76l.md`.

## Incident

Run `20270101-004030` logged a passive reward wait at step 231, then a `guard_blocked` event. The run log records the matched text. Evidence event 2026 (step 232, W6, `scene-432.jpg`) supplies the box. Rust's `matches_price_re` correctly flagged the raw text `￥3000` as `real_money` / `price_jpy` at normalized xywh `[0.663, 0.2729, 0.1185, 0.0219]` under Vi 571. This was a class-end P-item animation. The later W7 schedule read `石3000` under Vi 635 and already passed the guard.

## Changes

The desktop adapter shares the carousel's checks for a single yen read, explicit detector evidence and absence of purchase or dialog cues. Only a passive full-width yen token with a supported cap can become a slash in the guard copy. Both neighboring caps must match. Rust must recognize a class-end P-item reward or a weekly schedule, read stamina and P points, and independently identify all three values immediately above the aligned denominators. The original scene, tap label and Rust price rules remain unchanged.

## Offline verification

- Replayed the archived scene with saved run state. The planner returned `wait_reward_transition` with no planned tap. Across 248 archived scenes, only event 2026 changed danger categories among scenes containing yen.
- Replayed the later paused W7 schedule and a copy with only `石3000` changed to `￥3000`. ProduceGuard and the Rust account guard authorized each of the three detected lesson targets. These checks establish eligibility only. No lesson was selected.
- The [saved scenes](../../server/tests/agent/fixtures/pauses/scenes.json) reproduce both reads without a live account. The [Produce account guard suites](../setup.md#7-check-it-works) passed 219 tests, including misplaced, ambiguous and formatted prices, shop and confirmation cues, and overlays. All 89 policy IDs matched.

## Next step

Review before integration. Keep unfamiliar layouts blocked pending new evidence. No input, service restart or push was performed.
