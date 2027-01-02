# Wave 78J — Hakusen (`葛城リーリヤ【白線】`) 64-Seed Loadout & Rental CRN Study

## Goal

Evaluate rental supports, owned support swaps, memory upgrades, and a full `--search-loadout` search for `葛城リーリヤ【白線】` (`i_card-kllj-3-000`, `ロジック`) on fresh CRN seeds in Rust `produce_sim` (following `tools/kotone_loadout.py` from [Wave 76B](wave-76b.md)), and recommend updating `/media/gakumas/data/produce/loadout_hakusen.json` **only** if a candidate clears the strict promotion gate (`paired Δ Eval > +1.5 × SE` with non-regressing `>=SSS` and Final pass rates over `H0`).

## Commit

The script, shared helper extraction, and report share a single local commit on branch `t3/wave-78j-hakusen-loadout-study`. Find its SHA with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78j.md`.

## Key Changes

- Extracted shared `produce_sim` CRN runner, 16-seed chunked checkpointing (`--resume`), and paired contrast helpers into [tools/loadout_crn.py](../../tools/loadout_crn.py) and refactored [tools/kotone_loadout.py](../../tools/kotone_loadout.py) to reuse it with identical CLI behavior.
- Added [tools/hakusen_loadout_study.py](../../tools/hakusen_loadout_study.py) to run the Stage 1 rental screen, Stage 2 64-seed held-out matrix (`H0`–`H7`), and promotion-gate evaluation without modifying `/media/gakumas/data/produce/loadout_hakusen.json`.
- Documented the offline replay command in [docs/setup.md](../setup.md).

## Inputs and Method

- **Simulator binary:** Clean release build of `produce_sim` at `7b2b4b9d` (`sha256: cf4bd84b47bf3bfc...`, including Wave 76T W17 training dominance and rollout budget), run politely with `nice -n 10 --workers 4`.
- **Masterdata & inventory snapshots:**
  - `/media/gakumas/data/master/produce_hajime_legend.json` (`d04216b53e5758e7`)
  - `/media/gakumas/data/inventory/supports.json` (`19a5f9d4cd1e52b3`)
  - `/media/gakumas/data/inventory/memories.json` (`c4501a68ae750118`)
  - `/media/gakumas/data/produce/loadout_hakusen.json` (`289478d9067fdb46`)
- **Inventory verification:** All tested owned supports (`s_card-3-0007`, `0025`, `0026`, `0038`, `0092`, `0017` Lv50 LB2 Da Free, `0110` Lv45 LB4 Vi Logic) and all tested memory indices (`#61 輝くキミへ+`, `#64 私がスター`, `#104 手拍子+`, `#126 私がスター`, `#139 オトメゴコロ+`, `#147 仕切り直し+`, `#159 手拍子+`) were verified owned and unique in `memories.json`, with `slot20.plan_problems == []` on every generated candidate loadout (`H0`, `H1`, `H3`–`H7`).
- **Scenarios:** 初 レジェンド with live default account bonuses, recommended Challenge items, heuristic battle policy, and `server/gk/exam/rules`.
- **SE & paired contrasts:** `SE = sample_stdev / sqrt(n)`, computed on per-seed paired `評価値` differences (`cand − base`) for contrasts; `Final pass` means `failed_week is None` and `1 <= final_rank <= 3`; `>=SS+` is `eval_score >= 18,000`; `>=SSS` is `eval_score >= 20,000`.

## Verification / CRN Results

### Stage 1 — Rental Screen (16 paired seeds `78,700,000..78,700,015`, `--deals 2 --exam-rollouts 24 --lesson-rollouts 8`)

Base `loadout_hakusen.json` varying only `--rental-support <id>:60:4`:

| Rental | Name | Mean Eval ± SE | Paired Δ vs `0100` ± SE (`t`) | W/T/L | Final Pass | `>=SS+` | `>=SSS` | Mean Vo / Da / Vi |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `0100` | 私たちも成長していくぞ！ | 16,334.1 ± 324.3 | baseline | — | 14/16 (87.5%) | 2/16 (12.5%) | 0/16 (0.0%) | 1,186 / 1,321 / 2,416 |
| `0094` | 上かッ！！ | 16,051.8 ± 375.9 | −282.2 ± 289.0 (−0.98) | 9/0/7 | 14/16 (87.5%) | 2/16 (12.5%) | 0/16 (0.0%) | 947 / 1,611 / 2,245 |
| `0112` | これがあのかぼちゃ…… | 15,858.0 ± 337.2 | −476.1 ± 320.6 (−1.48) | 8/0/8 | 12/16 (75.0%) | 2/16 (12.5%) | 0/16 (0.0%) | 989 / 1,390 / 2,516 |
| `0105` | 私を楽しませろ | 15,833.4 ± 467.4 | −500.6 ± 403.5 (−1.24) | 5/0/11 | 14/16 (87.5%) | 2/16 (12.5%) | 0/16 (0.0%) | 956 / 1,581 / 2,236 |
| `0079` | やっと見つけたぞ！ | 15,420.3 ± 418.3 | −913.8 ± 299.0 (−3.06) | 5/0/11 | 10/16 (62.5%) | 2/16 (12.5%) | 0/16 (0.0%) | 967 / 1,490 / 2,289 |

Top-2 non-incumbent rentals at the screening budget were `0094` and `0112`, promoting `R_alt = 0094` alongside incumbent `0100` (`H0`) and `0079` (`H1`) into Stage 2.

### Stage 2 — 64-Seed Held-Out CRN Matrix (seeds `78,710,000..78,710,063`, `--deals 4 --exam-rollouts 64 --lesson-rollouts 16`)

Midterm pass rate was `64/64 (100.0%)` across all 8 arms.

| Arm | Setup | Mean Eval ± SE | Paired Δ vs `H0` ± SE (`t`) | W/T/L | Final Pass (1st/2nd/3rd) | `>=SS+` | `>=SSS` | Mean Vo / Da / Vi (sum) | Mean Final Pt | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `H0` | Baseline (`0100`, `0007/0025/0026/0038/0092`, `[61,64,139,147]`) | 17,062.6 ± 187.5 | baseline | — | 58/64 (90.6%; 0/28/30) | 22/64 (34.4%) | 0/64 (0.0%) | 1,166 / 1,557 / 2,234 (4,957) | 239,799 | BASE |
| `H1` | Rental `0079` やっと見つけたぞ！ | 17,192.4 ± 216.2 | +129.8 ± 235.0 (+0.55) | 34/0/30 | 61/64 (95.3%; 4/28/29) | 20/64 (31.2%) | 4/64 (6.2%) | 1,025 / 1,569 / 2,253 (4,847) | 261,843 | FAIL |
| `H2` | Rental `0094` 上かッ！！ (`R_alt`) | 16,586.4 ± 153.9 | −476.2 ± 175.1 (−2.72) | 21/0/43 | 60/64 (93.8%; 0/17/43) | 13/64 (20.3%) | 0/64 (0.0%) | 1,012 / 1,594 / 2,257 (4,863) | 225,998 | FAIL |
| `H3` | `0079` + `0025→0017` (Lv50 LB2 Da Free) | 17,200.4 ± 226.3 | +137.8 ± 225.5 (+0.61) | 35/0/29 | 63/64 (98.4%; 4/28/31) | 24/64 (37.5%) | 4/64 (6.2%) | 1,046 / 1,654 / 2,090 (4,791) | 269,136 | FAIL |
| `H4` | `0079` + `0025→0110` (Lv45 LB4 Vi Logic) | 17,249.2 ± 220.3 | +186.6 ± 236.3 (+0.79) | 35/0/29 | 59/64 (92.2%; 5/27/27) | 22/64 (34.4%) | 5/64 (7.8%) | 1,057 / 1,582 / 2,222 (4,862) | 261,833 | FAIL |
| `H5` | `H4` + `[61,64,159,147]` (`#139→#159` 手拍子+) | 16,604.9 ± 227.0 | −457.7 ± 218.6 (−2.09) | 21/0/43 | 57/64 (89.1%; 3/21/33) | 17/64 (26.6%) | 3/64 (4.7%) | 1,009 / 1,594 / 2,189 (4,791) | 235,787 | FAIL |
| `H6` | `H4` + `[61,126,104,147]` (`#139→#104`, `#64→#126`) | 16,651.2 ± 185.7 | −411.5 ± 209.2 (−1.97) | 25/0/39 | 57/64 (89.1%; 1/22/34) | 17/64 (26.6%) | 1/64 (1.6%) | 1,038 / 1,589 / 2,184 (4,812) | 234,152 | FAIL |
| `H7` | `--search-loadout` (`0079`, own `0007/0025/0026/0038/0092`, `[15,61,64,142]`) | 16,767.1 ± 215.6 | −295.5 ± 206.1 (−1.43) | 24/0/40 | 54/64 (84.4%; 2/24/28) | 18/64 (28.1%) | 2/64 (3.1%) | 985 / 1,603 / 2,251 (4,840) | 240,347 | FAIL |

### Key Secondary Paired Contrasts (`n=64`)

| Contrast | Paired Δ Eval ± SE (`t`) | W/T/L | Interpretation |
|---|---:|---:|---|
| `H3 − H1` (`0025→0017`) | +8.0 ± 241.1 (+0.03) | 33/0/31 | Statistically flat on mean Eval; `+2` Final passes (`63/64`), `+4` `>=SS+`, `+7.3k` Final Pt |
| `H4 − H1` (`0025→0110`) | +56.8 ± 234.2 (+0.24) | 34/0/30 | Statistically flat on mean Eval; `+1` `>=SSS` (`5/64`), `−2` Final passes (`59/64`) |
| `H4 − H3` | +48.8 ± 237.8 (+0.21) | 37/0/27 | Indistinguishable within SE |
| `H5 − H4` (`#139→#159`) | −644.3 ± 237.9 (−2.71) | 23/0/41 | Decisive regression from dropping `オトメゴコロ+` (`#139`) |
| `H6 − H4` (`#139→#104, #64→#126`) | −598.1 ± 234.3 (−2.55) | 24/0/40 | Decisive regression from replacing `#139` and `#64` |
| `H7 − H1` (`[15,61,64,142]` vs `[61,64,139,147]`) | −425.3 ± 214.6 (−1.98) | 27/0/37 | Screening search (`12` seeds) overfit; dropping `#147 仕切り直し+` hurt Final pass (`61→54/64`) |

### Analysis

1. **Rental `0079` vs `0100` trades stat floor for Final Exam ceiling:** Incumbent `0100` (`私たちも成長していくぞ！`, assist) builds higher total stats (`4,957`, especially `+109`–`+141` more Vo ≈ `+230`–`+300` stat Eval), whereas `0079` (`やっと見つけたぞ！`, Da Logic) lifts mean Final Pt by `+22k`–`+29k` (`261.8k`–`269.1k` vs `239.8k`) and unlocks Final #1 (`0/64 → 4–5/64`) and `>=SSS` (`0/64 → 4–5/64`). Because `0079` gains come primarily from rare high-ceiling exam spikes and placement cliffs while sacrificing stat floor, paired SE vs `H0` is large (`225`–`236`), leaving `H1` (`+0.55 SE`), `H3` (`+0.61 SE`), and `H4` (`+0.79 SE`) well below the `+1.5 × SE` promotion gate.
2. **Low-rollout screening reversed the `0100` vs `0079` order:** On 16 seeds with `exam-rollouts=24`, `0079` trailed `0100` by `−913.8 ± 299.0` (`t = −3.06`), whereas at the advisor budget (`64` seeds, `exam-rollouts=64`), `0079` led `0100` by `+129.8` to `+186.6` and produced all 4–5 `SSS` outcomes.
3. **Incumbent memories `[61, 64, 139, 147]` strongly beat every memory alternative:** Replacing `#139 オトメゴコロ+` with `手拍子+` (`H5`/`H6`) lost `598`–`644` Eval (`t = −2.55` to `−2.71`), and the `--search-loadout` winner `H7` (`[15, 61, 64, 142]`, identical to Wave 76B's Kotone search pick) lost `−425.3 ± 214.6` (`t = −1.98`) against `H1` with the same supports and rental.
4. **Alternative rental `0094` (`上かッ！！`) is clearly rejected:** Lost `−476.2 ± 175.1` (`t = −2.72`, `21W/43L`, `>=SS+ 20.3%` vs `34.4%`).

## Recommendation & Promotion Verdict

- **Verdict: REJECTED (NO PROMOTION).** Retain `/media/gakumas/data/produce/loadout_hakusen.json` unchanged (`s_card-3-0100:60:4`, own supports `0007/0025/0026/0038/0092`, memories `[61, 64, 139, 147]`).
- No candidate arm cleared `paired Δ Eval > +1.5 × SE` over `H0` on the 64 held-out seeds (`max t = +0.79` for `H4`).
- No live game files or `/media/gakumas/data/produce/loadout_hakusen.json` were modified.

## Verification

- Ran full Stage 1 (`5 × 16 = 80` runs) and Stage 2 (`8 × 64 = 512` runs + `216`-run `--search-loadout`) via `python3 tools/hakusen_loadout_study.py target/wave-78j --workers 4 --nice 10`.
- Verified `python3 tools/hakusen_loadout_study.py target/wave-78j --report-only` reproduces all Stage 1 and Stage 2 tables identically from saved JSONL traces.
- Verified `slot20.load_winner` + `slot20.plan_problems == []` across all generated candidate loadouts (`target/wave-78j/loadouts/H{0,1,3,4,5,6,7}.json`).
- Verified `python3 -m py_compile tools/loadout_crn.py tools/kotone_loadout.py tools/hakusen_loadout_study.py`, `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Keep current `loadout_hakusen.json` (`0100` rental, `[61, 64, 139, 147]`) for live `白線` runs.
- If targeting `SSS` / Final #1 ceiling specifically rather than mean `評価値`, run a higher-N (`128`–`256` seeds) direct paired follow-up of `H0` vs `H3` (`0079` + `0017`, `98.4%` Final pass, `37.5%` `>=SS+`, `6.2%` `>=SSS`) and `H4` (`0079` + `0110`, `7.8%` `>=SSS`, top mean `+186.6 ± 236.3`) after confirming in-game LB4 Lv60 `0079` rental availability.
