# Wave 75B · Deck scan cadence and Produce timing

**Goal** Recover the time lost to routine full inventory retries and identify the waits between Produce decisions. Resolve the introducing commit SHA with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75b.md`.

## Inventory

Wave 66A-1 increased the desktop first pass from 12 to 18 wheel notches. At the nominal 40 pixels per notch that advances roughly 720 pixels, more than the usable list height. A title can pass between captures. `join_pages` can merge overlapping rows but cannot recover unseen titles. Shared effect text can hide a gap from the text-overlap check, so the observed count is decisive.

The original analysis reported 62 retries in 66 setups. The eight-campaign window has 64 saved `$GK_DATA/road/traces/*-produce-*.config.json` files with filename timestamps between 1798630329 and 1798695038. In `deck_read.passes`, 60 first passes undercounted (985 pages combined), 55 had a draw-pile mismatch and just one set `scroll_gap`. The six-notch retries completed 59 of those 60. These traces cannot isolate step size from settle duration or establish the outcome of the two missing setups.

Desktop now starts at the successful retry cadence of six notches and 0.45 s. Android keeps its existing cadence. Exact tab and four-zone agreement still stops a scan early. The existing tracked multiset shortcut can avoid redundant work without marking missing evidence complete. Otherwise an incomplete read gets one clean rewind and retry. The best single pass wins. P-item and status scans are independent.

## Offline timing comparison

Run `python3 tools/run_timings.py --since 20261230-143608` on the December 31 archive through final ID prefix `20261231-045206`. The eight completed campaigns span 59 segments and 529.28 active minutes. The original tool has no literal `other` field. Its two broad categories account for 29.4% here, so the reported 26% cannot be matched exactly.

| Original total | New breakdown in minutes |
| --- | --- |
| Wait 77.97 | Loading 41.56, in-produce transition 19.59, dialogue skip 6.55, post-loading 5.21, post-action 2.21, unknown screen 1.60, overlay 1.19, post-produce reveal 0.06 |
| Scene 77.52 | Reward 18.67, schedule 14.02, event 12.49, reward transition 6.37, offer change 3.54, battle entry 3.32, consult 3.21, card pick 2.99, event effects 2.71, shop transition 2.45, smaller categories 7.75 |

The summary prints every category. JSON includes the partitions and one wait duration per planned dialogue skip. The original totals for all six categories, active and wall time matched across all 52 completed campaigns. The logs cannot separate OCR, tap settle and lift verification within an interval.

## Dialogue diagnosis for Wave 75D

Among 91 dialogue skips, time to the next logged event had median 1.11 s and inclusive p90 1.60 s. Consecutive wait intervals after a skip had median 2.31 s, p90 11.51 s and maximum 17.34 s. The reported 96 s p90 did not reproduce. Time to the next planned tap can include whole battles. For example, segment `20261230-170405` step 8 reached battle handoff at +11.9 s, logged the next transition at +204.0 s and reached the next planned tap at +214.6 s.

In `server/gk/agent/produce.py` at base `4786aa46`, lines 13975–13996 plan the skip. Lines 21691–21702 timestamp the decision before the tap. Lines 18164–18165 and 22629–22653 set the 0.12 s settle and post-skip flag. The optional frame gate has a 0.80 s budget. Lines 21940–22008 classify subsequent transitions and 22083–22090 gate each poll (1.8 s or 2.5 s for stillness, constants at 17161–17172). Lines 22106–22119 record battle handoff before play. No isolated long sleep was found. Keep polling unchanged. For Wave 75D, measure frame gating, scene acquisition and solver duration separately before tuning them.

## Verification and next steps

- Focused pytest on `test_run_timings`, `test_road_battle_latency`, `test_speed`, `test_pile_scan`, `test_pile_modes`, `test_inventory_reentry`, `test_battle_speed` and the Android scroll test in `test_road` passed 82 tests. Four inventory image cases lacked saved fixtures.
- Including all of `test_road.py` gave 230 passed, four skipped and 20 failures. The same 20 tests failed on the unmodified base, including stale `fake_wait_ready` mocks rejecting `expect_end`.
- Policy tags and whitespace checks passed. No live interaction. Compare retries, verified coverage and elapsed setup time in the next authorized run before claiming time savings.
