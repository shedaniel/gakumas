# Wave 76N — Reconcile the exam dial across shield checks

## Goal and commit

Keep a verified extra play available through a status check and block action on unresolved observations. Find the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76n.md`.

## W18 final evidence

Kotone Garakuta run `20270101-010957-初-legend-auto` stopped at step 338 on 2027-01-01 at 10:59:49 JST. Trace `produce-final-1798768397` ends with 成長痛+ on T14. Its snapshot has turn 14 of 15, one play left and `turn_over=false`. The trace's scheduled count had stayed at one since T12. The recorded physical dial showed three on T13 and two on T14.

The pre-panel HUD (event 7539, image 265) and both post-panel HUDs (7613 and 7615, images 266 and 267) agree on two turns, 29 HP, 78,350 points, ダンス, きらきら紙吹雪+ and 眠気. The controller clamped the first two to one for scheduling and compared that one to the raw two after the panel. There was no turn transition or dial jitter.

The narrow badge crop read 2,132 as 13 before the play and 2,261 as 26 afterward. The simulator predicted 142 from the clipped 13. Seeing 26 below 142 opened the status panel. The journal's unknown 最強パフォーマー at 10:59:46 is informational. The same empty value line appeared before the play, the T14 status comparison reported agreement and the snapshot already includes the card's stamina-cost trigger. No status name participates in the counter check.

## Changes and verification

Compare raw dials before updating the mirror. Allow a matching predicted bonus countdown at scheduled one. For uncertainty reuse the bounded read-only observer, discard stale status on a confirmed turn advance and stop before acting if recovery fails. Wide exam shield reads require agreement between both glyph thresholds. Existing clipping, plausibility and tap guards remain in force.

- [Offline replay](../setup.md#7-check-it-works) read 2,132 on HUD 263. On 264 the last digit joined the background at one threshold, so the read was withheld. HUDs 265–267 and the paused screenshot all returned 2,261 and two turns.
- Replaying the archived state and raw HUD values through the shield check preserved T14 and its extra play. The road suite passed 177 tests including counter recovery, a confirmed advance, persistent ambiguity and the 15 → 5 guard. The shield, late HUD, battle speed and exam settle suites passed another 94 tests. Policy tags matched all 89 IDs.
- No live input, service restart or snapshot rewrite. The archived mirror still has 142. Its existing spike guard can reject 2,261 when restoring that low prediction. The replay verifies recognition and counter handling, not live resume or the score.

## Next check

On the next authorized run, compare the first three- and four-digit shields with the tracked values and confirm the bonus countdown against the schedule.
