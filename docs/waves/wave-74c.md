# Wave 74C — Fix Icon-Prefixed P-Item Splash Shadowed as `week_schedule`

## Goal

Unblock Speedrun Idol #9 (`紫雲清夏【Tame-Lie-One-Step】`, Sense, W4, `20261231-041224-初-legend-紫雲清夏_Tame-Lie-One-Step_`), which paused safely with `stopped safely: screen=week_schedule had no planned tap 10 times` (`wait_schedule_ocr: merged schedule OCR box; reread`) on a support-card P-item acquisition splash over the dimmed `week_schedule` backdrop, with a clean, general, strictly fail-closed pure-Python fix (zero Rust changes, zero hardcoded pixel coordinates or idol/item names, zero DRY violations).

## Commit SHA

- `pending` (branch `t3/wave-74c-pitem-splash-over-schedule`)

## Root Cause

- Right after confirming `Da.レッスン` on W4 `week_schedule`, the support-card P-item reward splash for `お嬢様おでかけセット` appeared (`/tmp/speedrun_paused58.{jpg,json}`).
- Because `お嬢様おでかけセット` contains the schedule keyword `おでかけ`, Rust `gk_produce::inspect_produce_screen` classified the splash as `week_schedule` (`cues=('remaining_weeks', 'おでかけ')`).
- Wave 70F's `_is_shadowed_week_schedule_pitem_popup()` already handles this shadow, but `_find_pitem_reveal_banners()` called `resolve.rules_canonical("item", _clean(e.text))` directly without tolerating a 1–2 char leading OCR icon-glyph prefix (unlike `_resolve_card_from_banner_text()`).
- On `/tmp/speedrun_paused58_scene.json`, OCR read the P-item pouch icon beside the title as a 1-char prefix (`čお嬢様おでかけセット`), so `_find_pitem_reveal_banners()` returned `[]`, `_is_shadowed_week_schedule_pitem_popup()` returned `None`, and `scout_scene()` looped `wait_schedule_ocr` 10× until safe stop.

## Key Changes

- **`server/gk/agent/produce.py`:**
  - Extracted shared `_resolve_entity_from_banner_text(kind, text)` (reusing `_normalize_banner_text`) to resolve canonical `card` / `item` catalog entries while tolerating a 1–2 char leading OCR icon-glyph prefix when the stripped suffix resolves to a canonical entry of length `>= 2`.
  - Wired both `_find_pitem_reveal_banners()` (`"item"`) and `_resolve_card_from_banner_text()` (`"card"`) through `_resolve_entity_from_banner_text()` (eliminating duplication while preserving all fail-closed structural guards in `_is_shadowed_week_schedule_pitem_popup()`).
- **`server/tests/agent/test_produce.py`:**
  - Added `test_wave74c_icon_prefixed_pitem_splash_over_schedule_classifies_and_dismisses` (parametrized over 1-char `č` and 2-char `袋+` prefixes, with hermetic `tmp_path`-isolated `campaign_state.restore` + `scout_scene` + `ProduceGuard().check_tap == "allow"` replay and zero `/tmp` runtime dependency).
  - Added `test_wave74c_icon_prefixed_pitem_splash_fail_closed_negatives` (8 fail-closed negative cases: 3+ char garbage prefix, icon-prefixed merged schedule box, extra lower button, missing description, tile present, schedule prompt, bottom picker button, and danger/jewel text).

## Verification / Replay Results

- **Saved-frame replay** (`/tmp/speedrun_paused58_scene.json` + `campaign_state.restore(..., expected_id="20261231-041224-初-legend-紫雲清夏_Tame-Lie-One-Step_")`):
  - `inspect_produce_screen` → `kind="popup_reward"`, `cues=("pitem_popup",)`, `acquired_item="お嬢様おでかけセット"`.
  - `scout_scene` → `screen="popup_reward"`, `parsed={"item": "お嬢様おでかけセット"}`, `recommendation={"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "お嬢様おでかけセット"}`, `planned_tap={"label": "čお嬢様おでかけセット", "point": [0.50005, 0.6818], "reason": "dismiss reward popup (pitem_popup)"}`, `st.items` updated, `ProduceGuard().check_tap == "allow"`.
- **Unit tests & lint:** targeted pytest (`test_produce.py -k "wave74c or wave70f or pitem_popup"`, `test_produce_screen_rust.py`), `python3 tools/check_policy_tags.py`, and `git diff --check`.

## Next Steps

- Resume Speedrun Idol #9 via the guarded controller and run full test suite + independent Critic review before pushing.
