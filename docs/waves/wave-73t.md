# Wave 73T — Fix `produce-memory` vivid non-orange `dim` `生成` button recognition

## 1. Goal

Root-cause and fix Speedrun Idol #7 (`有村麻央【Feel Jewel Dream】`, Rank S, Eval 14,422) `produce-memory (mode=finish)` stalling on the `MEMORY` generation screen (`/tmp/speedrun_paused45.jpg` & `/tmp/speedrun_paused45_scene.json`) with `Failed: auto produce-memory stalled on unrecognized screen (「?」)`.

## 2. Commit SHA

- Branch: `t3/wave-73t-memory-generate-dim` (local commit; pure Python, zero Rust changes).

## 3. Key Changes

- **Root Cause (`server/gk/agent/memory_finish.py`):**
  - `vision._button_fill_and_state()` requires HSV `V > 220` for `state="primary"` (tuned for bright orange pill buttons). On S-rank memory generation, the active circular `生成` button uses an iridescent magenta-purple-to-coral gradient whose left-edge sample is RGB `[205, 108, 194]` (`S = 121 > 120`, `V = 205 <= 220`), so vision tags it `state="dim"`.
  - Wave 67O's `_is_vivid_green_fill()` only accepted green-dominant fills (`g == max_c and g - r >= 40`), so `_find_generate_control()` rejected the active magenta-purple `生成` button and `produce-memory` stalled.
- **`server/gk/agent/memory_finish.py`:**
  - Generalized `_is_vivid_green_fill()` → `_is_vivid_generate_fill()` (reused by both `memory_finish.py` and `produce.py` via `is_active_generate_control()`) to accept bright, vivid non-orange cool/magenta fills (`max_c >= 140`, `chroma >= 60`, `chroma / max_c >= 0.40`, and `(g == max_c and g - r >= 40) or b == max_c or (r == max_c and b - g >= 40)`), while strictly rejecting disabled gray, desaturated, dark, missing-fill, `state="disabled"`, and dimmed-orange/red/yellow (`r >= g >= b`) buttons.
  - Zero hardcoded idol names or pixel coordinates; all existing dialog, cancel, jewel/shop/billing/AP/destructive, `ProduceGuard.classify_danger()`, and `MEMORY`/`メモリー` context guards remain unchanged.
- **`server/tests/agent/test_memory_finish.py`:**
  - Added `test_wave73t_memory_generate_vivid_non_orange_dim_button_and_fail_closed` with `tmp_path`-isolated replay of the `paused45` scene (zero `/tmp` runtime dependency), coverage of vivid magenta-purple/mint-green/blue/violet fills, end-to-end `run_auto_memory(mode="finish")`, and strict fail-closed negative cases (gray, desaturated magenta, dark purple, dimmed orange/yellow/red, missing fill, `state="disabled"`, dialog, cancel, jewel/shop/billing/destructive/AP cues, missing `MEMORY` context, duplicate `生成`).

## 4. Verification / Replay Results

- **Replay against `/tmp/speedrun_paused45_scene.json`:**
  - `View.parse(payload).elements[0].fill == (205, 108, 194)`, `state == "dim"`
  - `memory_finish.is_memory_generate_screen(v) == True`
  - `memory_finish._find_generate_control(v)` resolves `生成` (`centre == (0.49995, 0.76305)`, `_memory_generate_tap_points == ((0.49995, 0.73102), (0.49995, 0.79507))`)
  - `produce_guard.classify_danger(v).dangerous == False`, `ProduceGuard().check_tap(v, "生成", "generate produce memory")["decision"] == "allow"`
  - `produce.parse_result_screen(v)["done_el"] == gen_el`, `produce._anchored_tap(...) == True`
- **Targeted pytest:** `test_memory_finish.py` (`36 passed`) + `test_produce.py -k "memory_generate or result_generate or anchored_tap"` (`4 passed`).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` and `git diff --check` clean.

## 5. Next Steps

- Resume Speedrun Idol #7 `produce-memory (mode=finish)` through the guarded controller after integrating Wave 73T.
