# Wave 44C: Equipped Challenge P-Item Slot Detection on `2.サポート選択`

## 1. Goal

Fix the Run #13 (`2.サポート選択`) setup stop:
`slot 20 setup: no Challenge P-item panel (通常・SPレッスン上限 / slots) on this setup step`
when all 3 Challenge P-item slots are already equipped (for example `+20` items showing `通常・SPレッスン上限 合計+60` and `④20` / `↑20` badges right of the anchor), so `equip_challenge` can tap all 3 slots to upgrade them to `+30` (or keep them cleanly when `決定` is `dim`).

## 2. Commit SHA

See `git log -1 -- docs/waves/wave-44c.md` (committed on branch `t3/challenge-slot-detection`).

## 3. Key Changes

- **[server/gk/agent/slot20.py](../../server/gk/agent/slot20.py):**
  - Added `_equipped_challenge_slots(scene, anchor)` and `_CHALLENGE_BADGE_RE` to detect all 3 equipped Challenge P-item slot centres right of the `通常・SPレッスン上限` anchor from OCR bonus badges (`④20`/`↑20`/`+20`/`④30`/`↑30`/`+30`, matched on raw whitespace-stripped text before NFKC so circled digits like `④` are not folded to `4`) and `tile` (`class == "item"`) elements, clustered by `cx` and validated for regular 3-slot spacing.
  - Extended `challenge_slots_from_frame(frame, anchor)` (via shared `_extract_slot_squares` / `_centres_from_squares` helpers) to fall back from dark empty-slot squares (`median luminance < 80`, right-anchored) to bright-framed equipped item tiles (`90th-percentile luminance > 170`, left-anchored), keeping all geometry anchor-relative and scale-free with zero hardcoded pixel coordinates.
  - Wired `challenge_panel(scene, frame)` to check numbered empty buttons (`"1"`, `"2"`, `"3"`), then `_equipped_challenge_slots(scene, anchor)`, then `challenge_slots_from_frame(frame, anchor)`.
- **[server/tests/agent/test_slot20.py](../../server/tests/agent/test_slot20.py):**
  - Added `test_challenge_panel_detects_equipped_slots_from_scene_and_frame` replaying the exact live parked Run #13 `2.サポート選択` scene (`合計+60`, `④20` + `tile`), verifying `↑30`/`+30`/`④30` badge variants, synthetic bright-framed equipped tiles, and `/tmp/run13_ume_end.jpg` at `1×` and `2×` scale.

## 4. Verification / CRN Results

- **Live parked scene replay (`GET /api/scene` + `/tmp/run13_ume_end.jpg`, read-only):**
  - `challenge_panel(scene)` → `total=60`, `slots=((0.6195, 0.4974), (0.7472, 0.4974), (0.8862, 0.4974))`
  - `challenge_panel(anchor_only, frame)` (1× and 2×) → `total=60`, `slots=((0.6185, 0.4974), (0.7519, 0.4974), (0.8852, 0.4974))`
- **Unit tests:** `pytest server/tests/agent/test_slot20.py -q` → `57 passed`
- **Policy & hygiene checks:** `python3 tools/check_policy_tags.py` (`79 policy IDs match the decision policy`), `git diff --check` clean.

## 5. Next Steps

- Orchestrator integrates `t3/challenge-slot-detection`, restarts `gk-actions` if needed, and resumes Run #13 through the guarded controller to verify live `+20 → +30` Challenge P-item slot inspection/upgrade on `2.サポート選択`.
