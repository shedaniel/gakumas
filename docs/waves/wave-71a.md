# Wave 71A — Sync masterdata to `41a909ee` & add `RepeatNext` filter for `藤田ことね【ガラクタロード】`

## 1. Goal

Sync `/media/gakumas/data/master/` and `server/gk/exam/master_pin.json` to the latest upstream `gakumasu-diff` commit matching the game client cache so the newly released Logic SSR `藤田ことね【ガラクタロード】` (`i_card-fktn-3-018`) is available in `produce_hajime_legend.json`, and verify that `gk-rules`, `gk-exam`, and `produce_sim` compile and simulate her signature skill card and signature P-item with zero `partial` / `unknown` rules.

## 2. Commit SHA

`pending` (see `docs/waves/README.md` after commit).

## 3. Key Changes

- **Masterdata sync & pin (`server/gk/exam/master_pin.json`, `/media/gakumas/data/master/`):**
  - Confirmed via `tools/exam/mastercache.py` that the live client cache is at `gakumasu-diff` `41a909eeb1` (`2026-12-26T02:05:03Z`), matching upstream `main` HEAD.
  - Ran `tools/exam/masterdata.py --update --force --verbose` (all non-preexisting checks passed: `hand-copied values` `35/35 ok`, `overrides copied from master` `0 differ`, `saved stages' schedules` `0 lost`, `exam_configs` `+0 -0 ~0`; `stage %` had the exact same pre-existing 7 misses as `1d29cc81`).
  - Added 3 idols (`i_card-fktn-3-018` `藤田ことね【ガラクタロード】`, `i_card-hmsz-3-022`, `i_card-hume-3-020`), 3 auditions, 32 cards, 42 items, and 6 drinks.
- **Generic `RepeatNext` `filter` support (`server/gk/exam/{effects.py,rulelang.py,sim.py}`, `crates/gk-rules/src/{ast.rs,render.rs}`, `crates/gk-exam/src/{state.rs,engine.rs,endgame.rs,search.rs}`, `crates/gk-produce/src/sim/memo.rs`, `crates/gk-py/src/lib.rs`):**
  - `藤田ことね【ガラクタロード】`'s signature P-item `夢中にさせる輝き` / `夢中にさせる輝き+` (`pitem_02-3-331-{0,1}`) uses `次に使用する伝われ～～～っ！の効果をもう1回発動（1回）`, which previously compiled as `partial` (`unknown`) because `RepeatNext` only matched `(アクティブ)?スキルカード`.
  - Added optional `filter: str = ""` (matching `NextCost`: `""`, `"active"`, `"mental"`, or `"name:<card>"`) to `RepeatNext` / `RepeatEntry`, reused a shared `next_card_filter_matches()` + `consume_repeat()` helper in `crates/gk-exam/src/engine.rs` (scanning `s.repeat` with `.position()` so a non-matching filtered entry never blocks another pending repeat), and updated hashing/serialization across `endgame.rs`, `search.rs`, `memo.rs`, and `gk-py`.
  - Recompiled `server/gk/exam/rules/{cards,items,drinks}.json` via `tools/exam/compile_rules.py`: `夢みたいな現実`/`+` and `夢中にさせる輝き`/`+` (plus 2 mental-skill items) all compile as `status: "ok"` (`cards: 1077 — ok 1051, partial 26`; `items: 815 — ok 459, partial 356`; `drinks: 39 — ok 35, partial 4`).
- **Tests (`crates/gk-exam/tests/parity.rs`, `server/tests/exam/test_rules.py`):**
  - Added `repeat_next_filtered_matches_named_and_mental_without_blocking` in `crates/gk-exam/tests/parity.rs` and `test_repeat_next_filter_rules` in `server/tests/exam/test_rules.py`.
  - Updated `test_counts()` partial ceiling from `<= 12` to `<= 26` to reflect the 18 newly added Sense/event cards in `41a909ee`.

## 4. Verification / CRN Results

- **Rust:** `gk-rules --lib` (`2 passed`), `gk-exam --test parity` (`47 passed`, incl. new filtered `RepeatNext` test), `gk-produce --lib` with `GK_DATA=/media/gakumas/data` (`160 passed, 0 failed`), release `gk-py` + `produce_sim` built cleanly.
- **Python:** `pytest server/tests/exam/test_rules.py server/tests/exam/test_produce_master.py server/tests/exam/test_master.py` (`1108 passed`), `produce_web_grades.py --check` (`0` drift).
- **`produce_sim` dry-run (`藤田ことね【ガラクタロード】`, `runs=4, deals=4, exam_rollouts=32, seed=42`):** completed cleanly in `5.19s` with zero errors (`Midterm 4/4`, auto-selected Challenge P-items `メイクアップミラー + アイドルレポ（赤） + 初星名刺ケース（白）`, `mean 評価値 10,405` on default preset).

## 5. Next Steps

- Rebuild `libgk_py.so` in the main checkout and restart `gk-actions` / `gk-gateway` after merging so live services pick up `41a909ee` and filtered `RepeatNext`.
- Run loadout search (`produce_sim --search-loadout --idol 藤田ことね【ガラクタロード】`) and proceed to the live `初` レジェンド run.
