# Wave 53A: Fix W11 `おでかけ` `P < min_clean` `眠気` Trap (and W8 `相談` Reserve CRN Ablation)

## 1. Goal

Address two whole-produce scheduling leaks identified in the Wave 52C audit across Sense `Agitato`, Logic 好印象 `白線`, and Logic やる気 `Ume`:

1. **Slice A (`POLICY[WEEK-09]` — `おでかけ` `P < min_clean` `眠気` trap):** Derive `min_clean_outing_cost` dynamically from `ProduceMaster::events.suggestions` for the week's `event_phase` (zero hardcoded week numbers or costs) and penalize `"outing"` when `p_points < min_clean_outing_cost` forces a trouble-granting (`granted_card_id` → `眠気`) option, flipping W11 from forced `change+眠気` to `活動支給` (`+180 P` + free drink + free card).
2. **Slice B (`POLICY[WEEK-06]` — W8 `相談` pre-`特別指導` reserve):** Test reserving next-week `special_guidance` P-points (`master.consult.customize`) inside `recommend_week_action` `"consult"` to see whether flipping empty-handed W8 `相談` visits to `休む` improves evaluation.

## 2. Commit SHA

See [docs/waves/README.md](README.md) (`t3/fix-outing-nemuke-consult`, local commit).

## 3. Key Changes

- **`crates/gk-produce/src/pick.rs`:**
  - Added `min_clean_outing_cost(master, week, idol_plan) -> Option<i32>`, which inspects `master.week_schedule(week)?.event_phase` and `master.events.suggestions` (`kind == "activity"`, matching phase & idol plan with all-plan fallback) and returns the minimum `p_point_cost` of a non-trouble (`granted_card_id == ""`) option only when a cheaper trouble-granting option exists (`80 P` in `produce_hajime_legend.json`, zero hardcoded week numbers or costs).
  - Updated `recommend_week_action` (`POLICY[WEEK-09]`): when `!low_stamina` and `p_points < min_clean`, penalize `"outing"` by `-120.0` **only if** a non-`"rest"` alternative (`"allowance"` / `"consult"`) outscores `"rest"`. This flips healthy-HP W11 `P < 80` runs to `活動支給` while preventing moderate-HP runs (`HP 14..20/36`) from flipping to `"rest"` (which regressed `-861.2` on `Agitato` and `-245.1` on `白線` in the 20-run screen).
- **`crates/gk-produce/tests/wave9a_sim.rs`:**
  - Added `recommend_week_action_avoids_low_p_outing_trouble_trap` covering `P < 80` flip to `allowance`, `P >= 80` unpenalized `outing`, and moderate-low HP (`rest > allowance`) guard.
- **`docs/decision-policy.md`:** Updated `POLICY[WEEK-09]`.
- **Slice B dropped:** Reverted after failing the 20-run CRN screen across all 3 archetypes (see below).

## 4. Verification / CRN Results

### 20-Run Screen (`--runs 20 --deals 16 --seed 42 --workers 4`)

| Variant | `Agitato` Δ Eval ± SE | `白線` Δ Eval ± SE | `Ume` Δ Eval ± SE | Notes |
|---|---|---|---|---|
| **Slice A (ungated `-120`)** | `+95.3 ± 414.4` (`t=+0.23`) | `-12.1 ± 270.9` (`t=-0.04`) | `+383.6 ± 344.1` (`t=+1.11`) | Flips to `活動支給` gained (`+690.3` / `+344.0` / `+1,374.5`), but flips to `休む` at HP 14–20 regressed (`-861.2` / `-245.1`). |
| **Slice A2 (non-`rest` guard)** | **`+310.6 ± 358.2`** (`t=+0.87`) | **`+86.0 ± 105.6`** (`t=+0.81`) | **`+274.9 ± 213.3`** (`t=+1.29`) | **Promoted.** Positive on all 3 archetypes (`100%` Midterm pass); eliminates `おでかけ → 休む` regressions. |
| **Slice B marginal (`A2+B` vs `A2`)** | `-129.6 ± 502.2` (`t=-0.26`) | `-29.6 ± 159.9` (`t=-0.19`) | `-155.8 ± 123.4` (`t=-1.26`) | **Rejected & dropped.** Regressed all 3 archetypes (pooled `-105.0` Eval) and Midterm scores (`87.2k→79.4k`, `51.8k→50.7k`, `35.9k→34.6k`). |
| **Combined `A2+B` vs Base** | `+181.1 ± 629.6` (`t=+0.29`) | `+56.4 ± 199.8` (`t=+0.28`) | `+119.0 ± 167.1` (`t=+0.71`) | Strictly dominated by Slice A2 alone on every archetype. |

**Why Slice B failed:** At W8, W9 (`特別指導`) costs `0` stamina and W10 (Midterm) applies a free `+70%` pre-exam heal (`free_cap = 11` for `max_hp = 36`, `12` for `38`). Whenever `stamina < stamina_floor`, `recommend_week_action` already picks `休む`. Whenever `stamina >= free_cap`, W10's pre-exam heal already tops HP to `100%`, so resting at W8 adds `0` HP at Midterm, burns a limited rest (`mean_rests 0.20–0.35 → 0.90–0.95`), and forfeits the free option to inspect the W8 `相談` shelf (which buys positive-EV items/deletes beating W9 training in `13/15` `Agitato`, `6/16` `白線`, and `9/14` `Ume` visits). An empty-handed W8 `相談` skip at `HP >= free_cap` is a zero-cost call option that strictly dominates an unnecessary `休む`.

### Full 50-Run Matched CRN — Slice A2 vs Baseline (`--runs 50 --deals 16 --seed 42 --workers 4`)

| Archetype | Base Eval | A2 Eval | Δ Eval ± SE | `t`-stat | W–L–T | Mid Pass | Final Pass | Final Pt (Δ) | `>=SS+` / `>=SSS` | Final `眠気` | W11 `活動支給` | W8 Empty Skip |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Sense `Agitato` | `19,827.1` | `19,968.6` | **`+141.5 ± 161.9`** | `+0.87` | `9–8–33` | `100%→100%` | `96%→94%` | `403,091 → 416,658` (`+13,567`) | `82→84%` / `50→54%` | `1.64 → 1.30` | `18 → 35` | `7/38` (unch.) |
| Logic 好印象 `白線` | `17,621.1` | `17,638.3` | **`+17.2 ± 97.4`** | `+0.18` | `7–7–36` | `98%→98%` | `94%→94%` | `284,522 → 284,217` (`-305`) | `44→46%` / `18→18%` | `1.92 → 1.62` | `4 → 18` | `27/43` (unch.) |
| Logic やる気 `Ume` | `15,959.0` | `16,024.9` | **`+65.9 ± 92.3`** | `+0.71` | `4–4–42` | `100%→100%` | `76%→76%` | `217,951 → 220,238` (`+2,286`) | `22→24%` / `4→4%` | `1.88 → 1.72` | `2 → 10` | `16/35` (unch.) |
| **Pooled (150 runs)** | — | — | **`+74.8 ± 69.7`** | **`+1.07`** | **`20–19–111`** | **unchanged** | `88.7→88.0%` | **`+5,183`** | **`+2 pp` SS+ all 3** | **`1.81 → 1.55`** | **`24 → 63`** | **unchanged** |

### Tests & Checks
- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce`: PASS
- `python3 tools/check_policy_tags.py`: PASS (`81` policy IDs match)
- `git diff --check`: clean

## 5. Next Steps

- Investigate whether moderate-HP W11 `P < 80` runs (`HP 14..20/36`, where `rest > allowance`) benefit from a direct `allowance` preference over `outing+眠気` (bypassing `rest`) in a separate CRN wave, since W13 clean `おでかけ` (+60% HP) can recover HP after W12 lesson.
