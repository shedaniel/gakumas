# Wave 76K — Verify extreme weekly stat readings

## Goal and commit

Keep an OCR digit error from changing the schedule ranking. Find the commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76k.md`.

## Evidence

Run `20261231-231434-初-legend-藤田ことね_世界一可愛い私_` recorded these normalized boxes as `[x, y, width, height]`.

- W15 step 576, scene 1066, has icon `608` at `[0.2093, 0.1865, 0.15, 0.1052]` and text `+200` at `[0.213, 0.1427, 0.1333, 0.0302]`. Step 579, scene 1069, shows icon `808` at `[0.2093, 0.1719, 0.1519, 0.1052]` after the class.
- W16 steps 598–601 held on an incomplete HUD with tracked stats 608 / 1259 / 1681. Step 602 ranked Dance with 1808 / 1259 / 1681. The recorder marked steps 598–604 `omitted_scene` (`sensitive_or_unclassified`), including sequence 5675 at step 602. Neither a raw W16 stat token nor its image survives. The exact glyph and the first four raw readings remain unknown.
- W17 step 625, scene 1151, shows icon `926` at `[0.2278, 0.4583, 0.15, 0.1052]`. Tracked Vo returned to 926.

## Cause and fix

Injecting `1808` into the saved `808` ring reproduced the error. Rust accepts four digits under the cap in the correct column. Python previously reread only absent or lower values. Five agreeing reads could promote a repeated error above +950, exactly matching the timing at step 602.

[Weekly stat verification](../architecture.md#verified-growth-in-weekly-planning) now keeps such readings pending. The controller can recover an extra leading or trailing digit from the aligned stat column when at least three crops form a strict majority. It never guesses the shorter value from the jump. The heuristic planner also excludes unresolved values. Verified reward totals retain their separate update path.

A first version blocked the [Wave 72P](wave-72p.md) resume because a timer had already reduced Vi from 1589 to 10. Recovery to 1613 now requires the previous week's last tracked value to corroborate the drop and five agreeing reads. The original saved resume passes again.

## Offline verification

The [audit and isolated checks](../setup.md) cover 22 December 31 runs and 256 saved schedule scenes. Only step 602 committed a jump above 950. In `000427`, scenes 000, 004 and 009 read Dance 1689 over 689. The first icon box was `[0.4278, 0.4583, 0.15, 0.1052]`. In `004249`, scenes 257 and 259 read Vocal 1903 over 190. Local OCR recovered all five. Injecting `1926` into scene 1151 also recovered 926 from the saved JPEG.

The 16-file run on the first implementation had 1,407 passes, one skip and 14 failures. All 13 failures outside Wave 72P reproduced on the unmodified base `cb74be6a` (12 Produce cases and one campaign restore case). The saved Wave 72P failure led to the recovery change above. The final focused run passed all 665 cases selected across Produce, OCR noise, stat tracking, growth and weekly forecasts, including Wave 72P. All 19 new cases also passed with an empty data directory. All 89 policy IDs matched.

## Next step

Check the next naturally recorded extreme jump against the archived HUD. If the recorder omits that scene, keep the omission explicit. No live input, service changes or scoring policy changes were made.
