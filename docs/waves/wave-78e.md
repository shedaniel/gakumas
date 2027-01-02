# Wave 78E — Backfill Live Runs #31–#43 and Pin Waves 76U–77G Pause Fixtures

## Goal

Backfill `docs/runs/README.md` (and `about/` personal best summaries) with all 13 completed live **定期公演『初』 レジェンド** campaigns from Runs #31–#43 (including the 8 idol speedrun completions and all 5 `2027-01-01` runs), and pin the key saved-pause shapes from Waves 76U–77G (`live_paused14`, `15`, `16`, `17`, `18`, `23`, `24`, `25`) as clean, self-contained, hermetic regression fixtures with zero dependency on `/tmp/` or `/media/gakumas/data`.

## Commit SHA

Find with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-78e.md`.

## Key Changes

- **Live Run Index & Human Summaries (`docs/runs/README.md`, `about/README.md`, `about/roadmap.md`, `about/produce-agent.md`):**
  - Backfilled Runs #31–#43 from `/media/gakumas/data/produce/runs/`, `/media/gakumas/data/produce/evidence/`, and `python3 tools/run_timings.py --runs-dir /media/gakumas/data/produce/runs` (14 completed idols total, `0` guardrail violations):
    - Speedrun series (#31–#38): `花海咲季【Agitato】` (`S 13,292`), `倉本千奈【Wonder Scale】` (`B+ 9,629`), `篠澤広【光景】` (`S 14,051`), `十王星南【赤裸々】` (`A+ 12,130`), `秦谷美鈴【ENDLESS DANCE】` (`S 14,046`), `有村麻央【Feel Jewel Dream】` (`S 14,422`, `59.1m` active PB), `姫崎莉波【L.U.V】` (`S+ 14,992`, `59.1m` active PB), `紫雲清夏【Tame-Lie-One-Step】` (`S 14,454`).
    - `2027-01-01` series (#39–#43): `氷渡香名江【メタモルフォーゼ】` (`SS 16,256`), `藤田ことね【世界一可愛い私】` (**`SS 17,640`**, first 1-segment `100%` active run in `1h 12m` IRL / `Battle 23.3m` PB), `藤田ことね【ガラクタロード】` #1 (**`SS+ 19,064` NEW KOTONE PB**, Midterm 1st `57,883 Pt`, Final 2nd `366,711 Pt`), `葛城リーリヤ【白線】` (**`SS+ 18,819`**, new `白線` post-Final stat PB **`5,208`** & modern speed PB **`72.5m`** active), and `藤田ことね【ガラクタロード】` #2 (`S+ 15,685`).
  - Updated the Personal Best Summary table in `docs/runs/README.md` and synced headline PB/speed summaries in `about/README.md`, `about/roadmap.md`, and `about/produce-agent.md`.
- **Hermetic Saved-Pause Fixtures (`server/tests/agent/fixtures/pauses/scenes.json`, `server/tests/agent/test_pause_replays.py`):**
  - Pinned sanitized element-only detector payloads (stripped of `produce_frame`, `run_id`, `sha256`, `ts`, and account metadata) as `"live_14"`, `"live_15"`, `"live_16"`, `"live_17"`, `"live_18"`, `"live_23"`, `"live_24"`, and `"live_25"` in `server/tests/agent/fixtures/pauses/scenes.json`, reusing `tests.agent.pause_replay` (`pause`, `Noise`, `fuzz_scene`).
  - Added `server/tests/agent/test_pause_replays.py` verifying original reads, 16 deterministic OCR-noise seeds (`0..15`), `ProduceGuard` + `AccountGuard` authorization, and fail-closed negative controls for every Wave 76U–77G fix (`live_14` icon-noisy `授業 三` class receipt, `live_15` blurred top-HUD P-points on `特別指導終了確認`, `live_16` W17 `相談` `card_popup` reveal, `live_17` cross-kind tile reveal, `live_18` lesson `CLEARまで` dial vs trailing HP shadow, `live_23` 5-row clipped `"D"` sliver swap + confirm, `live_24` bounded anchor-relative scroll + scroll cap, and `live_25` post-retry W18 Attempt 2 Turn 1 `残りターン` + entry verification).

## Verification

- `GK_DATA=/nonexistent_hermetic_check ... pytest -q server/tests/agent/test_pause_replays.py`: **144 passed** (`0` dependency on `/tmp/` or `/media/gakumas/data`).
- `pytest -q server/tests/agent/test_ocr_noise_fuzz.py server/tests/agent/test_diagnostics.py server/tests/agent/test_recovery.py`: **670 passed** (`0` dependency on `/tmp/` or `/media/gakumas/data`).
- `python3 tools/check_policy_tags.py`: **89 policy IDs match the decision policy**.
- `git diff --check HEAD~1..HEAD`: clean.

## Next Steps

Parent orchestrator to review, integrate `t3/wave-78e-runs-index-and-pause-fixtures`, and push once verified.
