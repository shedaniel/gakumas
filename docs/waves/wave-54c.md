# Wave 54C: Taper `se_k` on Expiring (`budget > future_pages`) Card-Reward Rerolls & Empty-Slot Drink Hygiene (CRN)

## 1. Goal

Test two Wave 52C whole-produce audit findings on matched CRN (`--deals 16 --seed 42 --workers 4`) across all three archetypes (`Agitato`, `白線`, `Ume`):

1. **Expiring Reroll `se_k` Taper (`crates/gk-produce/src/reroll_budget.rs`, `POLICY[OFFER-03]`):** Taper `se_k` (`0.5 → expiring_se_k`) strictly when `budget > future_pages` (`reserve == 0.0`, zero option value of holding), keeping `se_k = 0.5` untouched whenever `budget <= future_pages`.
2. **Never Skip Free Drink into Empty Slot (`crates/gk-produce/src/sim.rs`):** Change `pick_drink_from_3` from `allow_skip = true` to `allow_skip = self.drinks.len() >= max_slots`.

Promotion gate: clear 50-run matched CRN cleanly across all three archetypes without regressing Midterm/Final pass rates; otherwise revert code changes and commit a docs-only report.

## 2. Commit SHA

Reverted code — docs-only commit on branch `t3/taper-expiring-reroll-sek` (see `git log -1 -- docs/waves/wave-54c.md`).

## 3. Experiment & Decision

- **Reverted** both temporary code edits (`crates/gk-produce/src/reroll_budget.rs`, `crates/gk-produce/src/sim.rs`); `se_k = 0.5` is retained unchanged on expiring pages (`POLICY[OFFER-03]`) and `pick_drink_from_3` remains untouched.
- **Why rejected:** On full 50-run matched CRN (`n=150` pooled), the winning 20-run candidate (`expiring_se_k = 0.15` + empty-slot drink hygiene) failed to clear CRN cleanly:
  - **Regressed `白線` Final pass rate by `-4.0%`** (`94.0%` `47/50` → `90.0%` `45/50`), failing the no-pass-regression gate.
  - **Pooled W–L–T was negative (`37W–39L–74T`)** with statistically insignificant pooled `Δ Eval = +53.5 ± 109.1` (`t = +0.49`) and `Agitato` at `+23.5 ± 223.4` (`t = +0.11`, `11W–12L–27T`, Final Pt `-1,042`).
  - **Root cause:** Even on strictly expiring pages (`budget > future_pages`, `reserve == 0.0`), `se_k = 0.5` acts as a winner's-curse / variance guard against noisy 16-deal replacement-page estimates. Lowering `expiring_se_k` to `0.15` spent `0.60–0.70` more rerolls/run (`2.00 → 1.38` Agitato, `1.82 → 1.22` 白線, `2.02 → 1.32` Ume), and on `白線` seeds `50` and `73` (W15 `['えいえいおー', 'パステル気分+', '開花']` and W13 `['気まぐれハート+', '元気な挨拶', 'あふれる思い出']`) rerolled away solid late-game pages into weaker replacements, flipping both from Final pass to fail (`-1,325` and `-1,341` Eval).
  - **Empty-slot drink hygiene** (`allow_skip = self.drinks.len() >= max_slots`) only changed 3 of 150 seeds where rerolls were identical (`Agitato` seed 45 `-184`, `Ume` seed 73 `-934`, `Ume` seed 76 `+45`; mean `-358` on affected seeds).

## 4. Verification / CRN Results

### 20-Run Screen (`--runs 20 --deals 16 --seed 42 --workers 4 --rules-dir server/gk/exam/rules`)

| `expiring_se_k` | Agitato Δ Eval (`t`, W–L–T) | 白線 Δ Eval (`t`, W–L–T, Fin Pass) | Ume Δ Eval (`t`, W–L–T, Fin Pass) | Pooled (`n=60`) Δ Eval ± SE (`t`, W–L–T) |
|---|---|---|---|---|
| `0.0` | `+843.6 ± 433.3` (`+1.95`, `8–4–8`) | `-82.0 ± 90.1` (`-0.91`, `5–5–10`, `95%→90%`) | `-201.8 ± 382.8` (`-0.53`, `6–7–7`, `85%→80%`) | `+186.7 ± 201.1` (`t=+0.93`, `19–16–25`) |
| **`0.15` (screen winner)** | **`+478.9 ± 371.9` (`+1.29`, `5–4–11`)** | **`+250.2 ± 235.9` (`+1.06`, `6–3–11`, `95%→90%`)** | **`-146.4 ± 294.9` (`-0.50`, `5–6–9`, `85%→85%`)** | **`+194.2 ± 176.9` (`t=+1.10`, `16–13–31`)** |
| `0.25` | `+320.2 ± 360.9` (`+0.89`, `4–5–11`) | `+52.6 ± 130.6` (`+0.40`, `4–4–12`, `95%→90%`) | `-205.6 ± 277.4` (`-0.74`, `4–5–11`, `85%→85%`) | `+55.8 ± 157.7` (`t=+0.35`, `12–14–34`) |

### Full 50-Run Matched CRN (`expiring_se_k = 0.15` + Empty-Slot Drink Hygiene vs `HEAD`, `--runs 50 --deals 16 --seed 42 --workers 4`)

| Archetype | Base Eval → Cand Eval | Paired Δ Eval ± SE (`t`) | W–L–T | Mid Pass (#1) | Final Pass (#1) | Final Pt (Base → Cand, Δ) | Unused Rerolls |
|---|---|---|---|---|---|---|---|
| **`Agitato`** (`n=50`) | `19,888.1 → 19,911.5` | `+23.5 ± 223.4` (`t=+0.11`) | `11–12–27` | `100% (50)` → `100% (50)` | `100% (26)` → `100% (27)` | `412,536 → 411,495` (`-1,042`) | `2.00 → 1.38` (`-0.62`) |
| **`白線`** (`n=50`) | `17,621.1 → 17,680.3` | `+59.2 ± 147.2` (`t=+0.40`) | `12–15–23` | `98% (49)` → `98% (49)` | **`94% (8)` → `90% (9)` (`-4.0%`)** | `284,522 → 288,819` (`+4,297`) | `1.82 → 1.22` (`-0.60`) |
| **`Ume`** (`n=50`) | `15,959.0 → 16,036.9` | `+77.9 ± 192.4` (`t=+0.40`) | `14–12–24` | `100% (40)` → `100% (40)` | `76% (2)` → `82% (2)` (`+6.0%`) | `217,951 → 220,625` (`+2,673`) | `2.02 → 1.32` (`-0.70`) |
| **Pooled (`n=150`)** | — | **`+53.5 ± 109.1` (`t=+0.49`)** | **`37–39–74`** | `99.3% → 99.3%` | `90.0% → 90.7%` | **`+1,976 ± 6,051`** | `-0.64` |

### Checks

- `CARGO_BUILD_JOBS=4 GK_DATA=/home/shedaniel/.t3/projects/gakumas/data cargo test --profile dev-release -p gk-produce` — passed.
- `python3 tools/check_policy_tags.py` — passed.
- `git diff --check` — clean.

## 5. Next Steps

- Do not repeat simple `se_k` tapering on `reroll_budget::quote` at `deals=16`. Reducing unused rerolls safely requires reducing replacement-page estimation variance (e.g., larger coupled sample or variance-reduced pool pricing) rather than lowering the `se_k = 0.5` uncertainty guard.
