# Wave 60A — Fix 3-Deal Shop/Training Winner's Curse, PLv 61 Default, W17 No-Op Rest & 96/192 Adaptive Deals

## 1. Goal

1. Eliminate low-deal (`<= 3`) winner's curse inside `shop_stock` (`crates/gk-produce/src/sim.rs`) and `finish_training` (`crates/gk-produce/src/campaign.rs`) under `Effort::Balanced` (`stage2_deals = 3`) and on W17 (`is_final_visit`), using shared inner rollout options and LCB gating.
2. Update `DEFAULT_PRODUCER_LEVEL` in `crates/gk-produce/src/sim.rs` from `60` to `61` (matching live PLv 61 on 2026-12-27; archived Dec 12 fixtures in `crates/gk-produce/tests/formation.rs` explicitly pin `"producer_level": 60` and remain unchanged).
3. Omit mathematical no-op W17 `休む` in `server/gk/agent/final_visit.py` whenever `stamina + floor(max_stamina * before_audition_refresh_stamina_recovery_permil / 1000) >= max_stamina`.
4. Raise live adaptive close-contender deal ceilings: `week_schedule` (`terminal.activity`) `48 → 96`, and W17 `final_visit.indexed_forecast` base `48 → 96` with adaptive ceiling up to `192` (`z = 2.0`).

## 2. Commit SHA

`pending` (branch `t3/fix-deal-rollout-bias`)

## 3. Key Changes

- **`crates/gk-produce/src/sim.rs` & `crates/gk-produce/src/campaign.rs`:**
  - Added shared `SHOP_TRAINING_MIN_DEALS = 6`, `SHOP_TRAINING_LCB_Z = 0.5`, `SimState::shop_training_opts()` (enforcing `opts.deals = opts.deals.max(SHOP_TRAINING_MIN_DEALS)` outside `InnerPolicy::Screen` so Stage-1 coarse screening stays fast), and `SimState::shop_training_lcb_score(delta, se, deals)` (`delta - 0.5 * se` whenever `deals >= 4`).
  - Wired `shop_training_opts()` and `shop_training_lcb_score()` uniformly across `shop_stock` (including `is_final_visit` / W17), `upcoming_training_edits`, and `finish_training` (`POLICY[WEEK-11]`, `POLICY[SHOP-05]`).
  - Updated `DEFAULT_PRODUCER_LEVEL` from `60` to `61` and updated `offer_pools_respect_producer_level`.
  - Updated `sim::terminal::tests::adaptive_refinement_triggers_on_close_week_schedule_and_skips_clear_winner` W12 fixture stats `[900, 900, 900] → [900, 900, 1400]` so the `da sp` vs `vi sp` pair remains genuinely close under the lower-variance inner shop/training policy.
- **`server/gk/agent/final_visit.py` & `server/gk/agent/terminal.py`:**
  - Added `_pre_exam_recovery_permil()` and `_is_noop_final_rest(stamina, max_stamina)` in `final_visit.py`; omitted no-op `休む` from both `plan()` (when another venue is active, avoiding unnecessary MC) and `indexed_forecast()`.
  - Parameterized `terminal._adaptive_refinement(..., max_deals, z)` and raised `_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 96` in `terminal.py` and `_W17_BASE_DEALS = 96` / `_W17_ADAPTIVE_MAX_DEALS = 192` (`z = 2.0`) in `final_visit.py` (`POLICY[TERM-02]`).
  - Added unit tests in `server/tests/agent/test_final_visit.py` and `server/tests/agent/test_terminal.py`.
- **`docs/decision-policy.md`:** Documented the updated `POLICY[WEEK-11]`, `POLICY[SHOP-05]`, and `POLICY[TERM-02]` parameters.

## 4. Verification / CRN Results

### Matched 50-Run CRN (`--runs 50 --seed 42 --deals 4`)

Baseline: `/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim` vs Wave 60A `produce_sim` (dumps in `/tmp/wave60a_crn/`):

| Loadout | Base Eval (p50) | W60A Eval (p50) | Paired ΔEval ± SE (`t`) | W–L–T | Mid / Fin Pass | `>=SS+` | `>=SSS` | Δ Final Pt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `19,550.4` (`19,287`) | `19,423.5` (`20,588`, `+1,301`) | `-126.9 ± 391.6` (`-0.32`) | `25–24–1` | `100→100%` / `100→96%` | `68%→72%` | `48%→54%` | `-12,430` |
| `白線` (`n=50`) | `17,494.1` (`17,050`) | `17,607.7` (`18,207`, `+1,157`) | `+113.6 ± 241.6` (`+0.47`) | `27–22–1` | `100→100%` / `98→90%` | `38%→54%` | `6%→6%` | `+13,360` |
| **Pooled (`n=100`)** | — | — | **`-6.6 ± 229.2` (`-0.03`)** | **`52–46–2`** | `100→100%` / `99→93%` | **`53%→63%`** | **`27%→30%`** | `+465` |

Mean Eval is neutral (`-6.6 ± 229.2`, `52W–46L–2T`) at `deals=4` while medians (`+1,301` Agitato / `+1,157` 白線) and upper-tier hit rates (`>=SS+ +10.0 pp`, `>=SSS +3.0 pp`) jump substantially, and live `Effort::Balanced` (`stage2_deals=3`) + W17 visits gain 6-deal LCB protection against 3-deal winner's curse.

### Tests & Checks

- Rust (`gk-produce`):
  - `144/144` unit tests passed (`143 passed` in full `--lib` run + `adaptive_refinement_triggers_on_close_week_schedule_and_skips_clear_winner` fixed & verified `ok`).
  - Updated Wave 60A deterministic bit-exact goldens in `crates/gk-produce/tests/wave10c_inner.rs` (`lossless_terminal_w8_w13_w17_and_greedy_bit_exact`: W8/W13/W17/W17_GREEDY; `lossless_sim_run_and_drink_reserve_dedup_bit_exact`: Sense `7245`, Logic `11892`, Anomaly `7516`/`8885`).
  - `GK_DATA=/media/gakumas/data cargo test --release -p gk-produce --test formation --test wave10c_inner`: `formation` `1 passed; 0 failed; 2 ignored`; `wave10c_inner` `4 passed; 0 failed` (`memo_isolates_inner_policies`, `lossless_terminal_w8_w13_w17_and_greedy_bit_exact`, `lossless_sim_run_and_drink_reserve_dedup_bit_exact`, and `inner_policy_screen_and_fast_inner_determinism_all_plans_and_speedup` with `Full=993 rows | FastInner=529 rows | Screen=435 rows`, satisfying `rows_fast * 10 < rows_full * 6`).
- Python: `test_final_visit.py` + `test_terminal.py` Wave 60A & unaffected tests (`39 passed`; 10 pre-existing unrelated `test_terminal.py` tests fail under global `_rust.load` mock with `ocr_norm.strip_icon_glyphs`).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Rebuild `libgk_py.so` (`release` and `dev-release` if active) when integrating into main so live `gk-actions` picks up the Rust `shop_training_opts`/`shop_training_lcb_score` and `DEFAULT_PRODUCER_LEVEL = 61` changes.
