# Wave 73B — Fix upgraded card `+++` lift title verification (`title unavailable for 元気な挨拶+`)

## 1. Goal

Diagnose and fix the Speedrun Idol #3 (`篠澤広【光景】`) W18 Final Exam Turn 11 pause:
`Failed: battle observation still unstable after two refreshes: title unavailable for 元気な挨拶+`.

## 2. Commit SHA

- Branch: `t3/wave-73b-lift-title-unavailable`
- Commit: `pending` (Stage 1 code fix `99e07917`, amended with tests + wave docs)

## 3. Root Cause & Key Changes

- **Root cause:** On W18 Final Exam Turn 11, `元気な挨拶+` carried two custom/support-card `+` badges, so its lifted tooltip title OCR'd cleanly as `元気な挨拶+++` (score `0.993`–`0.995`) inside the detected tooltip panel `(71, 439, 398, 189)` across all three lift attempts (`篠澤広【光景】-produce-final-1798656348.lift-{1798656560952412188,1798656570768572339,1798656580630948587}.{jpg,json}`). Because `ocr_norm.collapse_double_plus()` only collapses `++` → `+`, `_card_titles_match()` rejected `元気な挨拶+++` against `元気な挨拶+`, causing `lift_verdict()` to return `"unknown"` and `recovered_lift_x()` to return `None`, tripping `invalidate_read("title unavailable for 元気な挨拶+")` after two refreshes.
- **Key changes (pure Python, zero Rust changes, zero hardcoded card names or coordinates):**
  - [server/gk/agent/road.py](../../server/gk/agent/road.py): Updated `_card_titles_match()` to accept exact `exp_key + "++"` only when `exp_key` is already upgraded (`exp_key.endswith("+")`, not `++`, non-empty base) and `obs_key` is not another canonical card (`resolve.rules_canonical("card", obs_key) is None`). This keeps `lift_verdict()`, `selected_label()`, `recovered_lift_x()`, and `exact_lift` consistent while staying strictly fail-closed on unupgraded targets, 4+ trailing pluses, `+++` combined with dropped decorative symbols (Wave 72E invariant), symbol-only noise, and wrong cards.
  - [server/tests/agent/test_lift_similarity.py](../../server/tests/agent/test_lift_similarity.py): Added `test_wave73b_triple_plus_upgraded_card_lift_and_fail_closed` covering unit tests, `select_card()` first-read verification, fail-closed negatives, and read-only replay of all 3 saved Hiro W18 T11 `.lift-*.{jpg,json}` artifacts.

## 4. Verification

- Targeted pytest (`test_lift_similarity.py`, `test_battle_targets.py`, `test_road.py -k test_wave72e`, `test_ocr_norm.py`): all passing.
- Saved-frame replay of all 3 Hiro W18 T11 `.lift-*.{jpg,json}` captures: tooltip `(71, 439, 398, 189)` + title `元気な挨拶+++` verifies `"ok"` for `元気な挨拶+`, `"unknown"` for unupgraded `元気な挨拶`, and `"wrong"` for `リスタート`.
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## 5. Next Steps

- Resume Hiro W18 Final Exam Turn 11 (`resume_exam`) and continue Speedrun Idols #4–#9.
