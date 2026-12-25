# Wave Progress Index

Master reverse-chronological log of engineering waves, CRN experiments, live-parity fixes, and per-wave reports.

## Convention

- **Per-wave step reports:** Every new wave step agent saves a concise report to `docs/waves/wave-<id>.md` (for example, `docs/waves/wave-44a.md`) containing:
  1. **Goal**
  2. **Commit SHA** (or `Reverted — no commit`)
  3. **Key Changes**
  4. **Verification / CRN Results**
  5. **Next Steps**
- **Index updates:** Add a matching row at the top of the table below (reverse-chronological order) in the same commit as the wave change (or in a docs commit for rejected CRN experiments).
- **Historical waves (Waves 9–43A):** Backfilled in the index table from `git log`, [docs/architecture.md](../architecture.md), and [docs/decision-policy.md](../decision-policy.md) with `—` in the `Report` column (individual step reports are not backfilled).

## Index

| Wave | Date | Title | Status | Commit | Summary / CRN | Report |
|---|---|---|---|---|---|---|
| 44B | 2026-12-25 | Bump live exam search rollouts to 256 | Shipped | `5ee962db` | Bumped `road.py` `battle_search_rollouts` for live Midterm & Final Exams under `balanced`/`semifast` to `EXAM_ROLLOUTS = 256` (lessons stay at `r=16`, `produce_sim` unchanged); backed by 16-deal Final Exam CRN (`+58,102 Pt` `12W–4L` Sense, `+18,746 Pt` `t=+2.42` `13W–3L` Logic `やる気`, `+4,739 Pt` Logic `好印象`, `~0.8–1.2 s`/exam). | [wave-44b.md](wave-44b.md) |
| 44A | 2026-12-25 | `初` Legend Midterm score gap investigation | Investigation | `ae61c478` | Audited Midterm score→Eval curve (`30k→90k` is only `+160` Eval vs `-502..-752` for 2nd place), found `drink_weight=0` burns `3/3` drinks in Midterm, decomposed `白線` `28.4k→87.5k` gap, and ranked 5 Wave 44B+ CRN hypotheses. | [wave-44a.md](wave-44a.md) |
| 43A | 2026-12-25 | Fix over-tracked plus copies in final | Shipped | `169b5613` | Fixed over-tracked `+` copy reconciliation in W18 Final Exam deck sync. | — |
| 42A | 2026-12-25 | Unified Logic heuristic routing | Shipped | `7c487700` | Routed all Logic decks (`好印象`, `やる気`, `Mixed`) to `weights_for` heuristic across `pick.rs`, `sim.rs`, and live battle search (`POLICY[PICK-03]`, `POLICY[BATTLE-12]`). | — |
| 41A | 2026-12-25 | Logic `やる気` heuristic CRN benchmark | Benchmark (CRN) | — | 50-run CRN on `花海佑芽【The Rolling Riceball】`: `+851.8 ± 451.2` Eval (`t=+1.89`), Final Pt `+48,943` (`t=+2.10`), Final #1 `6% → 28%`, `>=SSS 6% → 26%`, `14%` faster; motivated Wave 42A. | — |
| 40A | 2026-12-25 | Logic specialty, training skip & OCR case fixes | Shipped | `865b45a0` | Fixed Logic specialty inference, training skip handling, and OCR case normalization; followed by auth/day-reset/training-receipt hardening (`287d67e2`, `81b60eba`, `f8280e1f`, `daadbb7d`, `b8a40285`, `a6b81a75`). | — |
| 38A | 2026-12-25 | Remove SS+/SSS retry retention floors | Shipped | `8a8eb3ef` | Updated `POLICY[RETRY-03]` to approve any verified non-jewel final retry with `lower_gain > 0` (capped at 1 retry/produce, never jewels) regardless of SS+/SSS floor. | — |
| 37B | 2026-12-25 | Pre-training P-point pricing in W8 consult shop | Shipped | `a4ec1db5` | Subtracted exact upcoming W9 `特別指導` opportunity cost `T(p) - T(p - price)` from W8 shop buys (`POLICY[WEEK-11]`). 50-run CRN (`deals=16`): Agitato `+352.9 ± 202.1` (`t=+1.75`, `>=SSS 42% → 50%`), `白線` `+57.2 ± 185.7` (`>=SSS 16% → 24%`). | — |
| 37A | 2026-12-25 | Optional `q_v2.npz` fallback & Logic `好印象` heuristic bypass | Shipped | `3da1670e` | Made `q_v2.npz` optional in `terminal.py` / `produce_terminal` and unified Logic `好印象` heuristic bypass (`should_use_heuristic_for_state`); matches/beats `q_v2.npz` while `8.8%–20.1%` faster per Final decision. | — |
| 36D | 2026-12-25 | Logic `好印象` simulator parity (L1, L2, L3A) | Shipped | `55369ae8` | Excluded `好調`/`絶好調`/`集中`/`熱意` from `好印象` scoring, removed T4 gimmick on SP lessons, and snapshotted top-level `Effect::If` predicates; Run #11 Midterm `0 Pt` error, `白線` 50-run CRN `p90 +1,057`, `>=SSS 10% → 16%`. | — |
| 36C | 2026-12-24 | `value_timed` `eff_fut` heuristic experiment | Rejected (CRN) | — | Reverted — no commit. `−489` `評価値` CRN regression; do not repeat. | — |
| 36B | 2026-12-24 | Unpriced `q_v2` interior lesson drinks | Rejected (CRN) | — | Reverted — no commit. `−747` `評価値` CRN regression; do not repeat. | — |
| 36A | 2026-12-24 | Reliability, opening upgrade & retry calibration | Shipped | `f550daa3` | Multi-copy trained card exchangeable fallback (`instances.py`), Turn-1 opening `X → X+` upgrade promotion (`campaign_state.py`), and `POLICY[RETRY-03]` calibration. | — |
| 34A | 2026-12-24 | Contest `0/5` exit & W17 exam-excluded `基本` pruning | Shipped | `f202acef` | Clean exit on exhausted `0/5` contest lobby + W17 `基本` card upgrade/deletion pruning when active `remove_basic` (`はつぼしメダル`) is satisfied (`POLICY[WEEK-11]`). | — |
| 33B | 2026-12-24 | Adaptive paired-SE refinement `base_rep` fix | Shipped | `35a23780` | Fixed `adaptive_close_contenders` to always retain `base_rep` so `16 → 32 → 48` paired deltas stay strictly paired (`POLICY[TERM-02]`). | — |
| 33A | 2026-12-24 | Promoted loadouts (Agitato Arm C, `白線` Arm H2) & rejected arms | Shipped / Partial Reject | — | Promoted Agitato Arm C (`19,261` mean, `70% >=SS+`, `44% >=SSS`; Live Run #10 `SSS 21,744`) and `白線` Arm H2 (`+559.0 ± 236.9`, `t=+2.36`, `p=0.0223`, `33W–17L`; Live Run #11 `SS+ 18,289`). Rejected arms **H3 / A2 / A3** (outperformed by Arm C / H2). | — |
| 32D | 2026-12-24 | Offline CRN negative experiment | Rejected (CRN) | — | Reverted — no commit. Historical CRN negative result (do not repeat). | — |
| 32A–C | 2026-12-23 | Live `balanced` effort, adaptive deals & exam parity | Shipped | `5ba917da`, `6d3b2d0e`, `9990e560`, `d407661b`, `0fea7e9c` | Capped `balanced`/`semifast` battle rollouts (`r=16` lessons/midterm, `r=64` Final), added adaptive paired-SE `week_schedule` deals (`16 → 32 → 48`), fixed `RepeatEntry::turns`/`fresh` expiration and `王者の風格` delayed seal + dimmed-hand guard. | — |
| 29B / 29C | 2026-12-23 | Offline CRN negative experiments | Rejected (CRN) | — | Reverted — no commit. Historical CRN negative results prior to per-wave reports (do not repeat). | — |
| 24B | 2026-12-23 | Mature proxy & mandatory-page reroll CRN ablations | Rejected (CRN) / Documented | `520bf8c8` | Extended `once`-padded mature projection (`deck < 24`) regressed both `白線` (`−139.6` / `−360.0`) and Agitato (`−573.2` / `−447.5`); relaxing `se_k = 0.5` on mandatory pages regressed `白線` (`−152.2` to `−228.7`). Retained `deck < 16` and `se_k = 0.5` (`POLICY[PICK-03]`, `POLICY[OFFER-03]`). | — |
| 23A | 2026-12-23 | W17 consult shelf EV & `loadout_fast` memory ranking | Shipped | `636883a1`, `6e89e3f9` | Fixed W17 consult shelf EV / P-point spending and `loadout_fast` memory ranking/search. | — |
| 21C | 2026-12-22 | SP lesson rate live parity (`base_sp_rate = 0.10`) | Shipped | `3c37895a` | Lowered `DEFAULT_BASE_SP_RATE` `0.25 → 0.10` across all sim/planner callers (`LEGACY_BASE_SP_RATE = 0.25` retained under `legacy_mechanics`); 50-run `白線` parity benchmark (`15,388` mean, `58%` Final pass). | — |
| 21B | 2026-12-22 | Source-specific offer `+` rates & signature P-item `+` | Shipped | `0792b7af` | Replaced flat offer upgrade probability with `OfferOrigin::upgraded_p(legacy_mechanics)` and modeled W8/W10 signature P-item `+` upgrade. | — |
| 21A | 2026-12-22 | Live account bonuses, opening triggers & sim CLI | Shipped | `5ab2d248` | Added `AccountBonus` (`max_stamina = 45`), opening memory `CardGet` triggers, and `--loadout` / `--rental-support` CLI flags to `produce_sim`. | — |
| 20A | 2026-12-22 | Unified `E[Eval]` `BattleUtility`, drink reserve & `memory_finish` | Shipped | `64e78dce`, `4688e987`, `37ece91a`, `511e7baa` | Refactored lesson/exam `BattleUtility`, symmetric `drink_reserve`, event/change picks (`4483ec49`), and `memory_finish` onto common `E[Eval]` units (`POLICY[PICK-02]`, `POLICY[PICK-07]`, `POLICY[BATTLE-04]`). | — |
| 18D | 2026-12-21 | Logic `好印象` finisher proxies & heuristic routing | Shipped | `b2c9dd18` | Inferred Logic specialty dynamically (`select_logic_mature_proxies_for_deck`), routed Logic `好印象` rollouts to `weights_for`; 24-seed CRN lifted `白線` by `+227.1` Eval (`+9.4%` Final Pt) with `0.0` change on Sense Agitato. | — |
| 17A | 2026-12-20 | Schedule- & finisher-aware Logic `weights_for` | Shipped | `a9a64349` | Derived Logic plan weights from actual deck effects and stage gimmicks (`POLICY[BATTLE-03]`); lifted `白線` 0-search playout `+17,786 Pt` (`+26.0%`), `semifast` `+3,138 Pt`, `balanced` `+2,247 Pt`, `0.0%` regression on Sense. | — |
| 15 | 2026-12-19 | First Logic (`白線`) live milestone & docs | Shipped | `9dada90d` | First end-to-end Logic `白線` Legend live completion (`SS 16,543`) and Logic controller/OCR hardening. | — |
| 14C | 2026-12-19 | Agitato live speed benchmark (`3.11×` Battle OCR) | Shipped | `9dada90d` | Live Agitato finished `SS 16,031` in `89.3 min` active time (`1.36×` faster overall), cutting Battle OCR `3.11×` (`1,045 s → 336 s`) and interruptions `36 → 24`. | — |
| 14A | 2026-12-21 | Deck-calibrated `weekly_forecasts` & `StatPlanner` CRN audit | Shipped / Audit | `5cd40f8a` | Added coupled-probe `produce_weekly_forecast` calibration and `stat_filter.py`; 6-profile CRN audit kept `dynamic_stat_plan_k = false` in `sim.rs` (`POLICY[WEEK-03]`). | — |
| 10F | 2026-12-16 | Python test suite cleanup | Shipped | `1174ae25` | Fixed Wave 10 Python test suite regressions. | — |
| 10E | 2026-12-15 | Visit-level `terminal.shop` cache & batched `特別指導` | Shipped | `257345e7`, `08da3c7c` | Cached shop `Report` across skipped/canceled targets and batched training evaluation; combined with W9A/10A–D cut Dec 15 W13 wide-shop `212.86s → 70.84s` (`balanced`, `5.90×` visit speedup). | — |
| 10D | 2026-12-16 | Two-step `S1a → S1b` halving, LPT & effort tiers | Shipped | `5413a029`, `30e33e5d`, `556f68b4` | Added `S1a → S1b` successive halving, LPT scheduling, and `semifast`/`turbofast` tiers (`semifast` `1.62×` less wide-shop CPU vs `balanced`, `0.00` regret on `live_w17_highp`). | — |
| 10C | 2026-12-15 | `gk-produce` `Arc`/`Shared<T>` state & `InnerPolicy` | Shipped | `d1441512` | Copy-on-write `SimState` handles and `InnerPolicy::{Full, Screen, FastInner}` inner-sim scaling. | — |
| 10B | 2026-12-15 | 64-stripe sharded `Memo` & batched drink pricing | Shipped | `1f7a79a1` | Replaced single-mutex memos with 64-stripe `TableShard`s + cross-seed `SharedCaches` and batched `price_drinks_with_options`. | — |
| 10A | 2026-12-15 | `gk-exam` pool extension, compact `proj_local` & `SearchWorkspace` | Shipped | `388d2c45`, `058a690e` | Added `CardPool::extend_from_base`, L2-hot `proj_local` for `>256`-card pools, `SearchWorkspace`, and opt-in `AdaptiveRaceConfig`. | — |
| 9A–9D | 2026-12-15 | Guard/OCR refactor, `眠気` delete exclusion & shop LCB | Shipped | `a3f035d3`, `cdd941ea`, `8d109d66`, `b8da9ee1`, `1232b6c8` | Unified `ocr_norm`, refactored anchor-scoped guard & HUD parsing, excluded `CardType::Trouble` (`眠気`) from paid `相談` deletion, added 1-SE LCB shop pricing (`delta - se > 0`), and wired `terminal.activity` for class/lesson/rest. | — |
