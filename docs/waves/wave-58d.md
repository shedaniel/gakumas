# Wave 58D — Pure-Python Zero-Score-Loss Setup Speedup (`memory_thumbnail.py` & `slot20.py`)

## 1. Goal

Eliminate `~11–17 minutes` of wasted live UI scanning per idol-switch produce setup in `server/gk/agent/memory_thumbnail.py` and `server/gk/agent/slot20.py` with strictly zero score loss, zero guard weakening, zero hardcoded card/item/idol names or coordinates, and zero Rust changes.

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/speedup-setup-scanning`).

## 3. Key Changes

- **`server/gk/agent/memory_thumbnail.py` (`reference`):**
  - Preserved exact `c.get("name") == name` lookup first; when absent and `name` ends with `+` or `＋`, falls back to matching `name.rstrip("+＋")` (e.g. `届いて！+` resolves to `届いて！` in `zukan.json` instead of returning `None` and disabling thumbnail shortlisting).
- **`server/gk/agent/slot20.py` (`_identify_memory` & `write_memories`):**
  - Added optional `target_idx: int | None = None` to `_identify_memory(...)` and passed `target_idx=target["idx"]` from `write_memories`.
  - After computing `cands` from header page 1, returns `None` immediately without flipping to header page 2 (`›` / `‹`) whenever `target_idx is not None and all(m["idx"] != target_idx for m in cands)`.
  - Preserves full header page 2 ability verification whenever `len(cands) > 1` and `target_idx` is in `cands` (or `target_idx is None`), plus all plan guards and `決定` checks.
- **`server/gk/agent/slot20.py` (`equip_challenge`, `_top_challenge_target`, `_challenge_catalog`):**
  - Added `_top_challenge_target(recommended, stat_order, exclude)` to determine the single highest-priority Challenge P-item guaranteed to win `choose_challenge_items` if present in the slot.
  - Added initial-open fast-path in `equip_challenge`: reads the currently-selected detail panel first; if it already matches the top target and `決定` is `dim`, cancels cleanly (`キャンセル`) with 0 scrolls and 0 row taps (and if `決定` is active, equips directly after exact detail-panel verification).
  - Updated `_challenge_catalog(p, *, stop_on=top)` to return `(names, p)` and stop immediately on a single pass once `stop_on` is selected in the detail panel, eliminating redundant second-pass rescans while keeping exact detail-panel verification and all Wave 52A (`_challenge_picker_rows` mixed `button`+`text` + `kind="icon"` title) fixes intact.
- **`server/tests/agent/test_slot20.py`:**
  - Added self-contained unit tests covering `memory_thumbnail.reference()` `+`/`＋` fallback (exact match precedence, unknown/bare `+` returning `None`), `_identify_memory(..., target_idx=...)` 0-flip early exit vs page-2 verification, and `equip_challenge` already-equipped fast-path + single-pass stop.

## 4. Verification Results

- **Targeted pytests:**
  - `tests/agent/test_slot20*.py` + `tests/agent/test_memory_thumbnail.py`: **63 passed, 1 skipped**.
- **Hygiene & policy checks:**
  - `python3 tools/check_policy_tags.py`: clean.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python).

## 5. Next Steps

- Integrate into `main` and verify wall-time reduction on the next idol-switch live produce setup.
