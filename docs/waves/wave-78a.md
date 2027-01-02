# Wave 78A — Final Retry Sim-vs-Live Calibration & Ticket Opportunity Cost

## Goal

Diagnose and fix the root causes of `evaluate_final_retry`'s sim-vs-live optimistic overshoot (notably `+54%` to `+110%` on Sense `集中` `メタモルフォーゼ` Runs #29 and Dec 31 #1, and `-26,872 pt` / `9/13` Attempt 2 undershoot across historical live retries), align `retry.rs` with live `road.py`'s rival-aware exam curve, and implement a documented `POLICY[RETRY-01]` opportunity cost distinguishing expiring free daily retries (`本日あと1回無料`) from scarce `再挑戦チケット` retries.

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78a.md`.

## Root Causes

Auditing all **46 historical final-retry campaigns** (**41 scored Attempt 1 finals**, **13 scored live retries**, **4 ticket retries**) and all **404 live Produce battle traces** exposed three concrete root causes rather than a uniform score bias (policy-matched Dec 29–Jan 1 Attempt 1 finals without bogus items were already `0.995×` live!):

1. **Engine Bug (`crates/gk-exam/src/engine.rs` `repeat_matches`):** In 学マス, all **Legend-rarity skill cards** (`rarity == "legend"`, 28 cards including `最高傑作`, `天下無双`, `完全無欠`, `最強パフォーマー`) are **exempt from `スキルカード追加発動` (`RepeatNext`)** and never consume an active repeat charge. Verified 3/3 in live traces (`1798758140` T4 `国民的アイドル+ → 最高傑作` scored `2,933` 1× vs sim `4,770` 2× and kept `スキルカード追加発動: 1回` into T5; `1798545687` T5 `国民的アイドル+ → 天下無双` `144` vs sim `288`; `1798027601` T1 `国民的アイドル+ → 完全無欠` `0` vs sim `3`). On Dec 31 Run #1 (`20261231-213404`), this bug hit twice: `retry.rs` stacked fake double `最高傑作` triggers (`433,395 → 403,877` once fixed), and live Attempt 2 (`1798758140` T4) threw away `国民的アイドル+` onto `最高傑作` (`EV 7070` vs `5037`) expecting a fake double trigger, tanking Attempt 2 to `206,652`.
2. **Non-Produce Stage P-item Contamination (`server/gk/agent/road.py` `play_battle`):** On Run #29 (`20261229-220628`, `メタモルフォーゼ`), `road.py`'s in-battle `read_piles` snapped `初星オブジェ（銀）` (`pitem_01-0-001-0-000`, an Idol Road / Tower stage-only item with `whenever turn start, if turn=8 (max 1): multiply focus x2`) without filtering via `resolve.is_produce_legal_item`. Live focus never doubled (`68`/`76`), while `retry.rs` doubled focus on Turn 8 (`76 → 152`), inflating `sim_rec` from `467,551` (`1.00×` live `468,679`) to `703,279` (`shuf = 800,938`) and accounting for **70% (`+246,012 pt`)** of the entire 13-retry mean error.
3. **Unscaled Default `ScoreCurve` in `retry.rs` & Zero Ticket Opportunity Cost in `final_retry.py`:**
   - `retry.rs` called `battle_utility_for_week(18, 18, ...)` (generic `2.01×` unscaled default thresholds, 1st ≈ `260k`) instead of `battle_utility_for_exam(18, 18, &rival_bands, 0, None)` matching live `road.py`.
   - `final_retry.py` left `FinalObservation.opportunity_cost` unset (`0.0`) for `再挑戦チケット` retries, spending tickets on fragile rank-cliff / R6-failing decks (Run #5 `20270101-055403` `ガラクタロード` `257,681 → 182,341`, `-1,130` Eval; `20261230-145235` `Wonder Scale` R6 → R6).

## Key Changes

- **`crates/gk-exam/src/engine.rs` & `crates/gk-exam/tests/parity.rs`:**
  - Excluded Legend-rarity cards (`!c.rarity.eq_ignore_ascii_case("legend")`) from `repeat_matches`.
  - Added hermetic parity test `repeat_next_skips_legend_rarity_cards_without_consuming`.
- **`crates/gk-produce/src/retry.rs`:**
  - Extracted shared `rival_scale(obs, ranges)` (reused by both `fresh_opponents` and `exam_rival_bands`) and switched `evaluate_final_retry` to rival-aware `battle_utility_for_exam(18, 18, &rival_bands, 0, None)` matching live `road.py`.
  - Exposed `pub opportunity_cost: f64` on `RetryDecision` (and logged `, cost {:.0}` in `reason` when `> 0.0`).
  - Added hermetic unit tests `final_retry_exam_rival_bands_scales_master_and_falls_back_to_observed` and `final_retry_opportunity_cost_separates_free_and_ticket_decisions`.
- **`server/gk/agent/final_retry.py` & `server/tests/agent/test_final_retry.py`:**
  - Added `POLICY[RETRY-01]` `TICKET_OPPORTUNITY_COST = 600.0` Eval, `payment_opportunity_cost(payment)` (`0.0` for `本日あと1回無料`, `600.0` for verified `amount == 1` ticket/allowance retries), and `_with_opportunity_cost(observation, payment)` passed to `_evaluate` without mutating `ctx["observation"]` (preserving fail-closed `_ranking(fresh, ctx) == ctx["observation"]`).
  - Added hermetic pytest `test_ticket_opportunity_cost_applies_only_to_non_free_retries`.
- **`server/gk/agent/road.py` & `server/tests/agent/test_final_retry.py`:**
  - Added defense-in-depth `_filter_produce_items(items, plan=plan)` reusing `resolve.is_produce_legal_item` inside Produce (`battle_spec is not None`, never Idol Road) so non-Produce stage items cannot contaminate live battles or saved retry configs.
  - Added hermetic pytest `test_filter_produce_items_drops_stage_only_items`.
- **`docs/decision-policy.md`, `docs/architecture.md`, `about/final-exam-retry.md`, `docs/waves/README.md`, `docs/waves/wave-78a.md`:** Documented `POLICY[RETRY-01]` / `POLICY[RETRY-03]`, `RetryDecision.opportunity_cost`, rival-aware retry curve, and backtest evidence.

## Verification & Backtest Results

### 1. Sim-vs-Live Calibration (41 Scored Attempt 1 Finals & 13 Scored Live Retries)

| Cohort | Baseline (`RECORDED` live) | Baseline (`HEAD`) | **After (Wave 78A)** |
|---|---:|---:|---:|
| **All 41 Attempt 1 finals** | `1.083×` (`+11,895 pt`, RMSE `89,628`) | `1.131×` (`+26,277 pt`, RMSE `91,131`) | **`1.112×` (`+19,554 pt`, RMSE `79,810`)** |
| **Sense Attempt 1 (`n=24`)** | `1.126×` (`+19,274 pt`, RMSE `110,366`) | `1.194×` (`+40,832 pt`, RMSE `113,562`) | **`1.160×` (`+29,125 pt`, RMSE `97,908`)** |
| **Logic Attempt 1 (`n=17`)** | `1.022×` (`+1,477 pt`, RMSE `46,670`) | `1.043×` (`+5,730 pt`, RMSE `42,697`) | **`1.044×` (`+6,042 pt`, RMSE `42,764`)** |
| **`メタモルフォーゼ` (`n=5`)** | `1.149×` (`+50,220 pt`, RMSE `137,842`) | `1.155×` (`+54,385 pt`, RMSE `131,777`) | **`1.027×` (`-1,526 pt`, RMSE `72,284`)** |
| **Policy-matched Dec 29–Jan 1 (`n=14`)** | `1.023×` (`+9,936 pt`, RMSE `85,466`) | `1.031×` (`+15,209 pt`, RMSE `81,393`) | **`0.981×` (`-6,044 pt`, RMSE `47,057`)** |
| **All 13 scored live retries (vs Att 2)** | `+26,872 pt` (`Att2/sim 0.989×`, RMSE `135,707`) | `+37,565 pt` (`Att2/sim 0.928×`, RMSE `129,924`) | **`+11,224 pt` (`Att2/sim 0.966×`, RMSE `103,174`)** |

*Note:* The remaining `+32.8k` positive diff in Pre-Dec 29 Attempt 1 runs (`n=27`) reflects live `road.py` having played an older weaker distilled policy before Dec 29 while `retry.rs` evaluates today's stronger heuristic policy; on policy-matched Dec 29–Jan 1 finals (`n=14`), Wave 78A is unbiased (`0.981×`, median `0.990×`, `-42%` RMSE).

### 2. Decision Policy & `TICKET_OPPORTUNITY_COST` Sweep (13 Scored Live Retries + 4 Ticket Retries)

| Policy | 13-Retry Approved | False-Retry Rate (`ΔEval < 0`) | Net Realized Eval | Eval Saved vs Live | Missed Wins | Ticket Spends (`bad`) |
|---|---:|---:|---:|---:|---:|---:|
| Recorded live history | 13 | `6/13` (`46.2%`) | `+17,107` | `0` | `0` | `4/4` (`2` bad) |
| `HEAD` (`cost=0`) | 12 | `5/12` (`41.7%`) | `+17,790` | `+683` | `0` | `4/4` (`2` bad) |
| Wave 78A (`cost=0`) | 11 | `4/11` (`36.4%`) | `+17,904` | `+797` | `0` | `4/4` (`2` bad) |
| Wave 78A (`cost=300`) | 10 | `3/10` (`30.0%`) | `+19,034` | `+1,927` | `0` | `3/4` (`1` bad) |
| **Wave 78A (`cost=400..750`, chosen `600`)** | **10** | **`3/10` (`30.0%`)** | **`+19,034`** | **`+1,927`** | **`0`** | **`2/4` (`0` bad)** |
| Wave 78A (`cost=800`) | 9 | `3/9` (`33.3%`) | `+17,001` | `+1,927` | `+2,033` | `1/4` (`0` bad) |

- Run #29 (`20261229-220628`, `メタモルフォーゼ`): `sim_rec 703,279 → 467,551` (`1.00×` live `468,679`), `lg +905 → -676` (flips `retry=True → False`).
- Dec 31 Run #1 (`20261231-213404`, `メタモルフォーゼ`, free): `sim_rec 433,395 → 403,877` (`-29,518 pt`), and `repeat_matches` prevents the live Attempt 2 T4 `国民的アイドル+ → 最高傑作` misplay.
- Run #5 (`20270101-055403`, `ガラクタロード`, ticket): `sim_rec 291,852 → 282,007`, `lg +571 → +133` pre-cost → **`-467`** with `cost=600` (flips `retry=True → False`, saving `+1,130` Eval and 1 ticket).
- `20261230-145235` (`Wonder Scale`, R6 fail, ticket): `lg +341` pre-cost → **`-259`** with `cost=600` (saves 1 ticket on unpassable deck).
- Winning ticket rescues (`20261228-110403` `Agitato` `+6,045` Eval, `lg +2,079 → +1,479`; `20261228-215021` `Agitato` `+2,033` Eval, `lg +764 → +164`) remain approved.

### 3. Test Suites & Hygiene

- `cargo test --release -p gk-exam --test parity -- --test-threads=4`: **48 passed, 0 failed**.
- `cargo test --profile dev-release -p gk-produce --lib -- --test-threads=4`: **170 passed, 0 failed, 3 ignored** (all 6 `retry::tests` passed).
- `python3 tools/exam/build_rust.py` (release ThinLTO): built and loaded `target/release/libgk_py.so` (`1077 cards, 815 items`).
- `pytest -q server/tests/agent/test_final_retry.py server/tests/agent/test_retry_variants.py` (against rebuilt release `libgk_py.so`): **72 passed, 2 skipped, 0 failed**.
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.

## Next Steps

Parent orchestrator to run independent Critic review on `t3/wave-78a-final-retry-calibration`, merge into `main`, and deploy the rebuilt release `libgk_py.so` before the next live Produce run.
