# Wave 69B — Lossless Terminal Option State Deduplication

## 1. Goal

Deliver a **mathematically lossless (`0.000` Eval regression)** `Think` speedup in `server/gk/agent/terminal.py` (pure Python, zero `libgk_py.so` rebuild) by deduplicating provably identical post-action states before calling Rust `produce_terminal`, then fanning the exact evaluation rows back out to deduplicated sibling options with deterministic tie-breaking (`skip` preferred over no-op drink self-swaps; lowest slot index otherwise).

## 2. Commit SHA

`pending` (branch `t3/wave-69b-lossless-terminal-dedup`)

## 3. Key Changes

- **`server/gk/agent/terminal.py`** (pure Python, zero Rust changes, zero hardcoded coordinates/names):
  - Added cached masterdata lookup `_drink_get_trigger_catalog()` and fail-closed `_may_have_drink_get_trigger(state, setup)` checking `supports.json` (and `p_items.json`/`items.json` if present) for `get_produce_drink` / `Pドリンク獲得`.
    - Crucial empirical finding on Run #27 (`メタモルフォーゼ`, `s_card-3-0064` equipped): self-swapping `フレッシュビネガー` for `フレッシュビネガー` fires `MapEvent::DrinkGet` (`+9.375` Eval on every seed vs `save`). `_may_have_drink_get_trigger()` therefore fails closed and never merges self-swap with `save` when any `DrinkGet` support/item is equipped (or unknown), while still merging duplicate-slot swaps (`slot i` vs `slot j` holding the same drink) that fire `MapEvent::DrinkGet` identically.
  - Added `_choice_dedup_key(state, choice, *, drink_get_possible)` computing a provably simulator-identical canonical post-action state signature across all `Choice` kinds (`save`, `drink` by sorted resulting drink multiset + `price` + paid shelf identity, `card`, `reroll`, `item`, `activity`, `lesson`, `upgrade`, `delete`, `training`, `change`, and `event` by all simulator-visible fields excluding `label` with clamped simple-event `eff_hp`). Never merges options differing in drink, card upgrade (`+` vs base), P-point cost, reroll state, trouble cards, or any game-visible effect.
  - Added `_deduplicate_choices(state, choices, setup)` and `_expand_deduplicated_report(report, choices, unique_indices, rep_of)` wired once into `terminal.evaluate()` (covering `rewards()`, `shop()`, `event_choices()`, `activity()`, `deck_actions()`, and `final_visit()` in one DRY place while preserving full `choices` in cache keys and omitting `adaptive_max_seeds` when `len(unique_indices) < 2`).
- **`server/tests/agent/test_terminal.py`**:
  - Added `test_wave69b_full_bag_drink_swap_dedup_and_skip_tiebreak`, `test_wave69b_dedup_negative_never_merges_distinct_options`, and `test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal`.

## 4. Verification / Benchmark Results

### Saved Run #24–#27 `drink_pick` Inventory Scan (Read-Only)

- Across all **35** distinct saved `drink_pick` states in Runs #24–#27: **8/35** states had duplicate post-action drink bags, cutting total options **`173 → 153` (`-20`, `-11.6%`)**.
- Across the **6** reduced `drink_pick` states (`Run #24 W11`, `Run #25 W03/W05/W14`, `Run #26 W05`, `Run #27 W13`) under live `GK_TERMINAL_EFFORT=semifast` (`deals=16`):
  - Options: **`48 → 31` (`-17`, `-35.4%`)**
  - Rust seeds evaluated: **`728 → 576` (`-152`, `-20.9%`)**
  - Exact `best_index` match: **`6/6`**, **`ΔEval = +0.0000`** on every state.

### Cold-Process Wall-Clock Benchmark (Fresh Subprocess per Arm, `semifast`, `deals=16`)

| State | Held Drinks | Opts (`before → after`) | Seeds (`before → after`) | Cold Wall (`before → after`) | Speedup | Best Match | `ΔEval` |
|---|---|---:|---:|---:|---:|---:|---:|
| Run #24 W11 | `['初星スペシャル青汁', 'ビタミンドリンク', 'ビタミンドリンク']` | `9 → 6` (`-33.3%`) | `144 → 112` | `85.53s → 63.62s` | `1.34×` | `4 == 4` | `+0.0000` |
| Run #25 W14 | `['ミックススムージー']` (3× `初星水`) | `3 → 1` (`-66.7%`) | `48 → 16` | `5.64s → 4.99s` | `1.13×` | `0 == 0` | `+0.0000` |
| Run #26 W05 | `['ブーストエキス', 'フレッシュビネガー', 'ブーストエキス']` | `9 → 6` (`-33.3%`) | `112 → 96` | `101.00s → 116.63s` | `0.87×` | `7 == 7` | `+0.0000` |
| Run #27 W13 | `['センブリソーダ', '初星黒酢', '初星黒酢']` | `9 → 6` (`-33.3%`) | `200 → 166` | `113.06s → 76.72s` | `1.47×` | `7 == 7` | `+0.0000` |
| **Total (4 cold)** | — | **`30 → 19` (`-36.7%`)** | **`504 → 390` (`-22.6%`)** | **`305.22s → 261.96s` (`-43.26s`)** | **`1.17×`** | **`4/4`** | **`+0.0000`** |

### Tests & Checks

- Targeted `pytest server/tests/agent/test_terminal.py -k "wave69b or reward_full_belt or full_shop_drink or shop_prices"`: `6 passed` (including live Rust `produce_terminal` bit-exact `grades`/`mean_grade`/`delta_vs_base`/`paired_se_vs_base`/`win_rate_vs_base` parity test).
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- Consider porting sorted-drink-bag deduplication into `crates/gk-produce/src/sim/terminal.rs::CanonicalChoice::Drink` during the next Rust build wave so `gk-wasm` and direct Rust CLI callers inherit the exact same speedup.
