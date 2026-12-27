# Wave 60I: Fix `初星黒酢` Live Battle Pile-Drink Detail & Full-Hand Refusal

## Goal
Root-cause and fix two live battle bugs hit with `初星黒酢` on Live Run #19 (`20261227-203212-初-legend-葛城リーリヤ_Agitato_`, W14 & W16 `Vi SPレッスン`):
1. Hard stop `Failed: 初星黒酢 slot 0: no available pile target or destination` on W16 T4 when the hand already held 5 cards (`HAND_MAX = 5`).
2. `P-drink 初星黒酢 detail rejected: enabled_use=True matched_title=False` on W14 T2/T3 & W16 T1/T2 despite valid `Pドリンク詳細`, `初星黒酢`, and primary `使う`.

## Commit SHA
`pending` (local commit on `t3/fix-pile-drink-target-validation`, not pushed)

## Root Causes & Key Changes
1. **Bug 1 — Full-hand / pre-tap pile-drink refusal (`server/gk/agent/road.py`)**:
   - **Root cause:** In `crates/gk-exam/src/engine.rs` (`HAND_MAX = 5`), `"hand_pick"` breaks without emitting a choice point when `s.hand.len() >= 5` (matching Gakumas rules — no Rust change needed). `Mirror.play_drink()` raised `Failed("初星黒酢 slot 0: no available pile target or destination")` before any tap, and `play_ranked_drink()` propagated it instead of withholding and replanning.
   - **Fix:** In `play_ranked_drink()`, check `d is not None and a in sim.legal_actions(m.s) and _pile_drink(d) and not forced and not sim.choice_points(m.s, a)` and update `_check_pile_drink_target()` to return `(pile_target, refusal_reason)` for pre-tap refusals (unsupported picker target or indistinguishable modified/custom copies in pile). When `road_produce` is active, `play_ranked_drink()` cleanly returns `withheld(reason)` (`road_drink_state="refused"`, `road_drink_stale=False`, zero taps, mirror untouched) so the battle loop adds the drink to `refused` and replans; genuine mirror/search desyncs (`consumed`, `stale`, `target missing from pile`) and all post-`使う` errors remain strictly fail-closed (`Failed`).
2. **Bug 2 — Pile-drink detail popup rejected for its own `選択` effect text (`server/gk/agent/road.py`)**:
   - **Root cause:** `_drink_modal_matches()` and `_drink_incomplete()` unconditionally rejected any detail modal containing `"選択"` (`not any("選択" in t for t in labels)`). Supported pile drinks (`初星黒酢`, `ほっと緑茶`) describe `山札か捨札にあるスキルカードを選択し、手札/保留に移動` in their own `Pドリンク詳細` sheet, causing 6/6 live `初星黒酢` detail scenes in Run #19's `events.jsonl` to fail with `matched_title=False`.
   - **Fix:** Extracted shared `_drink_allows_choice_desc(v, drink)` (zero hardcoded drink names/coords), which permits `"選択"` in `_drink_modal_matches()` and `_drink_incomplete()` **only** when the resolved drink is a `_supported_pile_drink(drink)`, no `決定` button is present, and `battle_targets.pile_picker_modal(v)` is `None`. Wrong drinks, non-pile drinks with `"選択"`, and any `決定`/pile-picker modal with `"選択"` remain strictly rejected.
3. **Tests (`server/tests/agent/test_road_drink_targets.py`)**:
   - Added positive and negative tests for live-produce pre-tap withholding (`full`, `empty`, `mixed_modified`) vs fail-closed mirror desync (`consumed`, `stale`, `stale_on_full`), and for `初星黒酢`/`ほっと緑茶` detail matching + `_drink_incomplete` vs wrong drink, non-pile drink with `選択`, and `決定` modal with `選択`.

## Verification / CRN Results
- **Rust modified**: No (pure Python).
- **Live Run #19 replay (`events.jsonl`, 9 `Pドリンク詳細` scenes)**: 6/6 `初星黒酢` scenes match `"初星黒酢"` (`True`) and reject `"初星ブーストエナジー"`/`"初星水"` (`False`); 3/3 `初星ブーストエナジー` scenes match `"初星ブーストエナジー"` (`True`) and reject `"初星黒酢"`/`"初星水"` (`False`).
- **Targeted pytest**: `server/tests/agent/test_road_drink_targets.py server/tests/agent/test_drink_recovery.py server/tests/agent/test_battle_inventory_live.py` → **86 passed, 8 skipped**.
- **Policy tags & whitespace**: `python3 tools/check_policy_tags.py` → `81 policy IDs match the decision policy`; `git diff --check` → clean.

## Next Steps
- Resume Live Run #19 (`20261227-203212-初-legend-葛城リーリヤ_Agitato_`) on W16 `Vi SPレッスン` T4 through the guarded controller.
