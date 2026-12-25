# Wave 47A — Sense (`Agitato`) Heuristic Bug Fixes & Trigger/`PctKind` Valuation (CRN Validation)

1. **Goal**
   Implement and CRN-validate the Wave 46B Sense (`Agitato`) heuristic fixes plus the Wave 46A missing trigger / `PctKind` valuation arms in `crates/gk-exam/src/search.rs`:
   1. `PctKind::ScoreBoost` / `ScoreDown` exact `turn_over && !entry.fresh` expiry (matching `engine.rs:3168`) for both `bsum` and `sb_per`/`sd_per`.
   2. `RepeatEntry` (`s.repeat`) exact expiry, `plays_left`, `n * uses`, and active-window `best_m` (matching `engine.rs:3179`).
   3. Late-game `low` HP penalty taper (`future_turns.min(4) / 4.0`, zero on final turn) and `scale` cap (`min(2.5)`).
   4. `絶好調 × 集中` (`perfect_good * (1 + 0.04 * focus)`) coupling (screened vs isolated fixes in 16-deal Final Exam CRN).
   5. Wave 46A `eval_triggers_val` arms for `Effect::ExtraPlay` and `Effect::Draw`.
   6. Wave 46A `value_timed` arms for `PctKind::Gain(Resource::Good)`, `PctKind::Add(res)`, `PctKind::BoostFocus`, and `PctKind::BoostGood`.

2. **Commit SHA**
   **Reverted (Promotion Gate: Logic `白線` H2 regression & `produce_tests` failure) — docs-only commit** on branch `t3/agitato-heuristic-fixes` (baseline `HEAD 1f655742`). Code changes were cleanly reverted (`git checkout -- crates/gk-exam/src/search.rs`).

3. **Fast 16-Deal Final Exam CRN Screen (`1798085910.config.json`, Pure Heuristic, `r=128`, `workers=4`, `seed=100..115`)**

| Variant | Description | Mean Final Pt | SD | Paired Δ vs Base ± SE | t | W–L–T |
|---|---|---|---|---|---|---|
| **Baseline (`HEAD`)** | Current `value_timed` | `542,223.1` | `152,036.7` | — | — | — |
| **Variant A (`1+2+3+5+6`)** | Expiry + `RepeatNext` + `low` taper/cap + trigger `ExtraPlay`/`Draw` + Sense `PctKind` | **`605,926.3`** | `212,184.7` | **`+63,703.2 ± 60,825.1`** | `+1.05` | `11W–5L–0T` |
| **Variant B (`1+2+3+4+5+6`)** | Variant A + `perfect_good * (1 + 0.04 * focus)` | `576,127.6` | `191,195.1` | `+33,904.6 ± 44,354.9` | `+0.76` | `12W–4L–0T` |

Variant A cleanly beat Variant B (`+63.7k` vs `+33.9k` Pt; multiplying the already-tuned `perfect_good = 1.5` by `1 + 0.04 * focus ≈ 2.5–3.0×` over-weighted `perfect_good`), so **Variant A** was promoted to full 50-run `produce_sim` CRN.

4. **Matched 50-Run `produce_sim` CRN Results (`--runs 50 --deals 16 --seed 42 --workers 4 --rules-dir server/gk/exam/rules`)**

| Idol / Arm | Policy | Mean Eval | p50 / p90 | Paired Δ vs Base Heur ± SE | t | W–L–T | Mid #1% | Final #1% | Mean Final Pt | `>=SS+` | `>=SSS` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **`Agitato` A0** · Base (`HEAD`) | Pure Heur | `19,202.7` | `19,027 / 21,750` | — | — | — | `98%` | `38%` (`19/50`) | `359,456` | `78%` | `38%` |
| **`Agitato` A0** · **Wave 47A (Var A)** | Pure Heur | **`19,552.9`** | **`20,383 / 22,219`** | **`+350.2 ± 346.9`** | `+1.01` | `23W–27L–0T` | `98%` | **`52%`** (`26/50`) | **`375,715`** | `76%` | **`52%`** |
| **`Agitato` A0** · Ref (`HEAD`, Wave 45A/46A) | `q_v2.npz` | `19,827.1` | — | `+624.4` vs Base Heur | — | — | `96%` | — | `403,091` | `82%` | `50%` |
| **`白線` H2** · Base (`HEAD`) | Pure Heur | `17,597.8` | `17,236 / 20,876` | — | — | — | `98%` | — | `275,307` | `42%` | `18%` |
| **`白線` H2** · **Wave 47A (Var A)** | Pure Heur | `17,251.9` | `17,368 / 19,638` | **`-346.0 ± 328.7`** | `-1.05` | `21W–29L–0T` | `94%` | — | `270,680` | `44%` | **`8%`** |

### Root-Cause Diagnostics

1. **Strong Positive Signal on Sense (`Agitato`) Pure Heuristic:**
   - Mean Eval rose **`+350.2 ± 346.9`** (`19,202.7 → 19,552.9`), median **`p50` surged `+1,356`** (`19,027 → 20,383`), `p90` rose **`+469`** (`21,750 → 22,219`), **`>=SSS` jumped `+14%`** (`38% → 52%`, surpassing `q_v2.npz`'s `50%`!), Final #1 jumped `38% → 52%`, mean stats rose `+75` (`5,049 → 5,124`), and rests dropped `0.46 → 0.36`.
   - `最高傑作` draft rate more than doubled (`10/50 → 23/50`): on the `n=15` seeds that gained `最高傑作`, mean Eval jumped **`+1,268.7`**; on the `n=8` seeds where both drafted it, mean Eval rose **`+195.8`**.
   - Remaining `-274.2` Eval gap vs `q_v2.npz` (`19,827.1`): `2` extra Final Exam failures (`final_rank = 6`, `>=SS+ 78% → 76%`), and `なりきりデビル` drafts stayed flat (`27/50 → 26/50` vs `q_v2.npz`'s `39/50`), indicating `PctKind::Add(Resource::Good)` weight (`w.good * 0.45`) was still under-priced.

2. **Why Wave 47A Failed the Promotion Gate (Two Concrete Blockers):**
   - **Logic (`白線` H2) regression (`-346.0 ± 328.7`, `t=-1.05`, `>=SSS 18% → 8%`, `p90 -1,238`):**
     - Even excluding the 1 Midterm fail (`seed=78`, `-11,432` Eval), `白線` H2 regressed `-119.7` Eval (`n=49`).
     - Because `w.low`, `w.boost`, and `w.perfect_good` are all `0.0` on Logic, the regression came specifically from applying the new un-scoped `eval_triggers_val` (`Effect::ExtraPlay`/`Effect::Draw`) and `PctKind::Add` arms to Logic decks — distorting Logic `好印象` drafting toward `やる気は満点+` (`4 → 11`, `+7`) and `おまもりミラクル+` (`6 → 12`, `+6`) at the expense of `私がスター+` (`23 → 17`, `-6`) and `手拍子` (`13 → 9`, `-4`).
   - **`gk-produce` test regression (`rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection`):**
     - All `111` `gk-exam` tests (including 3 new Wave 47A unit tests) and `22/23` `produce_tests` passed, but `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection` failed: deleting `無自覚チャーム` scored `63.60 (+2.31 ± 3.07)` vs `思考の基本` `61.53 (+0.24 ± 3.05)` because `eval_delayed_val` (`search.rs:1508`) still omits `Effect::ExtraPlay` on `無自覚チャーム`'s delayed turn-next `[draw 2, extra_play]`.

5. **Verification / Checks**
   - `git checkout -- crates/gk-exam/src/search.rs` — reverted production code cleanly.
   - `python3 tools/check_policy_tags.py` — passed (`80 policy IDs match the decision policy`).
   - `git diff --check` — clean.

6. **Next Steps (Wave 47B)**
   - **Isolate Logic vs Sense cleanly** (zero hardcoded card/idol names): keep `eval_triggers_val` `ExtraPlay`/`Draw` and `PctKind::Add` gated or calibrated via `PlanWeights` so Logic (`白線` H2) stays **bit-exact `0.0` delta** (or strictly positive), and add `Effect::ExtraPlay` to `eval_delayed_val` (`search.rs:1508`) so delayed extra-play cards (e.g. `無自覚チャーム`) are valued symmetrically with triggers and pass `rank_deletes_uses_raw_crn_eval_without_hardcoded_delete_protection`.
   - **Investigate `なりきりデビル` (`PctKind::Add(Resource::Good)`) scaling** and the 2 `Agitato` Final Exam `rank=6` tail drops to close the remaining `-274` Eval gap to `q_v2.npz` (`19,827.1`) at `2×` speed.
