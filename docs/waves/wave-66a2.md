# Wave 66A-2 — Late-Campaign (W13–W16) Adaptive Think Caps (Rejected / Reverted)

## 1. Goal

Test tightening non-floored W13–W16 `_adaptive_budget(state, *, schedule=False)` caps in `server/gk/agent/terminal.py` (`POLICY[TERM-02]`) to cut W13–W16 live `Think` time by `2.5–4.0m` while passing the empirical CRN gate (`paired ΔEval >= -30` vs `origin/main` against a 48-seed `balanced` reference on Run #24's actual W13–W16 saved terminal states):
- `week_schedule` (non-floored W13–W16): `max_deals: 48 → 32`, `evpi_eval: 50.0 → 80.0`.
- Non-schedule (`card_pick`, `drink_pick`, `event_choice`, `change_pick`, W13–W16 `consult`): `max_deals: 32 → 24`, `evpi_eval: 50.0 → 90.0`.
- Keep W1–W6 (`16`/`24`, `150.0`), W7–W12 (`24`/`32`, `120.0`), effort-floored calls (`32`/`48`, `50.0` / W17 `final_visit` `20.0`), W17 non-floored, and `Effort::Lossless` untouched.

## 2. Commit SHA

`Reverted — docs-only report` (branch `t3/wave-66a2-late-adaptive-think-caps`; code changes reverted after failing the `paired ΔEval >= -30` gate)

## 3. Key Changes

- Tested the candidate 4-tier `_adaptive_budget()` in `server/gk/agent/terminal.py` + unit tests in `server/tests/agent/test_terminal.py` + `docs/decision-policy.md` (`POLICY[TERM-02]`), verified unit tests (`5 passed`) and `tools/check_policy_tags.py` (`81 policy IDs match`), then **reverted all code changes** when Run #24 W13–W16 replay validation failed the `paired ΔEval >= -30` gate (`-113.4 ± 86.4 SE`).
- Zero Rust modifications (`No`).

## 4. Verification / CRN Results

### Run #24 W13–W16 Replay Benchmark (`n=12` Distinct Terminal States)

Reconstructed all 12 distinct W13–W16 terminal evaluations from `/media/gakumas/data/produce/runs/20261228-234928-初-legend-葛城リーリヤ_Agitato_.jsonl` (using exact pre-step `checkpoint` snapshots from `events.jsonl`), evaluated under `GK_TERMINAL_EFFORT=semifast` (`deals=16`, alternating `base` vs `w66a2` order per state to avoid cache/thermal bias) against a 48-seed `balanced` reference (`ref`):

| Step | Week | Screen | `ref` | `base` | `w66a2` | Base Wall | W66A-2 Wall | Base Seeds | W66A-2 Seeds | Paired ΔEval |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 17 | W13 | `week_schedule` | 1 | 2 | 2 | `29.25s` | `6.17s` | 48 | 48 | `+0.0` |
| 32 | W13 | `drink_pick` | 4 | 2 | 2 | `24.45s` | `45.49s` | 132 | 108 | `+0.0` |
| 38 | W13 | `card_pick` | 0 | 1 | 1 | `87.47s` | `17.47s` | 128 | 96 | `+0.0` |
| 42 | W13 | `drink_pick` | 2 | 1 | 1 | `25.53s` | `41.48s` | 112 | 80 | `+0.0` |
| 58 | W14 | `week_schedule` | 2 | 1 | 0 | `66.74s` | `7.50s` | 112 | 48 | **`-704.0`** |
| 73 | W14 | `drink_pick` | 1 | 1 | 2 | `16.23s` | `34.69s` | 112 | 88 | **`-731.8`** |
| 76 | W14 | `card_pick` | 1 | 2 | 2 | `34.78s` | `3.34s` | 112 | 80 | `+0.0` |
| 95 | W15 | `week_schedule` | 1 | 1 | 1 | `8.70s` | `7.69s` | 64 | 32 | `+0.0` |
| 104 | W15 | `event_choice` | 0 | 2 | 2 | `18.98s` | `2.82s` | 96 | 72 | `+0.0` |
| 108 | W15 | `card_pick` | 0 | 1 | 1 | `2.95s` | `13.67s` | 64 | 64 | `+0.0` |
| 121 | W16 | `week_schedule` | 0 | 2 | 0 | `30.42s` | `4.59s` | 144 | 96 | `+268.4` |
| 138 | W16 | `card_pick` | 1 | 1 | 0 | `8.54s` | `13.26s` | 96 | 72 | **`-192.8`** |
| **Total / Mean** | — | **12 states** | — | **3/12** | **2/12** | **`354.03s`** | **`198.17s`** | **`1220`** | **`884`** | **`-113.4 ± 86.4`** |

- **Wall-clock savings:** `354.03s → 198.17s` (`-155.86s`, **`-44.0%`**, `1.79×` faster).
- **Seeds saved:** `1220 → 884` (`-336` seeds, **`-27.5%`**).
- **Ref-match rate:** `3/12 → 2/12`; mean regret vs 48-seed `balanced` ref: `360.3 → 473.7` Eval.
- **Paired ΔEval (`w66a2 - base`):** **`-113.4 ± 86.4 SE` (`1W–3L–8T`)** — **FAILED `paired ΔEval >= -30` gate**.

### Root-Cause Ablation on the 4 Flipped States

| Variant | Step 58 (`W14 week_schedule`) | Step 73 (`W14 drink_pick`) | Step 121 (`W16 week_schedule`) | Step 138 (`W16 card_pick`) | Implied 12-State ΔEval |
|---|---:|---:|---:|---:|---:|
| `cap_only` (`32`/`24`, `evpi=50`) | `best=0` (`-704.0`) | `best=2` (`-731.8`) | `best=0` (`+268.4`) | `best=0` (`-192.8`) | **`-113.4`** |
| `evpi_65` (`32`/`24`, `evpi=65`) | `best=0` (`-704.0`) | `best=2` (`-731.8`) | `best=0` (`+268.4`) | `best=0` (`-192.8`) | **`-113.4`** |
| `evpi_only` (`48`/`32`, `evpi=80`/`90`) | `best=0` (`-704.0`) | `best=1` (`+0.0`) | `best=2` (`+0.0`) | `best=1` (`+0.0`) | **`-58.7`** |
| `w66a2` (`32`/`24`, `evpi=80`/`90`) | `best=0` (`-704.0`) | `best=2` (`-731.8`) | `best=0` (`+268.4`) | `best=0` (`-192.8`) | **`-113.4`** |

- **Why both caps and wider EVPI failed in W13–W16:**
  1. Cutting non-schedule `max_deals` `32 → 24` caused Step 73 (`W14 drink_pick`) to overwrite `パワフル漢方ドリンク` with `フレッシュビネガー` (`-731.8` Eval) and Step 138 (`W16 card_pick`) to pick `意地` over `スタンドプレー+` (`-192.8` Eval). Both errors self-corrected cleanly between seeds 25–32.
  2. Raising `week_schedule` `evpi_eval` `50 → 80` OR capping at `32` caused Step 58 (`W14 week_schedule`) to pick non-SP `Vo.レッスン` over `SP Da.レッスン` (`-704.0` Eval), which only separated between seeds 33–48.
- **Additional finding from Step 73 (`W14 drink_pick`):** `terminal.rewards()` sent duplicate equivalent drink-replacement choices (`save` vs replacing `フレッシュビネガー` with `フレッシュビネガー`; replacing slot 1 vs slot 2 both holding `パワフル漢方ドリンク`), evaluating 4 choices when only 2 distinct resulting drink bags existed. Deduplicating identical resulting drink multisets before `produce_terminal` (like `pick.rs` already does) is a lossless, zero-regret speedup worth pursuing instead of cutting W13–W16 seed budgets.

### Tests & Checks (Post-Revert)

- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`
- Targeted pytest (`test_final_visit.py` + `test_terminal.py -k "effort or adaptive or floor or budget"`): `5 passed, 47 deselected`
- `git diff --check`: clean

## 5. Next Steps

- Keep W13–W16 adaptive caps at `32`/`48` and `evpi_eval=50.0` (`origin/main` unchanged).
- Pursue **lossless** W13–W16 speedups instead: e.g., deduplicating identical resulting drink multisets in `terminal.rewards(..., kind="drink")` (Step 73 had 4 choices for only 2 distinct bags, and Step 32 had 6 choices for fewer distinct bags) and optimizing Rust `produce_terminal` inner rollout speed rather than lowering late-campaign seed caps.
