# Replaying Lilja’s second campaign

The [18-week check](../docs/setup.md#check-all-18-agitato-receipts) follows the [recorded decisions](agitato-second-review.md#weekly-record). It takes the choices and battle results as inputs. It checks what the simulator awards, spends and carries forward. It cannot estimate how often those choices win.

**The deck and spending match.** The replay reaches the five measured openings with 11, 15, 17, 19 and 20 qualifying cards out of 17, 21, 23, 25 and 26. One 始まりの合図+ counts once. There is no free decline on the simulated class, supplies or lesson pages. The separate removal control was limited. We still lack a confirmed outing page and a complete record of removal costs and replacements.

The shop used 380 P. Training used 190 P on two cards, leaving 80 P. Three edits affected one of two 楽観的+ copies and a fourth affected 存在感+. The other 楽観的+ keeps its original effect. The old simulation could buy only two edits and changed every matching copy. The historical comparison carries the actual cost through that week because the old model cannot represent the receipt.

**The five direct lesson awards total 2,577 stats**, six fewer than the previous calculation. The current estimate keeps the leftover raw points on the trained subject and rounds each grown stat down. W7 uses an inferred 246 and W14 assumes the cap of 550. The records do not prove a Perfect at W14. All five week-to-week changes from W12 through W16 agree with the reconciled record, including the two drink bonuses from shopping. W11 Dance and the W13 closing stats use adjacent readings.

| Lesson | Previous Vo / Da / Vi | Revised Vo / Da / Vi |
|---|---|---|
| W4 Visual SP | 65 / 67 / 165 | 64 / 66 / 165 |
| W7 Dance | 61 / 172 / 61 | 61 / 172 / 61 |
| W12 Visual SP | 83 / 85 / 307 | 82 / 84 / 306 |
| W14 Visual SP | 106 / 109 / 437 | 106 / 109 / 436 |
| W16 Dance | 127 / 611 / 127 | 127 / 611 / 127 |

## Which bonuses are still uncertain?

Without guesses about the dates of support events, the replay reaches **1,418 / 1,360 / 1,806** at final entry, short by 70 / 30 / 90. Applying the six second support events once each in a separate calculation gives **1,488 / 1,390 / 1,896**, exactly the recorded total. The earlier calculation on the same receipts lands four points high. The match is evidence for the total contribution. It cannot identify which events fired, their order, or how often they should occur in other campaigns.

W3 Visual runs 32 high. Two early +16 bonuses count cards that grant 絶好調 toward a 好調 requirement. Excluding those two effects in an isolated check reproduces the W3 reading, leaves 30 Visual unexplained at W4, and gives the same total by W7. The simulator still uses its broader classification pending confirmation. Missing event dates, uncertain opening upgrades and grouped checkpoints make a unique reconstruction impossible. No scores or simulated decisions were adjusted to fit these gaps.

### Reusing card definitions

The simulator now prepares the card library once and shares it across battles until a change such as training requires new definitions. Each battle still plays out independently with the same search budget. The [offline comparison](../docs/setup.md#compare-campaign-card-pool-reuse) checks the complete campaign record, including exam results and weekly decisions.

A separate offline replay can now try each legal move at one simulated battle decision and show how each campaign ends. It reuses the same hidden deal. That answers what would have happened in that particular simulation. It cannot tell us which move is best across unknown deals in a live game.

### Comparing choices through the final exam

Workers take the next available choice and seed as soon as they finish. Each result goes back into its original slot, so a faster worker cannot change the order of paired grades. Within a seed, choices that reach the same campaign state and random streams can share the remaining run. Identical battle and deck evaluations can also share results, including which drinks remain. The simulator discards this work after the seed finishes.

The [offline check](../docs/setup.md#verify-terminal-comparisons-against-wave-4) compares the winner, ranking, pass counts and every grade against saved runs through Week 18 with 128 exam rollouts.

Across the Wave 4 samples, all 256 venue grades and 672 shop grades matched. At 12 workers the W8 shop took 843 seconds versus 1,059 recorded, using 6,624 versus 9,575 CPU seconds. The W17 venue took 125 and 94 seconds in two runs versus 119 recorded. Both runs used more CPU time than the original (877 and 855 versus 755 seconds). Host load varied and the originals ran under a profiler, so the venue timings do not establish a consistent speedup. One worker reproduced the same venue results.

Follow-up simulator caching and scheduling polish replaced string-formatted cache keys with compact typed keys, moved pool compilation outside the pool mutex, checked the battle cache before preparing card pools, added an RAII scope guard for per-seed memos, cached converging campaign tails at week boundaries (`memo.weeks`), and deduplicated provably identical choices before running campaigns (such as W17 `save` and `rest`/HP-capped events, duplicate contiguous untrained card deletions, and trigger-free self-drink replacements). Callers can also opt into paired sequential racing (`race_choices: true`) to drop clearly dominated choices early after 8+ paired seeds while protecting baseline choice 0 and the top two contenders, or pass a trained `produce_value.json` model (`value_model_path`) to attach unbiased control-variate mean and SE diagnostics without altering raw grades.

In the quiet idle-box Wave 7B verification at 12 workers with the integrated Wave 5 + Wave 6 build, all **2,368** grades across all three Wave 4 benchmarks matched with **0 mismatches** in default lossless mode, and `--race-choices` selected the exact same winner on all three:

| Benchmark (12 workers) | Wave 4 Baseline Wall / CPU | Wave 7B Lossless Wall / CPU (Speedup) | Wave 7B `--race-choices` Wall / CPU (Speedup, Seeds) |
|---|---|---|---|
| `w17_venue.json` (4 choices × 64 seeds) | 119.50s / 754.90s | 77.47s / 672.73s (1.54× / 1.12×, 0/256 mismatches) | 87.84s / 610.23s (1.36× / 1.24×, 256/256 seeds) |
| `w8_shop.json` (21 choices × 32 seeds) | 1,059.31s / 9,574.56s | 571.83s / 5,089.40s (1.85× / 1.88×, 0/672 mismatches) | 330.58s / 2,724.78s (3.20× / 3.51×, 348/672 seeds) |
| `w17_shop.json` (45 choices × 32 seeds) | 740.43s / 6,193.27s | 478.48s / 4,186.56s (1.55× / 1.48×, 0/1,440 mismatches) | 386.62s / 3,189.28s (1.92× / 1.94×, 1,076/1,440 seeds) |

#### Toggleable effort tiers (`lossless` / `high` / `balanced` / `fast`)

For faster multi-choice comparisons without sacrificing reproducibility, `sim::terminal::Request` accepts an optional `effort` tier (default `"lossless"`, toggleable in the desktop agent via `GK_TERMINAL_EFFORT`). Non-lossless tiers combine Stage-1 common-random-number (CRN) proxy screening (powered by a 0-rollout greedy `q_v2` battle mode when `exam_rollouts == 0`), scaled Stage-2 battle rollouts and inner-picker deal counts, paired sequential racing with barrier skipping when no elimination can fire, and leader early-stopping once the top choice statistically dominates every remaining contender including baseline `0`. Setting `effort = "lossless"` disables every approximation and preserves exact Wave 4 bit-for-bit grades (`0` mismatches).

Wave 8B measurements at 12 workers against the Wave 4 baselines (measured under shared host load ~12–19; CPU speedups reflect exact compute reduction independent of host load, and `true_ev_regret` is `baseline_best_mean - tier_pick_true_mean` in exact Wave 4 評価値 points):

| Benchmark (12 workers) | `high` Wall / CPU (Speedup, Regret) | `balanced` Wall / CPU (Speedup, Regret) | `fast` Wall / CPU (Speedup, Regret) |
|---|---|---|---|
| `w17_venue.json` (119.5s / 754.9s) | 76.38s / 688.9s (1.56× / 1.10×, **0.0 pts**, match) | 11.63–13.91s / 91.7–93.4s (**8.6–10.3×** / 8.1–8.2×, **0.0 pts**, match) | 5.85s / 47.2s (**20.4×** / 16.0×, 314.7 pts) |
| `w8_shop.json` (1,059.3s / 9,574.6s) | 298.91s / 2,632.9s (**3.54×** / 3.64×, **0.0 pts**, match) | 80.60–96.76s / 553.0–559.9s (**10.9–13.1×** / 17.1–17.3×, **0.0 pts**, match) | 31.68s / 240.5s (**33.4×** / 39.8×, **0.0 pts**, match) |
| `w17_shop.json` (740.4s / 6,193.3s) | 225.41s / 1,692.1s (**3.28×** / 3.66×, **0.0 pts**, match) | 41.89–71.80s / 332.2–346.9s (**10.3–17.7×** / 17.9–18.6×, **10.3 pts**) | 26.26s / 182.8s (**28.2×** / 33.9×, 474.7 pts) |

Quiet idle-box **combined Wave 8 (`8A + 8B` on `main`, ThinLTO)** measurements at 12 workers across all four effort tiers (zero competing jobs):

| Benchmark (12 workers) | `lossless` Wall / CPU (Speedup, 0 mismatches) | `high` Wall / CPU (Speedup, Regret) | `balanced` Wall / CPU (Speedup, Regret) | `fast` Wall / CPU (Speedup, Regret) |
|---|---|---|---|---|
| `w17_venue.json` (119.50s / 754.90s) | 59.32s / 534.02s (**2.01×** / 1.41×, 0/256) | 67.63s / 549.33s (1.77× / 1.37×, **0.00 pts**, match) | 9.37s / 70.32s (**12.75×** / **10.73×**, **0.00 pts**, match) | 5.05s / 37.67s (**23.67×** / 20.04×, 314.72 pts) |
| `w8_shop.json` (1,059.31s / 9,574.56s) | 468.60s / 4,075.44s (**2.26×** / **2.35×**, 0/672) | 242.39s / 2,099.72s (**4.37×** / **4.56×**, **0.00 pts**, match) | 57.63s / 436.13s (**18.38×** / **21.95×**, **0.00 pts**, match) | 27.07s / 200.38s (**39.13×** / 47.78×, **0.00 pts**, match) |
| `w17_shop.json` (740.43s / 6,193.27s) | 362.88s / 3,308.14s (**2.04×** / 1.87×, 0/1,440) | 147.51s / 1,299.77s (**5.02×** / **4.76×**, **0.00 pts**, match) | 29.82s / 260.62s (**24.83×** / **23.76×**, **10.31 pts**) | 17.77s / 148.52s (**41.66×** / 41.70×, 474.66 pts) |

On the saved Week 17 `550 P` shop snapshot (`tools/exam/w17_multibuy.py`), sequential multi-step evaluation until `Save` wins spends **502 / 550 P** across `Delete 眠気` (`125 P`), `Upgrade スリリング+` (`100 P`), and three drink slot replacements ending at `アイスコーヒ一` / `初星ホエイプロテイン` / `パワフル漢方ドリンク` (while skipping all 3 shop skill cards), raising W18 expected `評価値` from `19,999.75` to **`22,073.97`** (`+2,074.22`, `32/32` pass).
