# Wave 76J — Late lesson turns and the Final drink reserve

## Goal and commit

Check whether paying out pending score before comparing a turn-ending play with a drink improves whole campaigns. The base is `cb74be6af75f78000c3a3b990cf16b2d60e51eb2`. Find the report commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76j.md`.

## Incident and candidate

The [offline replay](../setup.md#compare-late-lesson-rollouts-offline) uses 世界一可愛い私 W14 trace `1798761668`, its config snapshot, the recorded hands and earlier plays, and HUD and status sync. It checks the actual bag and pre-play score, HP, 好印象 and plays remaining. T7 includes the recorded T6 spend. These are two independent decision tests.

The forecast priced each 厳選初星ティー at 292.049 Eval in the Final. A drink leaves the current turn in the heuristic projection. A card or SKIP that ends the turn removed it before its triggers and 好印象 scored. On the last turn this could make a successful play look like a failed lesson.

The candidate reuses the unified lesson drink window (up to three turns left, below PERFECT) for a nonterminal turn-ending candidate with a held drink. It runs `close_turn` on a copy using a clone of the rollout RNG. If play continues, the projection includes the newly advanced turn without dealing its hand or firing start effects. The winning action retains its original state so the rollout resolves the real end once. The one-step heuristic, depth-two leaves and heuristic steps of the leaf policy share this evaluation. No changes to bag valuation, legal actions, root search or race elimination.

| Pre-play decision | Score / 好印象 | Tea choices out of 64, base → candidate | Mean best hold minus best drink, Eval |
|---|---:|---:|---:|
| T6 | 136 / 36 | 16 → 0 | +41.340 → +122.587 |
| T7 | 232 / 51 | 64 → 0 | −7.774 → +299.569 |

Default heuristic race, 32 rollouts and one worker, direct Rust seeds 0–63. The first row illustrates how a positive average can hide costly choices on particular seeds. New [battle trace rows](../architecture.md) retain unrounded objective values and sample counts by rank, including identical drink names. This supports direct comparisons even when both displayed means round to the same score.

## Held-out campaign design

Baseline and candidate use fresh release builds, Legend with the saved loadouts, heuristic battles, recommended Challenge items, 8 forecast deals, 16 lesson rollouts and 256 exam rollouts. A separate 世界一可愛い私 timing pilot on seed 76,099,900 used 8.37 CPU seconds at 256 and 8.27 at 64. The main experiment uses seeds 76,100,000–76,100,063 on every arm. Each batch has four workers at nice 10. Base runs first on the first and third loadouts. The joint SE uses the 64 per-seed averages across the four loadouts.

SS+ means at least 18,000 Eval. Final pass requires rank 1–3 and no failed week. PERFECT counts score at or above the actual cap among attempted lessons. Retained value is a forecast in Eval at Final entry, zero when no Final or no drinks. Reprice the opening bag with the baseline Rust `drink_reserve` on eight coupled deals, using each exam's deck, HP, multipliers and schedule, master gimmicks and fully triggered recommended Challenge items. The dump lacks individual training edits, item effects and exact Challenge counters, so this is a standardized estimate. It includes replacements and shop purchases after lessons. It cannot isolate the impact of saving one particular drink.

The Legend master had SHA-256 prefix `d04216b53e5758e7`. The four loadout prefixes in table order were `441f918649c850a9`, `289478d9067fdb46`, `138e08095c8c7f94` and `5ecfb8253ae3fcdf`. All 509 simulated Final entries had the fully triggered 2.25 rival multiplier.

## Results and verdict

**REJECTED.** Joint Eval rose by less than one paired SE. The point estimate for retained Final value fell, missing the requirement that both metrics hold or improve. No individual Eval loss exceeds two paired SE. Neither the average gain nor the loss in retained value is conclusive. The Rust change and its dependent test were removed. The trace fields and offline comparison tool remain.

All arrows run from base to candidate. SS+ and Final denominators are 64 per loadout and 256 overall.

| Loadout | Mean Eval | Paired Δ Eval ± SE | SS+ | Final pass | PERFECT |
|---|---:|---:|---:|---:|---:|
| 世界一可愛い私 | 17,302.36 → 17,055.33 | −247.03 ± 167.71 | 20 → 18 | 59 → 56 | 305/320 → 311/320 |
| 白線 | 17,900.69 → 17,953.42 | +52.73 ± 198.69 | 32 → 34 | 60 → 61 | 295/317 → 296/317 |
| ガラクタロード | 15,872.23 → 16,370.41 | +498.17 ± 362.69 | 12 → 18 | 48 → 50 | 234/320 → 252/317 |
| メタモルフォーゼ | 18,232.19 → 18,326.23 | +94.05 ± 215.28 | 34 → 36 | 58 → 58 | 313/320 → 311/320 |
| Joint | 17,326.87 → 17,426.35 | +99.48 ± 105.35 | 98 → 106 | 225 → 225 | 1147/1277 → 1170/1274 |

| Loadout | Mean retained Eval | Paired Δ retained ± SE | Wall seconds | CPU seconds |
|---|---:|---:|---:|---:|
| 世界一可愛い私 | 795.26 → 767.21 | −28.04 ± 47.78 | 732.14 → 746.23 (+1.92%) | 712.74 → 725.09 (+1.73%) |
| 白線 | 670.79 → 675.68 | +4.90 ± 48.20 | 480.49 → 1064.36 (+121.51%) | 639.90 → 751.39 (+17.42%) |
| ガラクタロード | 337.85 → 296.67 | −41.18 ± 37.66 | 276.84 → 308.13 (+11.30%) | 582.06 → 568.53 (−2.32%) |
| メタモルフォーゼ | 462.14 → 458.17 | −3.97 ± 33.77 | 348.48 → 354.58 (+1.75%) | 705.14 → 695.63 (−1.35%) |
| Joint | 566.51 → 549.44 | −17.07 ± 21.11 | 1837.95 → 2473.29 (+34.57%) | 2639.84 → 2740.63 (+3.82%) |

The 512 runs took 71.85 minutes in total. Batches shared four CPUs with low-priority tests while the live host workload varied. 白線 accounts for most of the wall difference. These times cannot establish isolated search latency. The candidate brought 679 bottles to the Final versus 665 on base. More bottles did not translate into more estimated value.

## Verification and next step

The new Rust regression failed on base. With the candidate, all ten focused lesson tests passed, including direct 好印象, a card installing a turn-end trigger, resolving the score once and an existing legal drink rescue. The [setup instructions](../setup.md#compare-late-lesson-rollouts-offline) support comparing future candidates on separate revisions. To reconstruct this rejected experiment on the base, wrap `value` at the one-step and leaf-policy comparisons and the second action in `lookahead_depth2`. Require cloneable RNGs there, including `KeyedRng`. For an eligible candidate as described above, clone the state and current post-apply RNG, call `close_turn`, clear `turn_over` only if it returns true, then call `value` on the copy. Keep all other comparisons unchanged.

- The final tree has no Rust diff. `gk-exam` had 128 passes, five ignored and one failure. The distilled incremental model differed by 1.335e−5 against a 1e−5 limit on both builds. The extra candidate test passed.
- Optimized `gk-produce` had 242 passes, eight ignored and four failures on base. Wave 10C disagreed on the saved drink estimate, W8 winner index (3 vs 1) and FastInner rows (534/835, above 60%). Wave 10D also disagreed on the W8 index. These match [Wave 75F](wave-75f.md). The candidate had 243 passes, eight ignored and three failures. Its drink mismatch was identical. Both W8 checks instead failed on grades [10355, 10360] vs [11075, 10019]. No thresholds changed.
- Python had 272 passes and one failure on both builds. The real-stage heuristic comparison differed by 1784.699 on both. All Road, training-instance and trace tests passed. All 89 policy IDs matched.

Next, compare retained value immediately after each lesson with the value at Final entry to distinguish changes in drink usage from later replacements, deck changes and failed Midterms. Use fresh matched seeds before reconsidering promotion.
