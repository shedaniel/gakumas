# Wave 70R — Fix W14 `week_schedule` `campaign offer changed during calculation` on `Vi.レッスン` / `Viレッスン` OCR dot jitter (Run #29)

## 1. Goal

Root-cause and fix Live Run #29 (`20261229-231334-初-legend-氷渡香名江_メタモルフォーゼ_`) stopping on W14 `week_schedule` with `Failed: campaign offer changed during calculation` immediately after `campaign simulation W14 to W18` (`08:30:31`).

## 2. Commit SHA

`pending` (branch `t3/wave-70r-week-schedule-offer-changed`)

## 3. Root Cause & Key Changes

- **Exact root cause (`events.jsonl` `seq 3267` vs `seq 3270`):**
  - Pre-simulation frame (`seq 3267`, `ts=1798587010.33`) and post-simulation fresh frame (`seq 3270`, `ts=1798587030.99`) had identical `week=14`, `stamina=30/30`, `p_points=540`, `stats={vo: 1251, da: 490, vi: 1131}`, identical SP badges (`Vo` SP, `Da`, `Vi` SP), identical terminal cache key (`before == session["keys"]`, `1` cache entry), and identical planned tap coordinates (`[0.7232, 0.8443]` vs `[0.7240, 0.8438]`, diff `<= 0.0008`).
  - Under live `deals=16`, `terminal.activity` chose `index=2` (`Vi` SP lesson, `mean_grade=22719.25`). Between the two frames, PP-OCR dropped the decorative dot `.` in `Vi.レッスン` → `Viレッスン` (while 3D idol background motion made `static_safe` False).
  - In `server/gk/agent/terminal.py`, `_tap_labels_match(before_label, after_label, screen="week_schedule")` only checked exact `_norm_tap_label` equality (`'VI.レツスン' != 'VIレツスン'`), setting `same_tap = False` and raising `Failed("campaign offer changed during calculation")` even though the offer, cache key, screen, and anchored tap coordinates were unchanged.
- **Key changes (pure Python, zero Rust changes, zero hardcoded coordinates/names):**
  - `server/gk/agent/terminal.py`: Added strictly fail-closed `_WEEK_SCHEDULE_LESSON_LABEL_RE` and `_week_schedule_label_canonical(label)` wired into `_tap_labels_match(..., screen="week_schedule")`. Maps benign `week_schedule` tile OCR punctuation/kana variants (`Vo`/`Da`/`Vi` + optional `[.・。,:･]` + `レッスン`/`レッス`, full kana lesson names, `おでかけ`/`お出かけ`, `追い込みレッスン`/`おいこみレッスン`) to strict canonical tokens (`lesson:VO|DA|VI`, `outing`, `oikomi`), returning `None` (fail closed) on any other label, different stat/action kind, extra digits/text, or non-`week_schedule` screen.
  - `server/tests/agent/test_produce.py`: Added `test_wave70r_week_schedule_tap_label_matching_and_fail_closed` (positive variants, fail-closed negatives across stats/actions/screens/spend text, and end-to-end `terminal.scout` positive + fail-closed checks) and `test_wave70r_run29_w14_saved_frame_replay` (isolated `tmp_path` replay of `/tmp/run29_meta_paused4_scene.json` + `.jpg` with Run #29 state verifying `week_schedule` plans anchored `Viレッスン` with `ProduceGuard.check_tap == "allow"`).

## 4. Verification / CRN Results

- Targeted pytest:
  - `server/tests/agent/test_produce.py -k "wave70r"`: `2 passed` (incl. isolated Run #29 W14 saved-frame replay with `ProduceGuard.check_tap == "allow"`).
  - `server/tests/agent/test_terminal.py -k "offer or label or scout"`: `7 passed`.
- Policy tags: `python3 tools/check_policy_tags.py` -> `81 policy IDs match the decision policy`.
- Whitespace/diff hygiene: `git diff --check` clean.

## 5. Next Steps

- Integrate onto `main` and resume Live Run #29 through the guarded controller on W14 `week_schedule`.
