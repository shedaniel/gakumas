# Wave 76P — Fix bonus exam resume setup guard and sunset shield mask

## Goal and commit

Fix `Failed: bonus exam checkpoint or shield changed during setup` at `server/gk/agent/road.py:4473` during W18 Final resume (`20270101-023231-初-legend-藤田ことね_ガラクタロード_`). Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76p.md`.

## Diagnosis

In run `20270101-023231-初-legend-藤田ことね_ガラクタロード_`, `exam_resume.verify` and `exam_checkpoint.verify_bonus` succeeded on W18 T14/15 (`turns_left=2`, `hp=29`, `score=78350`, `genki=2261`). Inside `resume_from_trace`, the first four clauses passed (`restored=True`, `source=="state_snapshot"`, matching trace name, unchanged `.state.json`). The failing clause was `not bonus.matches_hud(hud)`:

1. **Live run failure (`_wait_ready` settled on transient `score=None`):** After closing `所持スキルカード`, `wait_ready` read `seq 242` (`hud-005.jpg`, `score=78350`) and rejected pixel-confirm (`pixel_rej_roi_hand_moved`). Its follow-up read `seq 244` (`hud-006.jpg`) transiently dropped `score` (`score=None`) on remote OCR. Because `_wait_ready`'s exact-match `sig` omitted `score`, `genki`, and `genki_conflict` for Produce exams and `exam_observation.stable_subset` only checks disagreements across non-`None` values, `sig == last` returned `seq 244` with `score=None`. `BonusExam.matches_hud` then failed `state["score"] == hud.get("score")` (`78350 != None`).
2. **Offline paused-frame failure (Red-channel shield mask over sunset sky):** On `/tmp/live_paused10.jpg` (and W18 frames `hud-256.jpg`, `hud-258.jpg`, `hud-264.jpg`), both `ocr_regions` (`reg[5] == 2`) and `_shield_digit_counts` thresholded only the Red channel (`> 195`). The warm sunset sky (`R ≈ 205`, `B ≈ 130`) bridged the rightmost `'1'` of `2261` into the border at `level=195`, producing `_shield_digit_counts == [3, 4]` (`_SHIELD_COUNT_CONFLICT`) and `genki=None, genki_conflict=True`, which also fails `BonusExam.matches_hud`.

## Changes and verification

- **Produce exam settle signature (`road.py`, `exam_observation.py`):** Include `(score, genki, bool(genki_conflict))` in `_wait_ready`'s `sig` for Produce exams, prevent settling on `score=None` while an earlier valid score is in `loose`, seed `loose` with `previous` while preserving the 3-follow-up count and `score`/`genki` preference, guard `genki` backfill against `genki_conflict`, and reject mixed `genki_conflict` reads in `exam_observation.stable_subset`.
- **Shared achromatic shield mask (`road.py`):** Extract `_shield_bright_mask(crop, level)` using `min(B, G, R)` and reuse it in both `ocr_regions` (`reg[5] == 2`) and `_shield_digit_counts` so white digits separate from both the cyan shield bar and warm sunset backgrounds without weakening achromatic conflict detection.
- **Explicit diagnostic mismatch reason (`exam_checkpoint.py`, `road.py`):** Add `BonusExam.mismatch_reason(hud)` (reused by `matches_hud`) and include the exact failing clause(s) in `resume_from_trace`'s `Failed` error message.
- **Offline replay (`/tmp/live_paused10.jpg`):** `tools/agent/replay_exam_resume.py` with run `20270101-023231` evidence, trace `1798768397`, `/tmp/wave76o-schedule.json`, and `/tmp/live_paused10.jpg` restored the snapshot cleanly (`5 triggers, 0 delayed effects`) and entered Rust search (`T14/15 plays=1 shield=2261 きらきら紙吹雪+=7664, SKIP=4991, 眠気=4854`). Across 29 recent frames + 24 sampled full-run exam frames, `min(B, G, R)` had zero regressions and fixed all 4 sunset `[3, 4]` conflicts.
- **Unit tests & checks:** Added targeted hermetic tests in `server/tests/agent/test_road.py`; `pytest -q server/tests/agent/test_road.py server/tests/agent/test_battle_plate_shield.py` passed (`206 passed`), `python3 tools/check_policy_tags.py` passed (`89 policy IDs`), and `git diff --check HEAD~1..HEAD` was clean.

## Next steps

Resume W18 Final through the guarded controller after main-branch integration and service reload.
