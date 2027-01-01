# Wave 77A — Fix 3-digit shield specular speck, dial dark-bridge, and bonus midterm resume

## Goal and commit

Fix `Failed: 元気 unresolved after shield check` on W10 Midterm T11 (`20270101-062458-初-legend-藤田ことね_ガラクタロード_`, live frame `/tmp/live_paused19.jpg` showing 元気 `872`) and verify full offline `resume_exam` through the first legal T11 search decision. Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-77a.md`.

## Diagnosis

1. **Live-run failure (`Failed: 元気 unresolved after shield check` on `872`, plus T8–T11 `genki=None` on `768`/`770`/`872`):**
   - `_shield_digit_counts` already filtered interior digit glyphs by `0.4*h < height < 0.8*h` and `area > 0.025*h*w`, counting `[3, 3]` cleanly on every T8–T11 evidence frame (`hud-095..112.jpg`).
   - However, `ocr_regions` (`reg[5] == 2` inverse shield mask) only dropped border-connected components (`~np.isin(labels, border)`), leaving the `4×8` (`area=11–38`, `h/H <= 0.29`) pale-cyan-white specular highlight of the shield emblem right at the baseline between digits 1 and 2 (`(24, 14, 4, 8)` on `872`, `(21, 14, 5..7, 7..8)` on `768`/`770`).
   - OCR read that baseline dot as `.` or `,` (`'8.72'` / `'8,72'` / `'7.70'` / `'7.68'`), which `number()` parsed via `NUM.findall()[0]` as `8` (or `7`), conflicting with raw `genki = '872'` and forcing `shield_value` → `None` (`genki_conflict=True`) on both `read_hud` and `_verify_shield`.
   - Note: Gakumas's in-game status panel (`read_statuses`) does not list `元気` at all (only buff/debuff rows such as `やる気`, `好印象`, `パラメータ上昇量増加`), so `_post_shield_hud` must obtain a clean HUD shield read rather than expecting `st["元気"]`.
2. **Paused-frame dark-background dial bridge (`/tmp/live_paused19.jpg`, `hud-086..089/092/102`):**
   - Dark blue stage geometry behind `残りターン` (`y=0..28`) joined the top of the dark circular dial (`y=30..104`, diameter `74px`) via thin 1–4 px wisps, inflating component height to `96–104px` (`h/w = 1.30–1.60 > 1.25`). Closing (`MORPH_CLOSE`) merged the wisps further, causing `battle_targets.dial()` and `exam_regions()` to return `None` on `/tmp/live_paused19.jpg`.
3. **W10 bonus midterm resume blockers surfaced by offline `replay_exam_resume.py`:**
   - Pre-exam `last_battle_spec["mults"]["vi"]` (`14.64`) differed by `0.14` (`<1%`) from the actual Turn-1 in-game schedule `cfg["mults"]["vi"]` (`14.78`), tripping `exam_checkpoint.verify_bonus` (`cfg["mults"] == spec["mults"]`) and `exam_resume.identify` (`schedule["pct"]` vs `saved_spec["mults"]`).
   - `verify_bonus` only checked the `genki=None` clean replay (`868`, off by `-4` from two small `+1/+2` real-game deltas on T2/T7) even though both the saved `.state.json` snapshot and the full-HUD trace replay agreed exactly with the live HUD (`872`).

## Key Changes

- **`server/gk/agent/road.py`:** Extracted shared `_shield_digit_components(crop, level=195)` over `_shield_bright_mask` and reused it in both `ocr_regions` (`reg[5] == 2`) and `_shield_digit_counts`, dropping sub-digit shield-emblem specular specks while preserving Wave 75H's single-digit-drop guard, Wave 76P's achromatic sunset mask, and Wave 76R's `>50%` uncorroborated drop guard.
- **`server/gk/agent/battle_targets.py`:** Added a scale-invariant elliptical `MORPH_OPEN(strict)` fallback (`open_k = max(3, round(width * 0.01) | 1)`) at the end of `dial()` to sever thin dark stage-background bridges above the circular dial without altering existing matches.
- **`server/gk/agent/exam_checkpoint.py` & `server/gk/agent/exam_resume.py`:** Added `_bonus_mults_compatible` (exact keys, `<= max(0.5, 0.05 * spec_v)`) and `BonusExam.mults` (live verified `cfg["mults"]` checked verbatim against `schedule["pct"]` in `identify`), and allowed `verify_bonus` to confirm an uncontaminated snapshot matching `hud["genki"]` within `max(10, 5%)` of the `genki=None` replay when full-HUD replay also reproduces `state["genki"] == hud["genki"]`.
- **`docs/architecture.md`:** Documented shared `_shield_digit_components` interior digit filtering for `元気`.
- **Tests:** Added hermetic positive + fail-closed negative regression tests in `server/tests/agent/test_road.py` and `server/tests/agent/test_battle_targets.py`.

## Verification

- **Saved-frame OCR replay (`road.read_hud` + `_verify_shield`):**
  - `/tmp/live_paused19.jpg`: `turns=2, hp=22, score=21361, genki=872, conflict=None, verified_genki=872, hand=['仕草の基本+', '元気な挨拶+']`.
  - `/tmp/live_paused10.jpg` (Wave 76P sunset 4-digit): `genki=2261, conflict=None`.
  - Incident evidence frames `hud-095` (`768`), `hud-097` (`770`), `hud-106`, `hud-108..112` (`872`) all resolved cleanly; `verified_genki` matched 11/11 frames.
- **Full offline `tools/agent/replay_exam_resume.py` on `/tmp/live_paused19.jpg` + `藤田ことね【ガラクタロード】-produce-midterm-1798785627.jsonl`:**
  - Passed schedule verification (`W10, 2 remaining, HP 22, vo 993% / da 1050% / vi 1478%`), restored full state snapshot (`4 triggers, 0 delayed effects`), and entered Rust search: `T11/12 plays=1 shield=872 元気な挨拶+ (元気な挨拶+=6953, 仕草の基本+=6450, SKIP=6318)`.
- **Unit tests & hygiene:**
  - `pytest -q server/tests/agent/test_road.py server/tests/agent/test_battle_plate_shield.py server/tests/agent/test_battle_targets.py server/tests/agent/test_late_hud.py` passed (`260 passed`: `211` in `test_road.py` + `test_battle_plate_shield.py`, `49` in `test_battle_targets.py` + `test_late_hud.py`).
  - `python3 tools/check_policy_tags.py` passed (`89 policy IDs`).
  - `git diff --check HEAD~1..HEAD` clean.

## Next Steps

Integrate to `main`, reload `gk-actions`, and resume W10 Midterm via guarded `produce-play` with `resume_exam="20270101-062458-初-legend-藤田ことね_ガラクタロード_"`.
