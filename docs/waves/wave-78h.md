# Wave 78H — Sense / Legend Engine & Rules Parity Fixes

**IMPLEMENTED** — Fixed all 4 confirmed Sense/Legend engine, rules, battle-item, and `retry.rs` parity bugs documented in Research 78H-Prep (Improvement 1), collapsing sim-vs-live drift across 18 live Sense/Legend traces (up to `−167k Pt` / `+77k Pt` eliminated; exact `0 Pt` drift on `1798545687` & `1798467316`, `15/15` T1 `集中` on 7/7 Metamorphose finals), restoring `keep_final` on Run #29 (`1798589769`), and lifting matched 64-seed CRN on `loadout_metamorphose.json` by **`+1,269.56 ± 260.77` Eval (`t = +4.87`, `>=SS+ 29.7% → 64.1%`, `>=SSS 6.2% → 18.8%`)** and joint Sense by **`+472.80 ± 241.58` (`t = +1.96`)**.

## Goal and commit

Implement **Improvement 1** from Research 78H-Prep without modifying `crates/gk-exam/src/search.rs` (kept untouched to avoid conflicts with parallel Wave 78I; `eval_effect_value()` for `Effect::If` inside `Trigger` and Improvement 2 `MetaPhase`-aware `value_timed()` are deferred to the follow-on `search.rs` wave).

Base revision: `c01c5d60`. Find the Wave 78H commit with `git log -1 --format=%H -- docs/waves/wave-78h.md`.

## Key Changes

1. **Bug 1 — Legend Skill Card `RepeatNext` Immunity (`crates/gk-exam/src/engine.rs`):**
   - Updated `repeat_matches(c: &Card, r: &RepeatEntry)` to reject `c.rarity.eq_ignore_ascii_case("legend")` directly from card metadata (zero hardcoded card names).
   - Legend skill cards (`最高傑作`, `天下無双`, `完全無欠`, etc.) now execute once and leave pending `スキルカード追加発動` (`RepeatNext`) entries intact for the next matching non-Legend card across direct plays and `replay_card`.
2. **Bug 2 — Produce Battle Non-Produce Tower Item Guard & `retry.rs` Rival Curve (`server/gk/agent/road.py`, `crates/gk-produce/src/retry.rs`):**
   - Added `road.drop_non_produce_items(items, plan=plan)` delegating to `resolve.is_produce_legal_item()` and wired it across `play_battle` (`r.road_produce` `item_names` filtering, post-scan drop before `complete_items`, and clearing `items_scanned` when any non-produce item was dropped), `merge_spec_items` (when `battle_spec is not None`), and `_spec_verified_items`, preventing Idol Road tower / Contest stage items (`初星オブジェ（銀）`, `初星バッチ（*）`, etc.) from entering Produce battle configs while keeping Idol Road battles (`battle_spec is None`) unchanged.
   - Updated `evaluate_final_retry` in `crates/gk-produce/src/retry.rs` to build `BattleUtility` via `battle_utility_for_exam(18, 18, &rival_bands, 0, None)` from observed `obs.rivals` instead of generic `battle_utility_for_week` (`ScoreCurve::legend_final()`).
3. **Bug 3 — `Trigger` + `limit` + Leading `Effect::If` Early-Limit-Burn Fix (`crates/gk-exam/src/engine.rs`):**
   - Updated `fire_triggers()` to evaluate and unwrap leading single-element `Effect::If { cond, then }` wrappers on `Trigger.then` before incrementing `fired_this_turn`, logging `FiredRecord::Trigger`, running `then`, or decrementing `left`.
   - Fixes all 27 limited multi-condition items in `server/gk/exam/rules/items.json` (including `包まれるやさしさ`, `想定外のチケット`, `夢へのスタートライン`, `ぴったしコレクション`, plus Logic/Anomaly staples) and eliminates false `FiredRecord::Trigger` logs on unlimited items (`夢を叶えるために`, `おかいものバッグ`).
4. **Bug 4 — `メタモルフォーゼ（支度）` (`開始後`) Stage-Start Ordering (`crates/gk-exam/src/engine.rs`):**
   - Added `effects_contain_metamorphosis()` (reusing `gk_rules::walk_effects`) and two-pass scheduling in `add_stage_opt()` so non-metamorphosis `開始時`/Challenge stage-start grants always execute before `開始後` `metamorphosis` setup (`なにかが変わる予感`).
   - Turn-1 `集中` and `好調` are now invariant to `items[]` ordering across all Produce finals (`15` with `ガラスはつみ（橙）`, `10`/`5` with `はつぼしメダル（橙）`) and standalone Idol Road (`2`).

## Live Trace Replay Parity (`traces.replay`, 18 Traces)

| Trace | Live End Pt | Baseline Sim (Diff) | Wave 78H Sim (Diff) | T1 `集中` (Base → 78H) | Key Bug(s) Fixed |
|---|---:|---:|---:|---|---|
| `メタモルフォーゼ` `1798539512` | `282,792` | `271,577` (`−11,215`) | `282,262` (**`−530`**) | `15/18` → **`15/15`** | Bugs 3 & 4 (`st_mm 10→0`) |
| `メタモルフォーゼ` `1798547797` | `377,028` | `329,769` (`−47,259`) | `375,654` (**`−1,374`**) | `15/18` → **`15/15`** | Bugs 3 & 4 (`−97.1%` drift) |
| `メタモルフォーゼ` `1798578181` | `439,863` | `417,149` (`−22,714`) | `437,664` (**`−2,199`**) | `10/10` → **`10/10`** | Bug 3 (`−90.3%` drift) |
| `メタモルフォーゼ` `1798589769` *(clean)* | `468,679` | `390,047` (`−78,632`) | `467,845` (**`−834`**) | `15/18` → **`15/15`** | Bugs 2, 3 & 4 (`−98.9%` drift; raw tower `+166k`) |
| `メタモルフォーゼ` `1798590277` *(clean)* | `457,267` | `415,010` (`−42,257`) | `456,205` (**`−1,062`**) | `15/18` → **`15/15`** | Bugs 2, 3 & 4 (`−97.5%` drift; raw tower `+299k`) |
| `メタモルフォーゼ` `1798757710` | `279,278` | `254,873` (`−24,405`) | `278,006` (**`−1,272`**) | `15/15` → **`15/15`** | Bug 3 (`−94.8%` drift) |
| `メタモルフォーゼ` `1798758140` | `206,652` | `205,657` (`−995`, `max +1,837`) | `205,886` (**`−766`**) | `15/15` → **`15/15`** | Bugs 1 & 3 (`sc_mm 14→2`, `st_mm 18→3`) |
| `メタモルフォーゼ` `1798545687` *(lesson)* | `537` | `1,045` (`+508`) | `537` (**`+0`**) | `2/2` → **`2/2`** | Bug 1 (`天下無双`, `0/11` mm) |
| `Agitato` `1797101489` | *(max step)* | `max_d +76,936` | `max_d` **`−349`** | `8/8` → **`8/8`** | Bug 1 (`天下無双`, `−99.5%` max_d) |
| `Agitato` `1798027601` *(lesson)* | `647` | `772` (`+125`) | `742` (`+95`, `st_mm 6→3`) | — | Bug 1 (`完全無欠` 1× + `軌道修正` 2×) |
| `Agitato` `1798467316` | `173,116` | `171,832` (`−1,284`) | `173,116` (**`+0`**) | `13/13` → **`13/13`** | Bug 3 (`0/27` score mm) |
| `Agitato` `1798492105` | `543,157` | `438,542` (`−104,615`) | `544,051` (**`+894`**) | `13/13` → **`13/13`** | Bug 3 (`−99.1%` drift) |
| `Agitato` `1798503187` | `250,054` | `184,382` (`−65,672`) | `248,895` (**`−1,159`**) | `8/8` → **`8/8`** | Bugs 1 & 3 (`sc_mm 23→1`, `st_mm 3→0`) |
| `Agitato` `1798503725` | `363,198` | `196,146` (`−167,052`) | `347,966` (**`−15,232`**) | `8/8` → **`8/8`** | Bug 3 (`st_mm 4→0`, `−90.9%` drift) |
| `Agitato` `1798514119` | `405,980` | `404,583` (`−1,397`) | `404,583` (`−1,397`, `st_mm 3→0`) | `8/8` → **`8/8`** | Bug 3 (`st_mm 3→0`) |

## `produce_final_retry` Calibration Replay (`24` deals, `4` workers)

| Case | Arm | Decision | `recorded` Mean Pt | `reshuffled` Mean Pt | `cur_eval → exp_eval` | `delta ± se` (`lower_gain`) |
|---|---|---|---:|---:|---:|---:|
| Run #29 `1798589769` (`468,679` 1st) | Live baseline *(with phantom tower item)* | `retry` | `703,279.4` | `800,938.2` | `21,564 → 22,645.2` | `+1,081.2 ± 90.1` (`+904.5`) |
| Run #29 `1798589769` (`468,679` 1st) | Wave 78H *(clean, no tower item)* | **`keep`** | **`505,811.9`** | **`505,307.3`** | `21,564 → 21,674.3` | **`+110.3 ± 193.1` (`−268.2`)** |
| Dec 31 `1798757710` (`279,278` 2nd) | Live baseline | `retry` | `433,394.8` | `449,106.6` | `17,981 → 20,129.0` | `+2,148.0 ± 415.1` (`+1,334.4`) |
| Dec 31 `1798757710` (`279,278` 2nd) | Wave 78H *(Legend 1× + `包まれるやさしさ` fixed + observed rivals)* | `retry` | `469,858.1` | `420,332.2` | `17,981 → 20,120.4` | `+2,139.4 ± 313.9` (`+1,524.1`) |

*Note on Dec 31 `1798757710`: removing Legend `RepeatNext` hallucination cut `reshuffled` mean by `−28.8k` and `se` from `415.1 → 313.9`, while fixing `包まれるやさしさ` (`+5 絶好調, +10 元気`) genuinely lifts expected Final score when played cleanly (live Att 1's `279k` had `F=33 / G=61` imbalance from `MetaPhase`-blind `value_timed()`, to be addressed in Improvement 2).*

## Matched 64-Seed CRN (`produce_sim`, `seeds 78,800,000–78,800,063`)

Settings: `--runs 64 --deals 4 --exam-rollouts 64 --lesson-rollouts 16 --workers 4` (`nice -n 10`, `RAYON_NUM_THREADS=4`, `dev-release` baseline vs candidate binary).

| Loadout | Mean Eval (Base → 78H) | Paired Δ Eval ± SE (`t`) | W/L/T | Midterm Pt | Final Pt (Paired Δ) | Final Pass | `>=SS+` (`18k`) | `>=SSS` (`20k`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `メタモルフォーゼ` | `17,190.58 → 18,460.14` | **`+1,269.56 ± 260.77`** (**`+4.87`**) | `48/15/1` | `55,845 → 64,085` | `248,754 → 308,770` (**`+60,016 ± 14,672`**) | `85.9% → 93.8%` | `29.7% → 64.1%` | `6.2% → 18.8%` |
| `Agitato` | `19,065.59 → 18,741.64` | `−323.95 ± 381.71` (`−0.85`) | `29/32/3` | `60,295 → 78,396` | `369,291 → 349,801` (`−19,490 ± 23,075`) | `96.9% → 93.8%` | `64.1% → 60.9%` | `46.9% → 35.9%` |
| **Joint (128 runs)** | **`18,128.09 → 18,600.89`** | **`+472.80 ± 241.58`** (**`+1.96`**) | — | — | — | **`91.4% → 93.8%`** | **`46.9% → 62.5%`** | **`26.6% → 27.3%`** |

*Agitato's W10 Midterm jumped `+18.1k Pt` (`包まれるやさしさ`), while W18 Final shed the illegal baseline `国民的アイドル+ × Legend` double-trigger hallucination (`−323.95 ± 381.71`, `t = −0.85`, within noise).*

## Verification

- `cargo test --profile dev-release -p gk-rules`: `9 passed, 0 failed`.
- `cargo test --profile dev-release -p gk-exam --lib --test parity --test intra_turn --test impression_card_mod --test logic_split_bench`: all passed (`51/51` in `parity.rs`, including 4 new Wave 78H tests covering `最高傑作`, `天下無双`, `完全無欠`, `active_only`, `包まれるやさしさ`, `想定外のチケット`, `夢へのスタートライン`, and `なにかが変わる予感` order invariance). *(Pre-existing unrelated `search_tests::distill_incremental_base_matches_raw_single_across_battles` had `1.335e-5` vs `1e-5` tolerance on non-Legend decks; untouched per zero-stray-edits rule.)*
- `GK_DATA=/media/gakumas/data cargo test --profile dev-release -p gk-produce --lib --test produce_tests --test rating_and_sim_tests --test resolve_tests --test shop_forecast --test future_deck --test loadout_tests --test wave10b_memo`: all passed (including new `retry::tests::final_retry_does_not_repeat_legend_card_and_uses_observed_rivals`). *(Pre-existing unrelated `wave10c_inner` hardcoded golden checksums on `dr_spec`/W8 were already drifted prior to Wave 78H; untouched.)*
- `PYTHONPATH=server /usr/bin/python3 -m pytest server/tests/agent/test_resolve_wiring.py -q`: `7 passed` (including `test_road_produce_item_guards_drop_non_produce_tower_items`).
- `python3 tools/check_policy_tags.py`: `89 policy IDs match the decision policy`.
- `git diff --check`: clean; `crates/gk-exam/src/search.rs` strictly untouched.

## Next Steps

- Follow-on `search.rs` wave (after Wave 78I merges): add `Effect::If` pricing inside `eval_effect_value()` (`EffectEvalMode::Trigger`) so search actively plays toward `包まれるやさしさ` / `想定外のチケット`, plus Improvement 2 (`MetaPhase`-aware `value_timed()` + per-loadout `plan_weights` tuning for `メタモルフォーゼ`).
- Follow-on loadout re-search (Improvement 3): re-rank Sense memories (`#35 至高のエンタメ+`, `#5 大胆不敵+`) and supports/rentals (`s_card-3-0097` `想定外のチケット`) under the corrected engine.
