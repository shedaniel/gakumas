# Wave 74A — Guarded `ap-drink` Action for Free AP Restoration

## Goal
Add a standalone, strictly fail-closed `ap-drink` action in `gk-actions` (`server/gk/agent/ap_drink.py` + `server/gk/agent/actions.py`) so the automated controller can restore AP on Idle Home when `AP < target_ap` using ONLY verified free `APドリンク` items, with **ZERO jewel or real-money spend**, zero hardcoded coordinates, and without weakening `ProduceGuard` (`produce_guard.py` / `crates/gk-produce/src/guard.rs`).

## Commit SHA
`pending` (branch `t3/wave-74a-ap-drink-action`)

## Key Changes
- **New `server/gk/agent/ap_drink.py`**:
  - **Step A (Idle Home AP bar)**: Verifies Idle Home (`v.is_home`), locates the top-bar AP pill (`XX/100`, `/100`, or slash-dropped `100` strictly left of the corroborated numeric jewel pill), parses `(cur_ap, max_ap)` (falling back to 3x upscaled `Reader(crop, ocr_only=True)` strictly inside the detected AP pill box whenever full-frame OCR drops leading digits or `/`, as observed on live Home `"/100"` and post-drink `"100"`), returns immediately with zero taps when `cur_ap >= target_ap` or `dry_run="1"`, and derives the `+` tap strictly inside the AP pill and strictly left of any detected jewel pill (`tap_x < jewel_pill.x0 - 0.01`).
  - **Step B (`AP回復` list modal)**: Verifies the `AP回復` modal header and runs hard safety checks (aborting on any `購入`/`課金`/`ショップ`/`ガシャ`/real-money price/destructive cue). Selects `APドリンク` rows strictly excluding any row overlapping `ジュエル`/`無償`/`有償`/`石` cues, skips `所持 0` or `dim` rows, and prefers smaller drinks (`APドリンク10` < `APドリンク30` < plain `APドリンク` < `APドリンクMAX`).
  - **Step C (Confirmation modal)**: Requires positive `APドリンク` text AND zero `ジュエル`/`無償`/`有償`/`石`/`購入`/`課金`/`ショップ`/currency-price cues anywhere in the modal before tapping the unique non-dim `使用する`/`回復する`/`決定`/`はい` button.
  - **Step D (Completion & verification)**: Dismisses `AP回復完了` / `AP回復` via `閉じる`/`OK`, verifies Idle Home AP increased (`cur_ap > prev_ap`, aborting if unchanged to prevent burning drinks), and loops up to `max_drinks` until `cur_ap >= target_ap`.
  - **Fail-closed diagnostics**: Saves scene JSON (+ live JPG frame when available) to `$GK_DATA/produce/reviews/ap-drink-<ts>-<tag>.*` on any unexpected or blocked screen.
- **Registered in `server/gk/agent/actions.py`**: Wired `*ap_drink.procedures(Procedure, Param)` into `PROCEDURES` (`id="ap-drink"`, params `target_ap="20"`, `max_drinks="2"`, `dry_run="0"`).
- **Untouched `ProduceGuard`**: Zero changes to `server/gk/agent/produce_guard.py` or `crates/gk-produce/src/guard.rs`; `produce-play`, `home`, `memory_finish`, etc. continue hard-blocking `AP回復`/`APドリンク`/jewels.
- **Docs & tests**: Added comprehensive positive + negative fail-closed tests in `server/tests/agent/test_ap_drink.py`, documented `ap-drink` in `docs/architecture.md`, and indexed Wave 74A in `docs/waves/README.md`.

## Verification / CRN Results
- `pytest server/tests/agent/test_ap_drink.py server/tests/agent/test_produce_guard.py -q` — all passed.
- `python3 tools/check_policy_tags.py` — passed.
- `git diff --check` — clean.

## Next Steps
- Merge `t3/wave-74a-ap-drink-action` and validate `ap-drink` on live Idle Home (first with `dry_run=1`, then live `target_ap=20`) via `POST /api/actions/queue`.
