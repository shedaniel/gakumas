# Wave 61C — W17 `相談` Premature Racing Elimination & Adaptive EVPI on `event_choice` / `change_pick`

## 1. Goal

Fix two decision-quality failure modes identified in the Run #19 & Run #20 post-mortems without adding latency on clear decisions or regressing offline CRN:
1. **W17 `相談` premature elimination (`crates/gk-produce/src/sim/terminal.rs`):** Prevent positive-delta upgrades/deletes from being eliminated at `n=12` in Stage-1b (`Effort::Balanced` / `Effort::SemiFast` W17 `max_survivors`) or during early Stage-2 racing rounds (`evaluated < 24` in `racing_eliminations_with()`).
2. **Adaptive EVPI refinement on `event_choice` & `change_pick` (`server/gk/agent/terminal.py`):** Enable Wave 61A's adaptive paired-SE / EVPI refinement (`max_deals=32`, `z=1.28`, `evpi_eval=50.0`) on card/trouble-varying `event_choice` (preventing low-deal coin-flips from taking 2nd/3rd `眠気` like Run #20 W13/W15) and `change_pick` (`deck_actions` with `kind == "change"`). Also audit `InnerPolicy::FastInner` vs `Full` in `crates/gk-produce/src/sim.rs` for any systematic `眠気` / `天性の才能` bug.

## 2. Commit SHA

`pending` (branch `t3/wave-61c-w17-racing-and-adaptive`)

## 3. Key Changes

- **`crates/gk-produce/src/sim/terminal.rs` (Rust modified — rebuild `libgk_py.so`):**
  - Added `RACE_POS_DELTA_PROTECT_SEEDS = 24` and updated `racing_eliminations_with()` to protect any candidate with strictly positive `delta_vs_base` (`cand_mean > base_mean`) during early racing rounds (`evaluated < 24`), while still eliminating negative-delta dominated candidates early and allowing dominated positive-delta elimination once `evaluated >= 24`.
  - Raised W17 (`!mid_campaign`) Stage-1 survivor caps in `tier_plan()` (`Effort::Balanced`: `keep_top 5→8`, `max_survivors 7→12`; `Effort::SemiFast`: `keep_top 4→6`, `max_survivors 6→10`) so positive-delta upgrades/deletes on wide W17 `相談` menus are not truncated by 0-rollout `Screen` at `n=12` before Stage-2 evaluation (mid-campaign W1–W16 caps remain unchanged).
  - Updated/expanded unit tests in `terminal.rs` covering early positive-delta protection (`n=8`), late elimination (`n=24`), and zero-delta (`delta == 0`) non-protection.
- **`server/gk/agent/terminal.py`:**
  - Added `_event_choices_vary_cards(specs)` and wrapped `evaluate(state, specs, deals)` in `event_choices()` with `_adaptive_refinement(specs, deals)` (`max_deals=32`, `z=1.28`, `evpi_eval=50.0`) whenever choices differ in card/trouble effects (`add_trouble`, `add_random_card`, `card_family`, `card_change`, `card_change_family`).
  - Wrapped `evaluate(state, choices, deals)` in `deck_actions()` with `_adaptive_refinement(choices, deals)` whenever `any(c.get("kind") == "change" for c in choices)` (`change_pick`).
- **`server/tests/agent/test_terminal.py`:** Added `test_event_choices_and_change_pick_adaptive_evpi_refinement` covering positive and negative cases for both `event_choices()` and `deck_actions()`.
- **`docs/decision-policy.md`:** Updated `POLICY[TERM-01]` and `POLICY[TERM-02]`.
- **`FastInner` vs `Full` `眠気` audit (`crates/gk-produce/src/sim.rs`):** Confirmed `FastInner` has **no systematic bug** in valuing `眠気` or `天性の才能` — both are simulated identically in `FastInner` and `Full` (`FastInner` only adjusts mid-campaign shop/training min deals, reroll sample cap, battle adaptive racing, drink-reserve deals, and W17 preview shelf samples). Run #20's 2nd and 3rd `眠気` picks were purely 16-deal coin-flips (`W13: +50.2 ± 698.8, wr=0.50`; `W15: +65.4 ± 506.5, adaptive=None`) that now trigger adaptive EVPI refinement (`16 → 32` deals).

## 4. Verification / CRN Results

### Run #19 W17 Step 51 `consult` Replay (`effort="balanced"`, `P=530`, 34 choices, 3 held drinks)

- **Baseline (`libgk_py.so` Wave 61A):** `stage1_survivors = 7`; Stage 1b (`n=12`) prematurely eliminated all 3 remaining positive-delta candidates (`idx=5` `upgrade 魅惑の視線` `+239.2 ± 381.8, wr=0.71`; `idx=24` `delete 成就` `+209.8`; `idx=19` `delete 一発勝負` `+49.2`).
- **Wave 61C (`libgk_py.so`):** `stage1_survivors = 10`; all 3 previously-cut positive-delta candidates (`idx=5`, `idx=24`, `idx=19`) now survive Stage 1b (`n=12`) into real Stage-2 (`exam_rollouts=24`) evaluation (`idx=19` evaluated to `n=32`; `idx=5` and `idx=24` evaluated in Stage 2 and eliminated only after showing negative Stage-2 deltas with the 3 held drinks; `idx=32` `-759.1` still eliminated in Stage 1b), selecting `idx=20` (`delete エキサイト+`, `delta = +404.6`, `wr = 0.56`, `n = 32`, spending `100 P`) in `23.78s` total (`5.04s` S1 + `18.74s` S2).

### Matched 100-Run CRN (`--runs 50 --seed 42 --deals 4`, `InnerPolicy::Full`)

Baseline (`/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim`) vs Wave 61C (`./target/release/produce_sim`, dumps in `/tmp/wave61c_crn/`):

| Loadout | Base Eval (p50) | W61C Eval (p50) | Paired ΔEval ± SE | W–L–T | Mid / Fin Pass | `>=SS+` | `>=SSS` | Final Pt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `19,423.5` (`20,592`) | `19,423.5` (`20,592`) | **`+0.0 ± 0.0`** | `0–0–50` | `100→100%` / `96→96%` | `72%→72%` | `54%→54%` | `385,424` |
| `白線` (`n=50`) | `17,607.7` (`18,214`) | `17,607.7` (`18,214`) | **`+0.0 ± 0.0`** | `0–0–50` | `100→100%` / `90→90%` | `54%→54%` | `6%→6%` | `272,271` |
| **Pooled (`n=100`)** | — | — | **`+0.0 ± 0.0`** | **`0–0–100`** | `100→100%` / `93→93%` | `63%→63%` | `30%→30%` | bit-exact |

### Tests & Checks

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce --release --lib --test formation --test wave10c_inner`:
  - `gk-produce --lib`: `145 passed; 0 failed; 3 ignored`
  - `formation`: `1 passed; 0 failed; 2 ignored`
  - `wave10c_inner`: `4 passed; 0 failed` (all bit-exact goldens & `FastInner` speedup passed)
- Targeted `pytest` (`server/tests/agent/test_terminal.py`): `5 passed`
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## 5. Next Steps

- Rebuild `libgk_py.so` (`release` and `dev-release` if active) on integration to `main` so live `gk-actions` picks up the Wave 61C Rust racing and W17 Stage-1 survivor fixes.
