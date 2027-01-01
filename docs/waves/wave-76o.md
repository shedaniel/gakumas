# Wave 76O — Verify bonus turns and shield on exam resume

## Goal and commit

Resume the interrupted W18 final through the first legal search decision offline. Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76o.md`.

## Diagnosis

Run `20270101-010957-初-legend-auto` stopped at step 338 after 成長痛+. Resume evidence `20270101-021716-初-legend-藤田ことね_ガラクタロード_` event 6 shows two turns, 29 HP, 78,350 points and 2,261 shield. The saved popup says 現在14ターン目, 3位以上で最終試験突破, one later ダンス turn, and 866%, 1850%, 1503%. `exam_resume.identify` required current plus remaining minus one to equal the 12-turn master schedule. The observed total was 15, exactly the simulator's extended length. Trace 1798768397 held its scheduled dial at one from T12.

The next error was silent. Historical clipped shields, including 13 instead of 2,132 on T14, left 142 in the snapshot. With 135 motivation the ordinary spike guard accepts at most 526. It would keep 142 and underprice a shield-based play. A status read alone does not repair that scalar.

## Changes and verification

Require a linked unfinished trace, matching stage, rank, criteria, schedule, playable snapshot and agreeing HUDs. Replay all 30 actions from the opening with historical shield OCR removed. Replay independently produced 2,261. Restore the full snapshot and apply only that corroborated shield correction in memory. Preserve normal spike checks, strict inventory eligibility and input guards.

- The [offline replay](../setup.md#7-check-it-works) used the original schedule pages, current battle pointer, evidence, trace and state, plus local OCR of `/tmp/live_paused7.jpg`. It restored five triggers, T14/15 and one play. Search selected legal きらきら紙吹雪+ over 眠気 and SKIP. The second paused frame independently read the same shield and dial.
- The original opening scan stopped at its page limit. Live recovery still requires a new scan. The offline tool supplies snapshot zones and saved customization records, leaves the status panel unavailable and stops before input. No live game, service, trace or checkpoint was changed.
- Road and shield suites passed 204 tests. Negative cases include wrong exam, stage, criteria, corrupt state and repeated clipped 26. All 89 policy IDs matched.
- Additional checkpoint, exam resume and road resume suites had 59 passes and four failures also reproduced on base `e6e3b1b2`. Three archived scan tests stub `wait_ready` without `allow_empty`. One older replay expects a missing `gain_impression` buff.

## Next check

On authorized live recovery confirm the fresh pile scan, status panel and first decision against the replay. No live score is claimed.
