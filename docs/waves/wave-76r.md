# Wave 76R — Fix W18 final retry opening link and >50% genki drop

## Goal and commit

Fix the two W18 Final bugs surfaced by Kotone Garakuta's `19,064 SS+` post-run reflection (`20270101-010957` → `20270101-023231` → `20270101-025408`, trace `藤田ことね【ガラクタロード】-produce-final-1798768397`):

1. **`final_retry.linked_opening()` (`server/gk/agent/final_retry.py`):** Silently returned `None` across the `S2 → S2b → S3` `resume_exam` chain, skipping a verified free W18 Final retry that Rust `produce_final_retry` approves at `+1,378.7` mean Eval (`62.5%–75.0%` SSS).
2. **Uncorroborated `>50%` downward `sim.genki` override (`server/gk/agent/road.py`):** Allowed a single-frame uncorroborated HUD `genki` drop (`1,227 → 22`, plus subsequent non-substring drops `213 → 42`, `341 → 92`, `92 → 13`) to overwrite `sim.genki`, making T13 play `眠気` (`0 pt`) instead of `きらきら紙吹雪+` (`~50,000 pt`).

Find this commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76r.md`.

## Diagnosis

1. **`final_retry.linked_opening()` & `_verified_final_schedule()`:** Three strict mismatches rejected S3's genuine Turn-1 opening snapshot:
   - **Bonus-turn resumed schedule (`from_turn=14`, 15 turns):** `_verified_final_schedule` required `len(now) == 12`, `first <= 12`, and only incremented `extra` on `turn > last` — rejecting S3's `from_turn=14`, 15-turn schedule (`["?"]*13 + ["da", "da"]`) and the T14 resume dial reveal (`turn=14, turns_left=1 → 2`).
   - **Battle-start `±1` stamina delta (`33` vs `32`):** Kotone Garakuta's stage-start P-item (`夢中にさせる輝き`, `固定体力消費1`) spent 1 stamina before Turn-1 HUD capture, so `row["stamina"] == 33 != opening["stamina"] == 32`.
   - **Tracked vs verified Turn-1 `pile_scan` deck-length divergence (`32` vs `29`):** Produce's tracked `row["deck"]` had 32 cards while the complete verified Turn-1 `pile_scan` (`source == "piles"`, `turn_at_scan == 1`, `observed_count == tab_count == 29`, `permanent_inventory.tracked_count == 32`) had 29 cards (28/29 base-card overlap).
2. **Uncorroborated `>50%` downward `sim.genki` drop:**
   - `_short_shield(22, 1227)` only checked `startswith` / `endswith`, missing middle-digit clips (`"22"` inside `"1227"`) and non-substring drops (`213 → 42`, `341 → 92`, `92 → 13`), so `_verify_shield` returned immediately without re-reading and `Mirror.sync_status` + `turn_change_guess` overwrote `sim.genki` on a single uncorroborated frame.

## Key Changes

- **`server/gk/agent/final_retry.py`:**
  - Extended `_verified_final_schedule()` to accept bonus-turn resumed schedules (`12 <= len(now) <= 16`, `1 <= first <= len(now)`, bonus turns matching `original[-1]`), handle same-turn bonus dial reveals on `turn >= 12` (`extra <= 4`), and enforce `len(now) <= len(original) + extra`.
  - Added fail-closed `_opening_stamina_matches_parent()` (positive int `±1` battle-start delta) and `_opening_deck_matches_parent()` (exact length OR verified Turn-1 `piles` scan with matching `permanent_inventory.tracked_count` when present and `>= 70%` canonical base-card multiset overlap) while keeping campaign provenance, idol, `drinks`, `custom_receipts`, `mults`, and `challenge` strictly verified.
- **`server/gk/agent/road.py`:**
  - Extended `_short_shield()` to catch middle-digit clips (`digits in full`) and added shared DRY helpers `_sharp_genki_drop()` (`value < expected / 2` for `expected >= 20`), `_needs_shield_verify()`, `_status_corroborates_genki()`, `_accept_genki_sync()`, and `_read_shield_once()`.
  - Updated `_verify_shield()` to require multi-frame corroboration (two agreeing fresh two-crop reads separated by `0.15 s`) before confirming any `>50%` downward drop from high shield, failing closed (`genki=None, genki_conflict=True`) on disagreement.
  - Wired `_accept_genki_sync()` into both `Mirror.sync_status()` and `turn_change_guess()`, preserving legitimate shield consumption (ordinary `<=50%` / low-shield damage, already-simulated shield spend, multi-frame verified drops, and authoritative status-panel confirmation).
- **`docs/architecture.md`:** Updated `元気 (genki) box` and `Linked final retry after a resumed battle`.
- **Tests:** Added hermetic positive and fail-closed negative regression tests in `server/tests/agent/test_final_retry.py` and `server/tests/agent/test_road.py`.

## Verification

- **Offline `S2 → S2b → S3` replay (`/media/gakumas/data`):**
  - `final_retry.linked_opening()` recovered the authentic Turn-1 opening (`from_turn=1`, `stamina=32`, `len(deck)=29`, `drinks=['パワフル漢方ドリンク', 'ミックススムージー', 'リカバリドリンク']`, `started=1798765797.724586`).
  - `final_retry.capture()` produced an unrestricted `retry_context`, and Rust `produce_final_retry` (`24` deals) returned **`retry: true`**, **`delta: +1,378.67`**, **`lower_gain: +912.92`**, **`SS+ 100%`**, **`SSS 62%–75%`**.
- **Tests & Hygiene:**
  - `pytest -q server/tests/agent/test_road.py server/tests/agent/test_battle_plate_shield.py server/tests/agent/test_final_retry.py server/tests/agent/test_review_resume.py server/tests/agent/test_retry_variants.py` (294 passed, 2 skipped).
  - `python3 tools/check_policy_tags.py` passed.
  - `git diff --check HEAD~1..HEAD` clean.

## Next Steps

Await independent Critic review and main-branch integration before pushing and reloading services.
