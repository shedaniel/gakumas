# Wave 56A: Final-Exam Drink Floor (`POLICY[PICK-02]`) & Logic Specialty Fit in `score_structured_event_effect` (`POLICY[PICK-06]`)

## 1. Goal

Test two Wave 52C whole-produce audit hypotheses in `crates/gk-produce/src/pick.rs` (zero hardcoded idol/card names, week numbers, or pixel coordinates):

1. **Slice A (`drink_reserve` Final-Exam floor, `POLICY[PICK-02]`):** Add a positive floor (`min_drink_eval ∈ {30.0, 50.0, 80.0}`) symmetrically on Final-phase `exam_values` and refill `prices` so noisy 16-deal zeros never price a Final-Exam drink at `0.0` Eval in W14/W16 lessons.
2. **Slice B (Logic specialty fit in `score_structured_event_effect`, `POLICY[PICK-06]`):** Add an orthogonal off-specialty penalty when a Logic (`ロジック`) idol with a known sub-archetype (`review` = 好印象 vs `card_play_aggressive` = やる気) is offered a card from the opposite Logic sub-archetype, so `授業` (`school`) does not dilute Logic decks with off-specialty cards on moderate stat-weight gaps (leaving Sense `parameter_buff`/`lesson_buff` and Anomaly untouched).

## 2. Commit SHA

See [docs/waves/README.md](README.md) (`t3/drink-floor-specialty-fit`, local commit).

## 3. Key Changes

- **`crates/gk-produce/src/pick.rs`:**
  - **Slice B shipped (`POLICY[PICK-06]`):** Added `is_logic_orthogonal_mismatch(state_family, offer_family)` matching `(Some("review"), "card_play_aggressive") | (Some("card_play_aggressive"), "review")` and applied `-25.0` on `card_select` (`33.0` swing vs `+8.0` match) and `-18.75` on `card_change` (`24.75` swing vs `+6.0` match).
  - **Slice A dropped:** Reverted `drink_reserve` completely after all three floor values (`30.0`, `50.0`, `80.0`) regressed Eval and Final pass rates on the 20-run ablation screen.
- **`crates/gk-produce/tests/produce_tests.rs`:** Added `score_event_choice_penalizes_logic_orthogonal_family_mismatch` covering `やる気` (`card_play_aggressive`), `好印象` (`review`), and untouched Sense (`parameter_buff` / `lesson_buff`).
- **`docs/decision-policy.md`:** Documented `POLICY[PICK-06]` Logic orthogonal specialty penalty and 50-run CRN evidence.

## 4. Verification / CRN Results

### 20-Run Ablation Screen (`--runs 20 --deals 16 --seed 42 --workers 4`)

| Variant | `Agitato` Δ Eval ± SE | `白線` Δ Eval ± SE | `Ume` Δ Eval ± SE | Pooled (n=60) Δ Eval ± SE | Final Pass (Pooled) | Decision |
|---|---:|---:|---:|---:|---:|---|
| **Slice A (`floor=30`)** | `-153.0 ± 229.1` | `+5.5 ± 8.1` | `-174.8 ± 311.8` (`Fin 19→16`) | `-107.5 ± 127.2` (`t=-0.84`) | `96.7% → 91.7%` | **Dropped.** Hoarding weak drinks hurt W14/W16 lessons & Final pass. |
| **Slice A (`floor=50`)** | `-146.4 ± 229.4` | `-62.0 ± 68.2` (`Fin 19→18`) | `+22.1 ± 422.5` (`Fin 19→16`) | `-62.1 ± 159.3` (`t=-0.39`) | `96.7% → 90.0%` | **Dropped.** Regressed Final pass on both Logic archetypes. |
| **Slice A (`floor=80`)** | `-146.4 ± 229.4` | `+46.8 ± 101.0` (`Fin 19→18`) | `-629.8 ± 316.3` (`t=-1.99`, `Fin 19→16`) | `-243.1 ± 137.3` (`t=-1.77`) | `96.7% → 90.0%` | **Dropped.** |
| **Slice B (`off_pen=25`)** | `0.0 ± 0.0` | **`+449.6 ± 564.6`** (`13W–6L`, `Fin 19→20`) | **`+780.6 ± 478.7`** (`t=+1.63`, `SS+ 25→45%`) | **`+410.1 ± 246.1`** (`t=+1.67`, `22W–12L–26T`) | `96.7% → 95.0%` | **Promoted to 50-run CRN.** |
| **Slice B (`off_pen=45`)** | `0.0 ± 0.0` | `+421.4 ± 557.7` (`13W–6L`, `Fin 19→20`) | `+752.3 ± 473.9` (`t=+1.59`, `SSS 5→20%`) | `+391.2 ± 243.1` (`t=+1.61`, `24W–12L–24T`) | `96.7% → 95.0%` | Slightly behind `off_pen=25` on both `白線` and `Ume`. |
| **Combined A (`50`) + B (`25`)** | `-146.4 ± 229.4` | `+460.3 ± 564.4` (`Fin 19→20`) | `+549.0 ± 575.3` (`Fin 19→16`) | `+287.6 ± 277.5` (`t=+1.04`) | `96.7% → 93.3%` | **Dropped.** Strictly dominated by Slice B alone. |

### Full 50-Run Matched CRN — Slice B (`off_pen=25.0`) vs Baseline (`--runs 50 --deals 16 --seed 42 --workers 4`)

| Archetype | Base Eval | Slice B Eval | Δ Eval ± SE | `t`-stat | W–L–T | Mid Pass | Final Pass | Final Pt (Δ) | `fin_drinks` | `>=SS+` / `>=SSS` / `>=SSS+` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Sense `Agitato` | `20,555.4` | `20,555.4` | `+0.0 ± 0.0` | `+0.00` | `0–0–50` | `100%→100%` (`50/50`) | `100%→100%` (`50/50`) | `457,876 → 457,876` (`+0`) | `2.78 → 2.78` | `90→90%` / `66→66%` / `2→2%` |
| Logic 好印象 `白線` | `17,686.8` | `18,028.9` | **`+342.1 ± 252.7`** | `+1.35` | **`26–11–13`** | `100%→100%` (`50/50`) | **`96%→100%`** (`48→50`) | `282,338 → 293,327` (`+10,989`) | `2.98 → 3.00` | `46→48%` / `14→18%` / `0→0%` |
| Logic やる気 `Ume` | `16,863.1` | `17,140.9` | **`+277.8 ± 357.9`** | `+0.78` | **`23–16–11`** | `100%→100%` (`50/50`) | `90%→88%` (`45→44`) | `256,991 → 272,078` (`+15,087`) | `2.36 → 2.28` | **`30→42%`** / `8→8%` / `0→0%` |
| **Logic Pooled (`n=100`)** | — | — | **`+310.0 ± 218.2`** | **`+1.42`** | **`49–27–24`** | **`100.0%→100.0%`** | **`93.0%→94.0%`** | **`+13,038`** | `2.67 → 2.64` | **`+7.0 pp` SS+ / `+2.0 pp` SSS** |
| **All-3 Pooled (`n=150`)** | — | — | **`+206.6 ± 145.6`** | **`+1.42`** | **`49–27–74`** | **`100.0%→100.0%`** | **`95.3%→96.0%`** | **`+8,692`** | `2.71 → 2.69` | **`+4.7 pp` SS+ / `+1.3 pp` SSS** |

### Tests & Checks
- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce`: PASS
- `python3 tools/check_policy_tags.py`: PASS
- `git diff --check`: clean

## 5. Next Steps

- Investigate why `Ume` enters Final with `2.28–2.36` drinks (`48%–54%` `<3` drinks) without artificially flooring weak drinks: check whether late-lesson drink consumption is driven by weak W14/W16 lesson decks/HP rather than noisy `drink_reserve` zeros.
- Continue Wave 56B+ whole-produce audit items (e.g., pre-Midterm paid `基本` upgrades under `expected_remove_threshold`).
