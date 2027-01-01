# Wave 76Y — Close remaining AccountGuard shadow denials

## Goal

Close the remaining `AccountGuard` shadow denials observed on **葛城リーリヤ【白線】** (`20270101-043601`, `20270101-053951`) and **藤田ことね【ガラクタロード】** (`20270101-025408`) across `post_produce` `finish_memory`, `in_produce` `相談`, `exam_ranking`, `week_schedule`, and `popup_reward`, while keeping `GK_ACCOUNT_GUARD=shadow` as the default and preserving all fail-closed account safety invariants.

## Commit SHA

Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76y.md`.

## Key Changes

- **Shared OCR normalization (`换` → `換`):** Added `'换' => '換'` to `crates/gk-produce-ui/src/ocr_norm.rs::fix_ocr_char` and `"换": "換"` to `server/gk/agent/scene.py::OCR_FIXES` (removing the now-redundant one-off `("変换", "変換")` entry in `server/gk/agent/memory_finish.py`), fixing `交换` on verified `相談` `交換確認` dialogs while also strengthening `メモリー変换` danger normalization.
- **Scoped `in_produce` `相談` skill-card deletion (`削除`):** Added `controls::is_verified_consult_delete` in `crates/gk-produce-ui/src/account_guard/controls.rs` (short-circuited in `account_guard.rs::accepts` for any label containing `削除`, reusing `guard.rs`'s existing `is_consult_delete_picker_items`, `is_bottom_right_delete_confirm_item`, and `has_consult_delete_disqualifier`). Strictly requires `Lease::InProduce` + `in_consult_shop` + zero destructive subjects (`メモリー`, `サポート`, `ピース`, `アカウント`, `データ`, `破棄`, `一括削除`, `ジュエル`, `購入`), permitting only verified `相談` hub `削除 ©<cost>` (`SelectOffer`), `delete_pick` bottom-right primary `削除` (`ConfirmOffer`), `スキルカード削除` P-point confirm modal primary `削除` (`SpendPPoints`), and passive `…を削除しました` receipts (`AdvanceReward`). Memory/account/setup/post-produce `削除` controls remain unconditionally denied.
- **Post-produce `finish_memory` controls (`生成`, `TAP`, `<`/`>`):**
  - Permitted `生成`/`生成する` on dialogless `PostProduce` `MEMORY` / `メモリー生成` screens without `再生成`.
  - Permitted bottom-center `TAP` on verified `開始時に獲得` produce-card reveals, dialogless/hub-free `コンテスト` stage-card reveals (requiring `>= 2` revealed card elements), and buttonless sparkle reveal frames (`>= 3` `■` glyphs with no unexpected Japanese/alpha words).
  - Bound synthesized `<`/`>` carousel arrows through `account_guard.py::_layout_target` + independent Rust verification in `controls::layout_matches` against the unique `再生成\d+回目` anchor on verified memory comparison screens.
- **`ExamRanking`, `ConfirmSchedule`, and `PopupReward`:**
  - Added single shared `controls::is_verified_ranking_next` for unique centered bottom primary `次` / `次ヘ` / `刁` / `7` buttons on `ExamRanking` (used by both `bound_item` for `次へ` and `controls::accepts`), and updated `server/gk/agent/final_retry.py` to replace overlapping clipped/garbled primary Next buttons instead of appending duplicates.
  - Added `controls::selected_consult_tile` for `ConfirmSchedule` `相談` 2nd taps when OCR reads `旧談` directly under the active `Pポイントを消費し…メリット効果` tooltip on `WeekSchedule`.
  - Added `"以上の場合"` and `"以下の場合"` to `DESC_EFFECT_MARKERS` in `crates/gk-produce-ui/src/screen/catalog.rs` so conditional rule lines (such as `21枚以上の場合、` on `ガラスはつみ（白）`) are retained during `reward_banner` description corroboration.
- **Default mode unchanged:** `GK_ACCOUNT_GUARD` remains `shadow` by default.

## Verification / Replay Results

### `tools/agent/replay_account_guard.py --shadow-run` (Before → After)

| Run | Mode | Recorded | Checked | Unscored | Denied (Before → After) |
|---|---|---:|---:|---:|---:|
| `20270101-043601` (葛城リーリヤ【白線】) | denials | 6 | 6 | 0 | **6 → 0** |
| `20270101-053951` (葛城リーリヤ【白線】) | denials | 10 | 2 | 8 (`missing_internal_target`) | **2 → 0** |
| `20270101-025408` (藤田ことね【ガラクタロード】) | denials | 3 | 1 | 2 (`missing_or_reused_input`) | **1 → 0** |
| **Combined (3 runs)** | **denials** | **19** | **9** | **10** | **9 → 0** |
| **Combined (3 runs)** | **`--include-allowed`** | **184** | **137** | **47** | **14 → 5** |
| Wave 76M Kanae + Kotone Sekaiichi (non-regression) | `--include-allowed` | 661 | 566 | 95 | **39 → 30** |

The 5 remaining `--include-allowed` denials on `043601` are originally-allowed live taps whose archived pre-detector scenes lacked `支給ボックス` (×4) or zoomed `Vi.レッスン` (×1). All 10 unscored internal `auto_memory_finish` denial shapes (`生成` on `MEMORY`, `TAP` on `コンテスト` / sparkle reveals, and `<` carousel arrow) are covered by explicit positive and negative unit tests in Rust and Python.

### Test Suites

- `nice -n 10 env GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 cargo test -p gk-produce-ui`: **209 passed, 0 failed** (42 unit + 57 guard + 85 screen + 25 training_receipt).
- `pytest -q server/tests/agent/test_account_guard.py server/tests/agent/test_produce_guard.py server/tests/agent/test_memory_finish.py server/tests/agent/test_account_guard_replay.py`: **290 passed, 0 failed** (plus `test_ocr_norm.py` and `test_final_retry.py`: **396 passed, 2 skipped, 0 failed**).
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean (0 errors).

## Next Steps

- Capture another full live shadow run after `gk-py` release rebuild to confirm live shadow denials drop near zero on `post_produce` `auto_memory_finish` and W17 `相談` before considering `GK_ACCOUNT_GUARD=enforce`.
