# Wave 62A-1 — Persistent `SharedCaches` LRU, Mid-Campaign Adaptive Budgets & W17 `balanced` Effort Floor

## 1. Goal

Cut produce `Think` wall-clock latency further with zero/negligible Eval loss by:
1. Exposing `SharedCaches` / `evaluate_with_model_and_shared()` in `crates/gk-produce` and persisting a bounded 8-entry process-level LRU of `Arc<SharedCaches>` in `crates/gk-py/src/produce.rs` across `produce_terminal` calls (keyed by `(master_dir, rules_dir, idol, model_id, config_hash)` including `GK_DISTILL_PLANS`, strictly bit-exact).
2. Scoping mid-campaign (W1–W12) adaptive refinement caps and EVPI indifference thresholds in `server/gk/agent/terminal.py` (`max_deals=24` for `card_pick`/`drink_pick`/`consult`/`event_choice`/`change_pick`, `32` for `week_schedule`, `evpi_eval=120.0` Eval when no `effort_floor` is active; W13–W17 and effort-floored W10 `legend_pick` retain `32`/`48`/`128` and `50.0` Eval).
3. Raising `effort_floor("balanced")` on W17 `consult` (`terminal.shop`) and W17 `final_visit` (`final_visit.indexed_forecast`, alongside existing W10 `legend_pick`) so live runs can use `GK_TERMINAL_EFFORT=semifast` across W1–W16 while keeping high-leverage W10/W17 decisions at `balanced`.

## 2. Commit SHA

`pending` (branch `t3/wave-62a1-think-speedup`)

## 3. Key Changes

- **`crates/gk-produce/src/sim/memo.rs` & `crates/gk-produce/src/sim/terminal.rs`:**
  - Made `SharedCaches` (and table length accessors) public and added `evaluate_with_model_and_shared()` accepting `Option<Arc<SharedCaches>>` (reusing existing `SharedCaches::default()` when `None`).
  - Added unit test `persistent_shared_caches_is_bit_exact_and_populates_tables`.
- **`crates/gk-py/src/lib.rs` & `crates/gk-py/src/produce.rs`:**
  - Added monotonic `PyDistillModel.id` (`NEXT_DISTILL_MODEL_ID`) so distinct loaded models never collide in cache keys.
  - Added `TERMINAL_SHARED_CACHE_CAP = 8` process-level LRU (`get_or_insert_terminal_shared_cache`) keyed by `(master_dir, rules_dir, idol, model_id, config_hash)` (hashing serialized `ProduceSimConfig` + `GK_DISTILL_PLANS`) and wired `produce_terminal()` to pass `Some(shared)` into `evaluate_with_model_and_shared()`.
  - Added unit tests `shared_cache_key_changes_with_every_relevant_dimension` and `shared_cache_lru_reuses_promotes_and_evicts_oldest`.
- **`server/gk/agent/terminal.py` & `server/gk/agent/final_visit.py`:**
  - Added `_is_final_visit_week()`, `_is_mid_campaign_week()`, and `_adaptive_budget(state, schedule=...)` (`W1–W12` non-floored: `max_deals=24`/`32`, `evpi_eval=120.0`; `W13–W17` or effort-floored: `32`/`48`, `evpi_eval=50.0`).
  - Wrapped W17 `terminal.shop()` and `final_visit.indexed_forecast()` in `effort_floor("balanced")`.
  - Updated `server/tests/agent/test_terminal.py` and `server/tests/agent/test_final_visit.py`.
- **`docs/decision-policy.md`, `docs/architecture.md`, `docs/setup.md`:** Documented persistent `SharedCaches` LRU, W1–W12 vs W13–W17 adaptive budgets (`POLICY[TERM-02]`), and `GK_TERMINAL_EFFORT=semifast` with W10/W17 `effort_floor("balanced")` (`POLICY[TERM-01]`).

## 4. Verification / CRN Results

### Matched 100-Run CRN (`--runs 50 --seed 42 --deals 4`, `InnerPolicy::Full`)

Baseline (`/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim`) vs Wave 62A-1 (`./target/release/produce_sim`, byte-for-byte identical JSONL dumps in `/tmp/wave62a1_crn/`):

| Loadout | Base Eval (p50) | W62A-1 Eval (p50) | Paired ΔEval ± SE | W–L–T | Mid / Fin Pass | `>=SS+` | `>=SSS` | Final Pt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Agitato` (`n=50`) | `19,424` (`20,592`) | `19,424` (`20,592`) | **`0.0 ± 0.0`** | `0–0–50` | `100→100%` / `96→96%` | `72%→72%` | `54%→54%` | `385,424` |
| `白線` (`n=50`) | `17,608` (`18,214`) | `17,608` (`18,214`) | **`0.0 ± 0.0`** | `0–0–50` | `100→100%` / `90→90%` | `54%→54%` | `6%→6%` | `272,271` |
| **Pooled (`n=100`)** | — | — | **`0.0 ± 0.0`** | **`0–0–100`** | `100→100%` / `93→93%` | `63%→63%` | `30%→30%` | bit-exact |

Promotion gate (`ΔEval >= -30`, `>=SS+`/`>=SSS` within `±2%`): **PASSED** (bit-exact `0.0 ± 0.0`).

### Persistent `SharedCaches` Bit-Exactness & Warm-Cache Speedup (Run #19 W11 `card_pick`, `effort="semifast"`, `max_deals=24`)

- **Bit-exactness:** Baseline `r1` == Wave 62A-1 cold `r1` == Wave 62A-1 warm `r2` across all `ranked` entries, individual seed grades, and `best_index` (**`0.0 ± 0.0` ΔEval**).
- **Warm repeat wall time:** Baseline `55.20s → 45.56s` vs Wave 62A-1 **`69.70s → 5.48s` (`-92.1%`, `12.73×` faster)**.

### Representative Live Think Wall-Clock Speedup (5 Run #19 States, `deals=16`)

Baseline (`libgk_py.so` Wave 61A: `effort="balanced"`, caps `48`/`32`, `evpi_eval=50.0`, fresh `SharedCaches`) vs Wave 62A-1 (`libgk_py.so` Wave 62A-1: `effort="semifast"`, W1–W12 caps `32`/`24` & `evpi_eval=120.0`, W13–W17 caps `48`/`32` & `evpi_eval=50.0`, persistent `SharedCaches`):

| Run #19 State | Base Wall | W62A-1 Wall | Speedup | Base Seeds (Top / Sum) | W62A-1 Seeds (Top / Sum) |
|---|---:|---:|---:|---:|---:|
| W4 `week_schedule` | `127.84s` | `75.05s` | `-41.3%` (`1.70×`) | `48` / `144` | `32` / `96` |
| W4 `card_pick` | `87.79s` | `63.26s` | `-27.9%` (`1.39×`) | `16` / `64` | `16` / `64` |
| W11 `week_schedule` | `107.94s` | `27.09s` | `-74.9%` (`3.98×`) | `48` / `144` | `16` / `48` |
| W11 `card_pick` | `37.29s` | `45.28s` | `+21.4%` (`0.82×`, 24 vs 16 seeds) | `16` / `64` | `24` / `96` |
| W16 `week_schedule` | `16.78s` | `16.32s` | `-2.7%` (`1.03×`) | `16` / `48` | `16` / `48` |
| **Total (5 states)** | **`377.64s`** | **`227.00s`** | **`-39.9%` (`1.66×`)** | **`464` sum** | **`352` sum (`-24.1%`)** |

### Tests & Checks

- `GK_DATA=/media/gakumas/data cargo test --release -p gk-produce -p gk-py --lib`:
  - `gk-produce`: `146 passed; 0 failed; 3 ignored` (includes `persistent_shared_caches_is_bit_exact_and_populates_tables`)
  - `gk-py`: `2 passed; 0 failed` (`shared_cache_key_changes_with_every_relevant_dimension`, `shared_cache_lru_reuses_promotes_and_evicts_oldest`)
- Targeted pytest with `GK_DATA=/media/gakumas/data` and `GK_PY_SO=.../target/release/libgk_py.so`:
  - `server/tests/agent/test_final_visit.py`: `16 passed`
  - `server/tests/agent/test_terminal.py`: `25 passed` (all Wave 62A-1 / adaptive / effort-floor tests pass; same 10 pre-existing unrelated `_rust.load` mock failures missing `rust_strip_icon_glyphs`)
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- `git diff --check`: clean

## 5. Next Steps

- Rebuild `libgk_py.so` on integration to `main` and set `GK_TERMINAL_EFFORT=semifast` in live `gk-actions` so W1–W16 run at `semifast` while W10 `legend_pick`, W17 `consult`, and W17 `final_visit` automatically stay at `balanced`.
