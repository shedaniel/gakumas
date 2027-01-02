# Wave 78Q — Fix Missing `item_spec` Regression in `server/gk/exam/rules/items.json`

## 1. Goal

Diagnose why commit `362c7b01` regenerated `server/gk/exam/rules/items.json` without `item_spec` fields (breaking `server/tests/exam/test_pitems.py`, `web/src/components/Inventory.tsx:92`, `web/src/views/Zukan.tsx:497`, and previously `web/tests/inventory.test.mjs`), fix the root cause in the rule DB compiler/CLI so it fails closed when the Rust P-item parser is unavailable, regenerate `items.json`, and add regression tests.

## 2. Commit SHA

Report commit (branch `t3/wave-78q-items-json-item-spec`).

## 3. Root Cause

- In `server/gk/exam/compiler.py`, `item_parser()` silently caught `RuntimeError` from `_rust.load()` and returned `None`, while `item_description()` silently returned `None` (or omitted `challenge_path`) if `gk_py` was unbuilt or lacked `parse_p_item` / `p_item_challenge_path`.
- That graceful fallback was intended only for live host rolling updates on runtime `compile_stage()` / `resolve.py`, **not** for offline rule-DB generation.
- Neither `tools/exam/compile_rules.py` nor `compiler.compile_master()` / `compiler.compile_catalogue()` checked that `gk_py` exposed `parse_p_item` and `p_item_challenge_path` before compiling and overwriting `server/gk/exam/rules/items.json`.
- When commit `362c7b01` (Wave 71A, masterdata `41a909ee`) ran `tools/exam/compile_rules.py` without a discoverable `libgk_py.so`, `compile_item()` silently emitted `0/815` `item_spec` entries (down from `331/777` in `362c7b01^`), downgrading 75 supported map/Challenge items from `ok` to `partial` (`ok 459, partial 356`) with `{"do": "unknown", ...}` rules.

## 4. Key Changes

- **Fail-closed Rust P-item parser requirement (`server/gk/exam/compiler.py`):**
  - Added shared `require_item_parser()` helper verifying both `gk_py.parse_p_item` and `gk_py.p_item_challenge_path` and raising `RuntimeError` with rebuild instructions if either is missing or `gk_py` is not built.
  - Added `require_parser: bool = False` to `item_description()` and `compile_item()` (preserving rolling-update tolerance for runtime callers) and `require_parser: bool = True` to `compile_master()` (checked up front whenever items exist) and `compile_catalogue()`.
- **Fail-closed CLI & shared helper reuse (`tools/exam/{compile_rules,pitem_coverage,mastercheck}.py`):**
  - `tools/exam/compile_rules.py` now calls `require_item_parser()` before reading or writing any rule files (exiting non-zero without touching existing JSON if `gk_py` is unavailable) and prints the `item_spec` count alongside `ok / partial / override`.
  - `tools/exam/pitem_coverage.py` and `tools/exam/mastercheck.py` reuse `require_item_parser()` (and `mastercheck.check_items` passes `name` + `require_parser=True` to `compile_item`).
- **Regenerated `server/gk/exam/rules/items.json`:**
  - Ran `tools/exam/compile_rules.py` with `GK_DATA=/media/gakumas/data` and `gk_py` loaded: `items: 815 — ok 534, partial 281, override 0, item_spec 335` (`+75` `ok`, `+335` `item_spec`; zero diff to `cards.json` and `drinks.json`).
- **Regression tests (`server/tests/exam/test_pitems.py`, `web/tests/inventory.test.mjs`):**
  - Added `test_checked_in_items_json_preserves_item_spec`, `test_regenerating_items_preserves_item_spec_and_fails_closed`, and `test_compile_rules_cli_fails_closed_without_overwriting` in `server/tests/exam/test_pitems.py`.
  - Added checked-in `server/gk/exam/rules/items.json` Zod `RuleDb` / `ItemSpec` / `StageItem` verification in `web/tests/inventory.test.mjs` (covering `Inventory.tsx:92` and `Zukan.tsx:497`).
- **Docs (`docs/architecture.md`, `docs/setup.md`):** Documented the fail-closed `require_item_parser()` contract for offline DB compilation and updated the Exam rule DB runbook.

## 5. Verification Results

- **Fail-closed CLI check (no `gk_py`):** `tools/exam/compile_rules.py` exited 1 with `cannot compile rules/items.json without Rust P-item parser: gk_py extension not built...` without modifying files.
- **Python exam tests:**
  - `pytest server/tests/exam/test_pitems.py`: **26 passed, 0 failed** (was 16 failed, 7 passed).
  - `pytest server/tests/exam/test_{pitems,rules,rule_views,resolve,signature}.py`: **1,133 passed, 0 failed**.
- **Master / coverage audits:**
  - `tools/exam/mastercheck.py --items`: **0** rule/`item_spec` mismatches (only 5 documented OCR-only zukan leftovers with no master item).
  - `tools/exam/pitem_coverage.py`: **0** `stale name DB` entries (down from 332; only the 21 unmodeled `41a909ee` `refine`/TOPS/H.I.F items remain `unknown`).
- **Web Console (`web/`):** `pnpm typecheck` (**0 TS errors**) + `pnpm test` (**53/53 passed**, including checked-in `items.json` `ItemSpec`/`StageItem` contract test).
- **Rust (`cargo test`):**
  - `cargo test -p gk-rules`: **9 passed, 0 failed** (`2` lib + `7` `load_real_rules`, incl. `real_items_json_deserializes_100_percent`).
  - `cargo test -p gk-exam`: **128 passed** (`36` lib + `4` `impression_card_mod` + `5` `intra_turn` + `2` `logic_split_bench` + `47` `parity` + `33/34` `search_tests` + `1` `signature`; `5` ignored); `search_tests::distill_incremental_base_matches_raw_single_across_battles` had a pre-existing unrelated debug float-tolerance failure (`max_abs_diff = 1.335e-5` vs `1e-5`, which loads `cards.json` only and never reads `items.json`).
- **Hygiene:** `python3 tools/check_policy_tags.py` (`89 policy IDs match`), `git diff --check` clean.

## 6. Next Steps

- Merge branch `t3/wave-78q-items-json-item-spec` after Critic review and restart `gk-gateway` when convenient so `/api/exam/rules` serves the restored `item_spec` entries to `Inventory` and `P図鑑`.
