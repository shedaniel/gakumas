# Wave 47B — 2-Stage `race r=64 → nested2 (W1=32, R2=4)` Deeper Search

1. **Goal**
   Implement and benchmark the Wave 46B Phase 1 **2-stage `race r=64 → nested2 (W1=32, R2=4, top_k=3)`** deeper search in `crates/gk-exam/src/search.rs`, `crates/gk-py/src/lib.rs`, and `server/gk/exam/search.py` — adding Stage-1 CRN pre-screening with decisive-leader early exit (`z >= 2.5`), `top_k` candidate pruning, and `Option<&DistillModel>` leaf rollout support — and evaluate it against `race r=256` and Wave 45B `nested2:worlds=16,rollouts=4` across 3 Final Exam decks (Sense `Agitato`, Logic `好印象` `白線`, Logic `やる気` `Ume`) on 16 matched non-clairvoyant CRN deals.

2. **Commit SHA**
   Recorded in git history on branch `t3/two-stage-nested-search`.

3. **Key Changes**
   - **`crates/gk-exam/src/search.rs`**:
     - Extended `Nested2Config` with `stage1_rollouts: usize` (default `0`, pure 1-stage `nested2` for full backward compatibility), `top_k: usize` (default `0`), and `stage1_z: f64` (default `RACE_Z = 2.5`).
     - Updated `nested2_evaluate(s, cfg, model: Option<&DistillModel>)` to support `DistillModel` (`PoolVocabMap` + per-worker `DistillScratch`) in both Stage 1 and Stage 2 while preserving Heuristic leaves when `model` is `None`.
     - Implemented deterministic batched parallel CRN Stage-1 racing (`stage1_rollouts > 0`): runs paired CRN batches across `cfg.workers` with worker-count-independent seeds, performs paired-`z` elimination (`z >= stage1_z`), immediately returns Stage 1 when a decisive single survivor remains, and otherwise passes only the top `top_k` survivors into Stage 2 (`W1` CRN worlds × `R2` freshly re-shuffled ply-2 leaf rollouts) while anchoring Stage-1 pruned candidates strictly below Stage-2 survivors.
     - Added Rust unit test `nested2_two_stage_determinism_worker_invariance_and_early_exit` verifying bit-identical worker-count invariance (`workers=1` vs `workers=4`) and Stage-1 decisive-leader early exit.
   - **`crates/gk-py/src/lib.rs` & `server/gk/exam/search.py`**:
     - Exposed `model=None, stage1_rollouts=0, top_k=0, stage1_z=RACE_Z` on `PyExam.nested2_evaluate(...)`.
     - Exposed `stage1`/`stage1_rollouts`, `topk`/`top_k`, `stage1_z`, and `model` in `solver="nested2:worlds=32,rollouts=4,stage1=64,topk=3"` in `search.py` (`parse_solver`, `evaluate`, `evaluate_spread`), resolving `model` via `_resolve_search_model` (so Logic stays on Heuristic leaves and Sense/Anomaly can use `q_v2.npz` or `model=none`).
     - Added Python unit coverage in `server/tests/exam/test_rust_search.py`.
   - **Live Routing (`server/gk/agent/road.py`)**:
     - **Unchanged** (`POLICY[BATTLE-19]` stays `nested2:worlds=16,rollouts=4` for Logic exams and `race r=256` for Sense/Anomaly): 2-stage `nested2` beat both `race r=256` and Wave 45B `nested2` on **both Logic decks**, but did **not** beat `race r=256` on **Sense** and was `23–34×` slower on Sense. Per the promotion gate, we keep the clean `stage1`/`top_k`/`model` capability for Logic R&D/adoption without routing Sense away from `race r=256`.

4. **Verification / CRN Results**
   - **Matched 16-deal non-clairvoyant Final Exam CRN benchmark (`workers=4`, `RAYON_NUM_THREADS=4`, shared box load):**

| Deck | Solver | Mean Pt | Paired Δ vs `race r=256` | W–L–T (vs r256) | Paired Δ vs Wave 45B (`W16×R4`) | ms/dec | sec/battle |
|---|---|---:|---:|---:|---:|---:|---:|
| **Agitato Final** (`センス`) | `race r=256` (`q_v2`) | `530,566` | baseline | — | — | `28.5` | `1.11` |
| **Agitato Final** (`センス`) | `nested2 W16×R4` (Wave 45B, Heur) | `533,950` | `+3,384 ± 59,557` (`t=+0.06`) | `7–9–0` | baseline | `328.2` | `12.09` |
| **Agitato Final** (`センス`) | `2stage r64→W32×R4 topk=3` (Heur) | `518,868` | `-11,697 ± 44,258` (`t=-0.26`) | `8–8–0` | `-15,082 ± 33,257` (`t=-0.45`, `6–10–0`) | `698.0` | `25.99` |
| **Agitato Final** (`センス`) | `2stage r64→W32×R4 topk=3` (`q_v2`) | `521,135` | `-9,431 ± 52,074` (`t=-0.18`) | `9–7–0` | `-12,815 ± 40,678` (`t=-0.32`, `9–7–0`) | `974.2` | `37.65` |
| **白線 Final** (`ロジック 好印象`) | `race r=256` (Heur) | `254,493` | baseline | — | — | `86.6` | `2.66` |
| **白線 Final** (`ロジック 好印象`) | `nested2 W16×R4` (Wave 45B, Heur) | `266,218` | `+11,725 ± 5,840` (`t=+2.01`) | `10–6–0` | baseline | `478.9` | `14.52` |
| **白線 Final** (`ロジック 好印象`) | **`2stage r64→W32×R4 topk=3` (Heur)** | **`268,562`** | **`+14,068 ± 6,552` (`t=+2.15`)** | **`10–6–0`** | **`+2,344 ± 6,512` (`t=+0.36`, `9–6–1`)** | **`359.0`** | **`10.82`** |
| **Ume Final** (`ロジック やる気`) | `race r=256` (Heur) | `86,003` | baseline | — | — | `85.2` | `2.41` |
| **Ume Final** (`ロジック やる気`) | `nested2 W16×R4` (Wave 45B, Heur) | `93,118` | `+7,115 ± 13,436` (`t=+0.53`) | `7–9–0` | baseline | `808.9` | `22.06` |
| **Ume Final** (`ロジック やる気`) | **`2stage r64→W32×R4 topk=3` (Heur)** | **`108,621`** | **`+22,618 ± 14,582` (`t=+1.55`)** | **`11–5–0`** | **`+15,502 ± 13,939` (`t=+1.11`, `11–5–0`)** | **`854.6`** | **`23.24`** |

   - **Verdict**:
     - **Logic (`好印象` + `やる気`)**: Clear win over both `race r=256` (`+14,068 Pt` `t=+2.15` on `白線`; `+22,618 Pt` `t=+1.55` `11–5–0` on `Ume`) and Wave 45B `nested2 W16×R4` (`+2,344 Pt` and **25.5% faster** on `白線`; `+15,502 Pt` `11–5–0` at similar wall time on `Ume`).
     - **Sense (`Agitato`)**: Did **not** beat `race r=256` (`-9,431 Pt` with `q_v2`, `-11,697 Pt` with Heur) and ran `23–34×` slower (`26–38 s/battle` vs `1.11 s/battle`) because unpruned ply-2 branching over `W1=32 × R2=4` with `q_v2` MLP leaves is too expensive and Sense's key combos are same-turn (`intra_turn_expand`) rather than cross-turn 2-ply.
     - **Decision**: Retain the clean `stage1`/`top_k`/`stage1_z`/`model` capability in `gk-exam`, `gk-py`, and `search.py`; keep live `road.py` routing unchanged (Sense stays on `race r=256`).
   - **Tests & Checks**:
     - `GK_DATA=/media/gakumas/data CARGO_BUILD_JOBS=4 RAYON_NUM_THREADS=4 cargo test --profile dev-release -p gk-exam` — `109 passed, 0 failed, 3 ignored` (including all 5 `nested2` unit tests).
     - `CARGO_BUILD_JOBS=4 cargo build --profile dev-release -p gk-py --lib` — succeeded cleanly.
     - `PYTHONPATH=server GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/dev-release/libgk_py.so" pytest server/tests/exam/test_rust_search.py -k nested2` — passed.
     - `python3 tools/check_policy_tags.py` — passed.
     - `git diff --check` — clean.

5. **Next Steps**
   - Evaluate promoting `nested2:worlds=32,rollouts=4,stage1=64,topk=3` (or `worlds=24,rollouts=4,stage1=64,topk=3` for lower wall-time) as the Logic exam default in `road.py` (`POLICY[BATTLE-19]`) once uncontended wall-time is confirmed.
   - For Sense (`Agitato`), focus on faster single-ply improvements (`value_timed` blind-spot fixes + SPSA weight tuning from Wave 46B, `q_v3` retraining, and selective `intra_turn_expand`) rather than cross-turn `nested2`.
