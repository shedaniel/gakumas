# Wave 58L — Fix post-Midterm passive P-item toast wait cap & duplicate `pitem_popup` cue (Run #17 W10)

## 1. Goal

Diagnose and fix Live Run #17 (`20261227-025810-初-legend-葛城リーリヤ_Agitato_`) stopping safely at W10 step 50 (`screen=popup_reward`, `action=wait_reward_transition`, `cues=["pitem_popup", "pitem_popup"]`) right before the post-Midterm 3-choice P-item picker (`受け取るPアイテムを選んでください。`, `受け取る`, `はつぼしメダル(橙)`, `ガラスはつみ（橙)`, `はつぼし記章`), and verify read-only replay on the paused frame/scene.

## 2. Commit SHA

`pending` (updated upon commit on branch `t3/fix-pitem-picker-classification`)

## 3. Root Cause & Key Changes

### Root Cause
1. **Premature `UNKNOWN_HUD_MAX_RETRIES = 10` cap on chained passive trigger toasts (primary):**
   - At steps 38–40 (`1798340710.16`–`1798340714.95`), post-Midterm `メモリー効果` granted 3 skill cards (`至高のエンタメ+`, `魅惑のパフォーマンス+`, `国民的アイドル+`), triggering a multi-toast chain of passive `スキルカード獲得時` and `試験終了時` banners.
   - Steps 41–50 (`1798340716.85`–`1798340726.06`, spanning **9.21 s** across 10 consecutive polls) legitimately classified as `popup_reward` (`wait_reward_transition`, `"passive P-item trigger toast"`). At step 50, `settling_streak` hit `UNKNOWN_HUD_MAX_RETRIES = 10` in `produce_play()` (`server/gk/agent/produce.py`) and stopped safely while the passive toast chain was still playing.
   - By `1798340740.08` (14 s after step 50), the passive toast chain finished on its own and transitioned to the post-Midterm 3-choice P-item picker captured in `/tmp/run17_agitato_w9b_scene.json` + `/tmp/run17_agitato_w9b_end.jpg`. Replaying that saved scene directly already classifies it as `drink_pick` (`cues: ["受け取るPアイテム"]`, `is_pitem=True`, `slot_count=3`), NOT `popup_reward`.
2. **Duplicate `"pitem_popup"` cue in Rust `classify.rs` (secondary):**
   - In `crates/gk-produce-ui/src/screen/classify.rs`, `has_pitem_reveal_context` cached `popup_hits.is_empty()` before line 1833 pushed `"pitem_popup"`, and the passive-toast fallback at line 2001 did not recheck `popup_hits.is_empty()`. Any toast matching both `PITEM_POPUP_TRIGGER_PHRASES` (e.g. `試験終了時`) and `PASSIVE_TOAST_TRIGGER_PHRASES` (e.g. `終了時、`) therefore emitted duplicate `cues: ["pitem_popup", "pitem_popup"]` (observed at Run #17 steps 49–50).

### Key Changes (**Rust modified — rebuild `libgk_py.so`**)
- [crates/gk-produce-ui/src/screen/classify.rs](../../crates/gk-produce-ui/src/screen/classify.rs): Guarded the passive-toast `pitem_popup` fallback with `popup_hits.is_empty()` so `popup_hits` never emits duplicate `"pitem_popup"` cues.
- [server/gk/agent/produce.py](../../server/gk/agent/produce.py): In `produce_play()`, gave `passive_toast_wait` (`screen == "popup_reward"` and `rec_action == "wait_reward_transition"` with `reason` in `("passive P-item trigger toast", "end-of-lesson support stat-up banner")`) the `IN_PRODUCE_TRANSITION_MAX_RETRIES` (24 polls ≈ 20–22 s) budget already used for multi-stat/rank-up in-produce animations, while keeping other settling waits at `UNKNOWN_HUD_MAX_RETRIES` (10), non-wait no-tap streaks at `NO_PLANNED_TAP_MAX_STREAK` (4), and passive toast waits strictly fail-closed at 24 polls.
- [crates/gk-produce-ui/tests/screen_tests.rs](../../crates/gk-produce-ui/tests/screen_tests.rs): Added `post_midterm_pitem_picker_and_deduped_passive_toast` verifying the saved Run #17 W10 3-choice P-item picker (standalone and with a lingering `試験終了時、ビジュアル上昇+11` toast) classifies as `DrinkPick` (`受け取るPアイテム`, `is_pitem=true`, `slot_count=3`), while a genuine passive P-item trigger toast still classifies as `PopupReward` with a single deduplicated `["pitem_popup"]` cue.
- [server/tests/agent/test_reward_transitions.py](../../server/tests/agent/test_reward_transitions.py): Added `test_post_midterm_passive_toast_chain_exceeding_10_polls_advances_to_pitem_picker` verifying 12 consecutive passive toast polls advance cleanly to the 3-choice P-item picker (`select_pitem_slot`, `ProduceGuard.check_tap == "allow"`) and exceeding 24 consecutive passive toast polls stops safely with zero taps.

## 4. Verification / CRN Results

- **Read-only Run #17 W10 replay (`/tmp/run17_agitato_w9b_scene.json` + `/tmp/run17_agitato_w9b_end.jpg`):**
  - `inspect_produce_screen`: `kind='drink_pick'`, `cues=('受け取るPアイテム',)`, `parse_drink_offers`: `is_pitem=True`, `slot_count=3`.
  - Live-in-session (`ProduceState.from_dict`) and post-`campaign_state.restore("20261227-025810-初-legend-葛城リーリヤ_Agitato_")`: both classify as `drink_pick`, pick cleanly via `select_pitem_slot` (`deals=4`: `はつぼしメダル（橙）` `+628.28`; `deals=1`: `はつぼし記章`), and pass `ProduceGuard.check_tap == "allow"`.
- **Rust tests & release extension:**
  - `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui`: `182 passed, 0 failed` (`21` unit + `52` guard + `84` screen + `25` training_receipt).
  - `cargo build --release -p gk-py --lib`: succeeded.
- **Python tests & hygiene:**
  - `pytest server/tests/agent/test_reward_transitions.py -k "post_midterm_passive_toast_chain or passive_toast or pitem_popup"`: `1 passed`.
  - `pytest server/tests/agent/test_produce_screen_rust.py`: `57 passed`.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.

## 5. Next Steps

- Rebuild `libgk_py.so` on the live host before resuming Run #17 (`20261227-025810-初-legend-葛城リーリヤ_Agitato_`) from the paused post-Midterm 3-choice P-item picker.
