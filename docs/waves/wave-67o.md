# Wave 67O — Fix `produce-memory` green `生成` button recognition (Run #26)

## 1. Goal

Root-cause and fix Live Run #26 `produce-memory (mode=reroll)` stalling on the `MEMORY` generation screen (`/tmp/run26_meta_paused12.jpg` & `/tmp/run26_meta_paused12_scene.json`) with `Failed: auto produce-memory stalled on unrecognized screen (「?」)`.

## 2. Commit SHA

- Branch: `t3/wave-67o-memory-generate-screen` (pending commit; pure Python, zero Rust changes).

## 3. Key Changes

- **Root Cause (`server/gk/agent/scene.py` + `server/gk/agent/memory_finish.py`):**
  - `vision._button_fill_and_state()` requires HSV `V > 220` for `state="primary"` (tuned for bright orange buttons). The active circular mint-green `生成` button has edge-sampled fill RGB `[44, 192, 136]` (`S ≈ 197 > 120`, `V = 192 <= 220`), so vision tags it `state="dim"`.
  - `View.parse()` discarded the scene element's `fill` RGB array, and `memory_finish._find_generate_control()` unconditionally skipped `e.state == "dim"`, causing `is_memory_generate_screen(v)` to return `False` and `produce-memory` to stall.
- **`server/gk/agent/scene.py`:**
  - Added optional `fill: tuple[int, int, int] | None = None` to `El` and `_parse_fill()` in `View.parse()` so parsed scene elements preserve RGB fill telemetry.
- **`server/gk/agent/memory_finish.py`:**
  - Added strictly fail-closed `_is_vivid_green_fill()` (`max_c >= 140`, `chroma >= 60`, `chroma / max_c >= 0.40`, `g == max_c`, `g - r >= 40`) and shared `is_active_generate_control(e)` accepting non-dim/non-disabled `生成`/`生成する` controls OR `kind == "button"` with `state == "dim"` and vivid mint-green `fill` (rejecting disabled gray, muted/dark green, dimmed orange, `fill=None`, and `state="disabled"`).
  - Updated `_find_generate_control(v)` to use `is_active_generate_control()` and require a unique match per kind (failing closed on duplicate `生成` buttons), while `is_memory_generate_screen(v)` preserves all existing dialog, modal, cancel, jewel/shop/billing/destructive, `ProduceGuard.classify_danger()`, and `MEMORY`/`メモリー` context guards.
- **`server/gk/agent/produce.py`:**
  - Reused `memory_finish.is_memory_generate_screen()` / `_find_generate_control()` in `parse_result_screen()` when Rust `done_el` is `None`, and reused `memory_finish.is_active_generate_control()` (plus rejecting `state == "disabled"`) in `_anchored_tap()`.
- **`server/tests/agent/test_memory_finish.py`:**
  - Added `test_wave67o_memory_generate_vivid_green_dim_button_and_fail_closed_guards` covering `/tmp/run26_meta_paused12_scene.json` + inline replay, end-to-end `run_auto_memory`, and fail-closed negative cases (dialog, jewel/shop/billing/destructive cues, gray/desaturated/dark/dimmed-orange/missing-fill/`disabled` buttons, missing `MEMORY` context, duplicate `生成` buttons).

## 4. Verification / Replay Results

- **Replay against `/tmp/run26_meta_paused12_scene.json`:**
  - `View.parse(payload).elements[0].fill == (44, 192, 136)`
  - `memory_finish.is_memory_generate_screen(v) == True`
  - `memory_finish._find_generate_control(v)` resolves `生成` (`centre == (0.49995, 0.76305)`, `_memory_generate_tap_points == ((0.49995, 0.73102), (0.49995, 0.79507))`)
  - `produce_guard.classify_danger(v).dangerous == False`, `ProduceGuard().check_tap(v, "生成", "generate produce memory")["decision"] == "allow"`
  - `produce.parse_result_screen(v)["done_el"] == gen_el`, `produce._anchored_tap(...) == True`
- **Targeted pytest:** `test_memory_finish.py` (`31 passed, 1 skipped`) + `test_produce.py -k "memory_generate or result_generate or anchored_tap"` (`4 passed, 335 deselected`).
- **Policy & diff checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match`) and `git diff --check` clean.

## 5. Next Steps

- Resume Live Run #26 `produce-memory` through the guarded controller after integrating Wave 67O.
