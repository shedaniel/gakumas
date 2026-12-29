# Wave 69F — Sense `集中` Battle Policy CRN Gate & `retry.rs` Policy Alignment

## 1. Goal

Test the Wave 69E Run #27 post-mortem hypothesis that Sense `集中` (`lesson_buff`, e.g. `氷渡香名江【メタモルフォーゼ】`) should route to `q_v2.npz` instead of Wave 51B's SPSA-tuned `PlanWeights::sense()` (`POLICY[BATTLE-12]` / `POLICY[PICK-03]`) while keeping Sense `好調` (`parameter_buff`, e.g. `葛城リーリヤ【Agitato】`) on `PlanWeights::sense()`, and close the policy skew in `crates/gk-produce/src/retry.rs` (`evaluate_final_retry`) where `q_v2.npz` was called unconditionally even on Sense and Logic decks.

## 2. Commit SHA

Pending local commit on `t3/wave-69f-sense-focus-policy` (Arm B Sense `集中` `q_v2.npz` gate **rejected and reverted**; `retry.rs` policy-alignment fix **shipped**).

## 3. Key Changes

- **Rejected & reverted:** Specialty-gated `q_v2.npz` routing for Sense `集中` (`SenseSpecialty::Focus`) in `gk-exam` (`search.rs`, `state.rs`, `engine.rs`, `lib.rs`) and `gk-produce` (`pick.rs`, `sim.rs`, `shop_replay.rs`) failed both the 64-seed full-produce CRN gate and the 24-deal standalone W18 Final Exam replay (`r=256, eg=2`). All `SenseSpecialty` / `q_v2.npz`-routing edits were reverted; `PlanWeights::sense()` remains the default for all Sense (`好調` and `集中`) decks.
- **Shipped (`crates/gk-produce/src/retry.rs`):** Aligned `evaluate_final_retry` (`produce_final_retry`) with `crate::pick::infer_plan` + `crate::pick::should_use_heuristic_for_deck` (`POLICY[PICK-03]`) so Logic and Sense final-retry forecasts use the same heuristic rollout policy (`weights_for`) as live `road.py`, `sim.rs`, and `pick.rs` instead of unconditionally running `q_v2.npz` (which under-scored Run #27's W18 Final Exam by `-31,112 Pt`), while Anomaly retains `q_v2.npz` and still fails closed when `model` is `None`. Added unit test `final_retry_aligns_heuristic_routing_with_live_policy`.
- **Docs:** Recorded the Wave 69F 64-seed CRN rejection and `retry.rs` alignment in [docs/decision-policy.md](../decision-policy.md) (`POLICY[PICK-03]`) and [docs/waves/README.md](README.md).

## 4. Verification / CRN Results

### Test 1 — `氷渡香名江【メタモルフォーゼ】` (`センス 集中`, 64 seeds, `deals=16`, `seed=42`, `q_v2.npz`)

| Metric | Arm A (`origin/main`, `PlanWeights::sense()`) | Arm B (`q_v2.npz` on Sense `集中`) | Paired Δ (B − A) |
|---|---|---|---|
| Mean `評価値` | `18,819.0` | `18,589.6` | **`-229.5 ± 334.9 SE` (`t=-0.69`)** |
| Both-passed `評価値` (`n=60`) | — | — | **`-527.3 ± 274.1 SE` (`t=-1.92`)** |
| W–L–T (64 seeds) | — | — | **`25W–39L–0T`** (`39.1%` win) |
| Median `p50` `評価値` | `18,752` | `18,232` | `-520` |
| `>=SS+` / `>=SSS` / `>=SSS+` | `70.3%` / `26.6%` / `0.0%` (`45` / `17` / `0`) | `54.7%` / `21.9%` / `1.6%` (`35` / `14` / `1`) | `-15.6 pp` / `-4.7 pp` / `+1.6 pp` |
| Midterm / Final Pass | `98.4% (63/64)` / `95.3% (61/64)` | `100.0% (64/64)` / `98.4% (63/64)` | `+1.6 pp` / `+3.1 pp` |
| Mean Midterm Pt | `58,690.8` | `57,140.6` | `-1,550.2 ± 3,639.6 SE` (`t=-0.43`) |
| Mean Final Pt | `341,132.3` | `325,021.2` | **`-16,111.1 ± 17,782.1 SE` (`t=-0.91`)** |
| Both-passed Final Pt (`n=60`) | — | — | **`-25,569.3 ± 17,509.6 SE` (`t=-1.46`)** |

### Test 2 — `葛城リーリヤ【Agitato】` (`センス 好調`, 64 seeds, `deals=16`, `seed=42`, `q_v2.npz`)

- Arm A & Arm B identical on all 64 seeds: Mean `評価値` `20,484.6`, **`ΔEval = +0.0 ± 0.0 SE` (`0W–0L–64T`)**, `>=SS+ 84.4% (54/64)`, `>=SSS 65.6% (42/64)`, `>=SSS+ 1.6% (1/64)`, Final Pt `465,661.0`.

### Test 3 — Standalone W18 Final Exam Replay on Run #27 Opening State (`24` CRN deals, `r=256, eg=2`)

- `PlanWeights::sense()`: `192,343.1 Pt`
- `q_v2.npz`: `161,230.7 Pt`
- **Paired Δ (`q_v2 − heur`):** **`-31,112.4 ± 7,121.7 Pt` (`t=-4.37`, `5W–19L–0T`)** — `PlanWeights::sense()` decisively outperforms `q_v2.npz` at live search depth (`r=256, eg=2`), showing that the Wave 69E 12-deal low-rollout observation reversed at live search depth and across full 18-week produce.

### Automated Checks

- `cargo test -p gk-exam -p gk-produce --lib`
- `cargo check --target wasm32-unknown-unknown -p gk-wasm`
- `python3 tools/check_policy_tags.py`
- `git diff --check`

## 5. Next Steps

- Keep `PlanWeights::sense()` for all Sense (`好調` and `集中`) decks until a future retrained `q_v3` model or dedicated Sense `集中` SPSA weight profile (`tune_sense_weights`) is CRN-validated.
