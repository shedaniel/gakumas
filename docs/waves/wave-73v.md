# Wave 73V — Fix `week_schedule` `icon`/`text` Jitter in `terminal.scout`

## Goal

Fix the Speedrun Idol #8 (`姫崎莉波【L.U.V】`, W4 `week_schedule`) pause where `produce-play` failed with `Failed: campaign offer changed during calculation` after 1 re-plan attempt (`20261231-010010-初-legend-姫崎莉波_L_U_V_.jsonl`, evidence scenes 64/66/68/70/72, `/tmp/speedrun_paused47.{jpg,json}`).

## Commit SHA

`pending` (amended locally on `t3/wave-73v-week-schedule-offer-jitter`)

## Root Cause

Comparing pre-simulation and post-simulation `week_schedule` scenes in evidence `events.jsonl` revealed two coupled bugs triggered when perception alternates between emitting a schedule tile as a `text` label strip vs a full-tile `icon` box:

1. **Unordered `ws.options` permuted `terminal.activity` cache keys:** In scenes 64/70/72 (`scene-014/017/018.jpg`), `Vi.レッスン` was emitted as `text [0.6278, 0.8292, 0.1870, 0.0271]` after `Vo.レッスン` and `Da.レッスン`. In scenes 66/68 (`scene-015/016.jpg`), perception grouped `Vi.レッスン` into `icon [0.6296, 0.7510, 0.1852, 0.1052]`, which appears *before* `text` elements in `scene.elements`. Because `produce.parse_week_status()` preserved raw `v.elements` order, `ws.options` permuted between `[Vo, Da, Vi]` and `[Vi, Vo, Da]`, causing `64 -> 66/68` to miss cache (`campaign inputs changed during calculation`, triggering replan 1/2) and then `68 -> 70/72` to hit scene 64's cached `[Vo, Da, Vi]` entry and fail `_keys_equivalent()`.
2. **Vertical centre shift between `icon` and `text` on the same tile exceeded `0.03`:** For the exact same `Vi.レッスン` tile (`|dx| = 0.0009`), the `icon` box centre (`y = 0.8036`) and bottom `text` label centre (`y = 0.8427`) differ by `|dy| = 0.0391 > 0.03`, failing `terminal._same_planned_tap()`.

## Key Changes

- [server/gk/agent/produce.py](../../server/gk/agent/produce.py) (`parse_week_status`): Deterministically sort `options` by `(round(o.point[0], 2), round(o.point[1], 2), o.kind, o.stat or "")` so `icon`/`text` element-kind jitter cannot permute `ws.options` or `terminal.activity` cache keys.
- [server/gk/agent/terminal.py](../../server/gk/agent/terminal.py) (`_same_planned_tap`): Keep `dx <= 0.03` and `_tap_labels_match(..., screen=report["screen"])` strictly enforced everywhere, and allow `dy <= 0.07` exclusively on `week_schedule` (all other screens remain `dy <= 0.03`) to cover full-tile `icon` vs bottom `text` label centre jitter on the same tile.
- [server/tests/agent/test_terminal.py](../../server/tests/agent/test_terminal.py): Added `test_wave73v_week_schedule_icon_text_jitter_order_and_same_tap` and `test_wave73v_terminal_scout_replay_week_schedule_icon_text_jitter` (`tmp_path`-isolated saved-frame replay + negative fail-closed tests for horizontal shift, large vertical shift, label mismatch, non-`week_schedule` screens, malformed points, and genuine offer swaps).

## Verification / CRN Results

- Live saved-frame replay (`campaign_state.restore(..., expected_id="20261231-010010-初-legend-姫崎莉波_L_U_V_")` + evidence scene 68 `icon` `Vi.レッスン` → `/tmp/speedrun_paused47.{jpg,json}` `text` `Vi.レッスン`, and scene 64 → scene 66): both converged on the first fresh check with **0 replans** and `ProduceGuard().check_tap(...)["decision"] == "allow"`.
- `pytest server/tests/agent/test_terminal.py -k "wave73v or offer_changed or same_planned_tap or week_schedule"`: passed.
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps

- Resume Speedrun Idol #8 (`姫崎莉波【L.U.V】`) via `produce-play --resume`.
