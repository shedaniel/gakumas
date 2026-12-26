# Wave 55C: Final-Exam-Aware Evaluation for Pre-Midterm Permanent Deck Edits (`W9 特別指導` & `W5/W8 rank_deletes`)

## 1. Goal

Address pre-Midterm permanent deck-edit leaks identified in the Wave 52C whole-produce audit across Sense `Agitato`, Logic 好印象 `白線`, and Logic やる気 `Ume`, where all W1–W9 decisions optimized 100% for 8-turn Midterm (`98%–100%` pass) and 0% for 12-turn Final (`>85%` of Eval variance):

1. **Slice A (`W9 特別指導` Final-aware):** Evaluate pre-Midterm `special_guidance` customizations against the 12-turn Final stage spec (`eval_stage_spec_for(week, "final")`) gated on Midterm pass safety (`pass_rate >= 0.85` against worst-case `rank_threshold` rival).
2. **Slice B / B2 (`W5/W8 rank_deletes` Final-aware + `remove_basic` awareness):** Evaluate pre-Midterm paid `相談` deletions (`POLICY[WEEK-11]`) against 12-turn Final and account for the plan's expected Midterm `remove_basic` P-item (`はつぼしメダル`, `DeckRarityGe { name: "R", value: 21 }`) derived dynamically from `removal_rewards` + `shop_forecast::removal_threshold` (zero hardcoded card/idol/item/week names).

## 2. Commit SHA

See [docs/waves/README.md](README.md) (`t3/final-aware-pre-midterm-edits`, local commit).

## 3. Key Changes

- **`crates/gk-produce/src/sim.rs`:**
  - Refactored `eval_stage_spec(&self, week)` into `eval_stage_spec_for(&self, week, exam_kind)` deriving `turns`, `gimmicks`, `weights`, and `curve` from `ProduceMaster::exam_spec(exam_kind, ...)` (using `self.max_stamina.max(15)` when evaluating `"final"` on `week < midterm_wk`).
  - In `shop_stock` (`POLICY[WEEK-11]`): on pre-Midterm (`week < midterm_wk`, `!legacy_mechanics`) `相談` visits:
    - Derive `expected_remove_threshold` dynamically from `removal_rewards(&self.env.items, &self.info.plan)` via `crate::shop_forecast::removal_threshold`.
    - Prune `基本` cards from paid deletion when `expected_remove_threshold.is_some()` (exiled for free at Final once `R+ >= thresh`).
    - Protect `R+` (`shop_forecast::rare`) cards from paid deletion while `r_plus < thresh` (preventing both wasted `100–125 P` spend and premature `R+` erosion that threatens `remove_basic` activation — and preventing the fallback regression observed in Slice B v1 where banning `基本` alone doubled Agitato non-basic deletions `19 → 41`).
    - Evaluate any remaining pre-Midterm paid `rank_deletes` against `eval_stage_spec_for(week, "final")`, rescaling `(delta_vs_base, se)` by `(mid_base_mean / final_base_mean).min(1.0)` (reusing the shop iteration's existing Midterm baseline row at zero extra rollouts).
  - Added unit tests `pre_midterm_eval_stage_spec_for_final_uses_master_final_turns_and_max_hp` and `pre_midterm_consult_protects_basics_and_rares_below_expected_remove_basic_threshold`.
- **`crates/gk-produce/src/campaign.rs`:** Unchanged (Slice A reverted & dropped after failing CRN on `白線`).
- **`docs/decision-policy.md`:** Updated `POLICY[WEEK-11]`.

## 4. Verification / CRN Results

### 20-Run Ablation Screen (`--runs 20 --deals 16 --seed 42 --workers 4`)

| Variant | `Agitato` Δ Eval ± SE | `白線` Δ Eval ± SE | `Ume` Δ Eval ± SE | Pooled (n=60) Δ Eval ± SE | Notes |
|---|---:|---:|---:|---:|---|
| **Slice A (W9 Final-aware)** | `+660.3 ± 542.5` (`t=+1.22`) | **`-501.4 ± 257.6`** (`t=-1.95`, Fin `19→17`) | `+329.1 ± 476.9` (`t=+0.69`) | `+162.7 ± 259.2` (`t=+0.63`) | **Dropped.** Regressed `白線` (`5W–9L`, Final `-2` passes) on incomplete W9 decks lacking post-Midterm `好印象` finishers. |
| **Slice B v1 (Final `rank_deletes` + `基本` prune)** | `+163.4 ± 417.2` (`t=+0.39`) | `-81.8 ± 271.2` (`11W–5L`, Fin `19→20`) | `+864.1 ± 476.4` (`t=+1.81`) | `+315.2 ± 231.7` (`t=+1.36`) | Strong on 50-run Logic (`白線 +299.0`, `Ume +831.5`), but 50-run `Agitato` regressed `-325.3` because banning `基本` redirected deletes onto 41 non-basic `R+` cards (`-418.3` mean on those 34 seeds). |
| **Combined A + B v1** | `+354.8 ± 594.7` (`t=+0.60`, Fin `20→19`) | **`-674.0 ± 497.1`** (`t=-1.36`, `>=SSS 4→0`) | `+374.8 ± 566.5` (`t=+0.66`) | `+18.5 ± 320.9` (`t=+0.06`) | **Dropped.** Strictly dominated by Slice B / B2. |
| **Slice B2 (B v1 + `R+ < thresh` protection)** | **`+1,086.8 ± 669.9`** (`t=+1.62`, `>=SSS 40→60%`) | `-734.4 ± 451.6` (`9W–11L`, Fin `19→19`) | **`+482.9 ± 449.7`** (`t=+1.07`, Fin `17→19`) | `+278.4 ± 318.6` (`t=+0.87`, `ΔFinPt +20,606`) | **Promoted to 50-run CRN.** Eliminated all `61` pre-Midterm deletes and lifted `Agitato` Final Pt by `+74,719`. |

### Full 50-Run Matched CRN — Slice B2 vs Baseline (`--runs 50 --deals 16 --seed 42 --workers 4`)

| Archetype | Base Eval | B2 Eval | Δ Eval ± SE | `t`-stat | W–L–T | Mid Pass | Final Pass | Final Pt (Δ) | `>=SS+` / `>=SSS` / `>=SSS+` | Pre-Mid Del | Wall Time |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Sense `Agitato` | `19,996.4` | `20,555.4` | **`+559.1 ± 370.9`** | `+1.51` | `24–21–5` | `100%→100%` (`50/50`) | `100%→100%` (`50/50`) | `421,194 → 457,876` (`+36,681`) | `80→90%` / `54→66%` / `4→2%` | `50 (31 bas) → 0` | `627s → 545s` |
| Logic 好印象 `白線` | `17,638.3` | `17,686.8` | **`+48.6 ± 320.6`** | `+0.15` | `24–23–3` | **`98%→100%`** (`49→50`) | **`94%→96%`** (`47→48`) | `284,217 → 282,338` (`-1,879`) | `46→46%` / `18→14%` / `0→0%` | `48 (32 bas) → 0` | `537s → 422s` |
| Logic やる気 `Ume` | `16,024.9` | `16,863.1` | **`+838.3 ± 349.3`** | **`+2.40`** | `27–18–5` | `100%→100%` (`50/50`) | **`76%→90%`** (`38→45`) | `220,238 → 256,991` (`+36,753`) | `24→30%` / `4→8%` / `0→0%` | `52 (31 bas) → 0` | `483s → 363s` |
| **Pooled (150 runs)** | — | — | **`+482.0 ± 201.1`** | **`+2.40`** | **`75–62–13`** | **`99.3%→100.0%`** | **`90.0%→95.3%`** | **`+23,852`** | **`+5.3 pp` SS+ / `+4.0 pp` SSS** | **`150 → 0`** | **`-19%`** |

### Tests & Checks
- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce`: PASS
- `python3 tools/check_policy_tags.py`: PASS
- `git diff --check`: clean

## 5. Next Steps

- Re-test a mature-deck-blended Final-aware W9 `特別指導` (Slice A with `mature_blend_weight` / finisher proxies on incomplete W9 decks) in a future wave, since raw W9 Final-spec rollouts gained `+660.3` on `Agitato` and `+329.1` on `Ume` but lacked post-Midterm `好印象` finishers on `白線`.
- Audit pre-Midterm paid `upgrade` of `基本` cards (`upgrade:タイミングの基本+(-100P)` / `upgrade:盛り上げの基本+(-100P)`) in `shop_stock` under `expected_remove_threshold` in a separate CRN wave.
