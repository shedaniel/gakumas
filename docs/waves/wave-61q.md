# Wave 61Q — Fix `メモリー変換` false positive on Memory result screen (`kind="text"` `次へ`)

## Goal

Fix the `GUARD BLOCKED [destructive_action]` false positive in `produce-memory` on Live Run #21's end-of-produce SSS Memory result screen (`/tmp/run21_agitato_final_complete_scene.json`, `seq=32323`, `天真爛漫+`) while keeping `check_tap` on `メモリー変換` and all confirmation/deletion modals strictly fail-closed.

## Commit SHA

`pending` (recorded on commit)

## Key Changes

- **`crates/gk-produce-ui/src/guard.rs`** (**Rust modified — rebuild `libgk_py.so`**):
  - Root cause: `is_bottom_next_button()` required `it.kind == "button"`, so when perception emitted the bottom orange `次へ` pill at `y=0.8906` as `kind="text"` (due to overlap with the ability card behind it), `is_generated_memory_detail_screen()` returned `false` and the passive secondary `メモリー変換` pill triggered `destructive_action`.
  - Updated `is_bottom_next_button()` to accept `matches!(it.kind, "button" | "text")` with the existing bottom-band check (`y >= 0.82` normalized / `y >= 780.0` px).
  - Hardened `is_generated_memory_detail_screen()` with `GENERATED_MEMORY_DETAIL_DISQUALIFIERS` (`変換しますか`, `変換確認`, `メモリー変換確認`, `確認`, `削除`, `売却`, `破棄`, `一括変換`, `一括削除`) and hardened `is_passive_generated_memory_convert()` to reject `state == "primary"`, ensuring any confirmation/deletion modal or primary convert button still classifies as `dangerous=True` (`destructive_action`).
  - Kept `check_tap` on `メモリー変換` (and `変換`/`変換する`/`削除`/`売却`/`再生成`) strictly blocked by `ALWAYS_FORBIDDEN_LABELS` (`destructive_action`).
- **Tests:**
  - `crates/gk-produce-ui/tests/guard_tests.rs`: added `run21_generated_memory_detail_with_text_next_is_safe_while_convert_tap_and_dialogs_block` (inlined Run #21 `seq=32323` fixture, verifying `classify_danger().dangerous == false`, `check_tap` allows `次へ`/`ステージ`, `check_tap` strictly blocks `メモリー変換`/`変換`/`削除`/`売却`/`再生成`, and `dialog=True`, confirmation/deletion cues, and primary-state `メモリー変換` all classify as `dangerous == true`).
  - `server/tests/agent/test_produce_guard.py`: added `test_run21_generated_memory_result_with_text_next_safe_but_convert_blocked`.
  - `server/tests/agent/test_produce_memory.py`: added `test_produce_memory_handles_run21_memory_result_with_text_next` covering both `mode=finish` and `mode=reroll` on the saved Run #21 Memory result screen.

## Verification

- `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: **189 passed, 0 failed** (23 unit + 56 `guard_tests` + 85 `screen_tests` + 25 `training_receipt`).
- `cargo check -p gk-py` & `cargo build -p gk-py`: clean.
- `GK_PY_SO=$PWD/target/debug/libgk_py.so GK_DATA=/media/gakumas/data uv run --project server --with pytest python -m pytest server/tests/agent/test_produce_guard.py server/tests/agent/test_produce_memory.py -q`: **85 passed**.
- Direct replay of `/tmp/run21_agitato_final_complete_scene.json`: `classify_danger().dangerous == False`, `check_tap("次へ") == "allow"`, `check_tap("メモリー変換")` raises `GuardBlocked(category="destructive_action")`, `is_generated_memory_detail == True`, `_reroll_remaining_count == 2`, `_find_reroll_button == "再生成"`.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## Next Steps

1. Main agent rebuilds release `libgk_py.so` and restarts `gk-actions` before resuming.
2. Enqueue `POST /api/actions/queue` with `{"proc": "produce-memory", "args": {"mode": "auto", "plan": "センス", "idol": "葛城リーリヤ【Agitato】"}}` to run guarded `再生成` + EV comparison and return Run #21 cleanly to Idle Home (or `"mode": "finish"` to keep Memory A directly).
