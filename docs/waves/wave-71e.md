# Wave 71E — Fix `setup_wizard` (`1.アイドル選択`) idol match poisoned by misclassified signature tile & OCR'd `次` button

## Goal

Fix Live Run #30 Step 236 (`20261230-024214-初-legend-藤田ことね_ガラクタロード_`) pausing 4× with `wait_idol: need an unambiguous matching idol card` on `1.アイドル選択` when `[ガラクタロード] 藤田ことね` (`i_card-fktn-3-018`) is already selected, and cleanly anchor the `次へ` primary button even when PP-OCR drops `へ` (`次`).

## Commit SHA

`pending` (branch `t3/wave-71e-setup-idol-match`, pure Python — zero Rust changes)

## Root Cause

1. **Unconditional signature-tile merge poisoning exact OCR header matches:** On `/tmp/run30_kotone_paused1_scene.json`, header OCR unambiguously matched `"[ガラクタロード]"` + `"藤田ことね"` to `i_card-fktn-3-018` (`藤田ことね【ガラクタロード】`). However, `_parse_step1_idol_header()` unconditionally called `_resolve_step1_idol_from_signature_tiles(v, set())` (passing an empty `known_char_norms=set()` instead of `hdr.known_chars`) and merged its result into `matches`. Because `[ガラクタロード] 藤田ことね`'s new signature skill card icon (`夢みたいな現実`) was not yet in the tile template bank, the tile matcher produced a low-confidence false positive (`score=0.497`, `"私を超えて"` → `i_card-jsna-3-015`, `十王星南【赤裸々】`). That turned `len(matches)` from `1` into `2`, causing `_parse_step1_idol_header()` to return `None`. Meanwhile `_step1_idol_uncatalogued_contradicts()` saw `ガラクタロード` matching the target and also returned `None`, leaving `scout_scene()` in `wait_idol`.
2. **Dropped `へ` on `次へ` button (`次`):** On the same frame, PP-OCR read the center primary `次へ` button (`box=[0.3259, 0.8229, 0.35, 0.0583]`, `state="primary"`) as `"次"`. `setup_wizard` only searched `_find_any(v, ("次へ",), ...)` before falling back to synthesizing an unanchored `El("button", ..., "次へ")` between `育成情報` and `編成詳細` (which loses the real button's `state="dim"` / `"primary"` and fails `_anchored_tap()`).

## Key Changes

- [`server/gk/agent/produce.py`](../../server/gk/agent/produce.py):
  - Updated `_parse_step1_idol_header()` so signature tiles (`_resolve_step1_idol_from_signature_tiles(v, set(hdr.known_chars))`) are used strictly as a fallback when header OCR finds no exact match (`if not matches:`), filtered by `hdr.known_chars`, and gated so a fallback tile cannot contradict an explicit bracketed card title in `hdr.bracketed_cards`.
  - Extracted anchor-derived `_find_setup_next_el(v)` (zero hardcoded coordinates) to match a unique `"次"` button anchored relative to `育成情報` / `編成詳細` (or unique `state="primary"` when side anchors are absent) before falling back to midpoint synthesis, preserving real button `state` and `_anchored_tap() == True`.
- [`server/tests/agent/test_produce.py`](../../server/tests/agent/test_produce.py):
  - Added `test_wave71e_setup_wizard_matches_garakuta_road_kotone_and_fail_closed` replaying `/tmp/run30_kotone_paused1_scene.json` (plus inline exact fixture) in `tmp_path` (`scout_scene` + `produce_play` advancing to `2.サポート選択`, `_anchored_tap == True`, `ProduceGuard.check_tap == "allow"`) and verifying fail-closed negatives (`[ガラクタロード] 月村手毬`, `[世界一可愛い私] 藤田ことね`, characterless `[ガラクタロード]` + misclassified tile, uncatalogued Kotone card + same-character tile, and dimmed `"次"` state preservation).
  - Updated Wave 67D uncatalogued-card tests to use a genuinely uncatalogued card title (`[未収録の未来カード]`) now that `藤田ことね【ガラクタロード】` is catalogued in masterdata (`362c7b01`), while preserving `/tmp/run26_meta_paused_scene.json` replay.

## Verification

- Isolated replay of `/tmp/run30_kotone_paused1_scene.json`: `detected_card_id="i_card-fktn-3-018"`, `recommendation={"action": "setup_next", "step": "step1_idol"}`, `planned_tap={"label": "次", "point": [0.5009, 0.85205], ...}`, `_anchored_tap == True`, `ProduceGuard.check_tap == "allow"`.
- Targeted pytest (`test_produce.py`, `test_shop_resume.py`, `test_wave58e_ux_speed.py` `-k "step1_idol or wave67d or wave71e or exact_setup_identity"`): **`19 passed`**.
- `python3 tools/check_policy_tags.py`: **`81 policy IDs match the decision policy`**.
- `git diff --check`: clean.

## Next Steps

- Integrate `t3/wave-71e-setup-idol-match` and resume Live Run #30 (`藤田ことね【ガラクタロード】`) from `1.アイドル選択`.
