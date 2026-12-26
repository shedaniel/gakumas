# Wave 51C — Wall-Time Capped Exact Endgame `<=3` (`max_ms` & `node_limit_t3` in `endgame.rs`)

## 1. Goal

Add a clean, deterministic node and wall-time budget (`node_limit_t3`, `max_ms`) with iterative-world CRN evaluation across `worlds_t3` to `crates/gk-exam/src/endgame.rs` (plus `gk-py` bindings), targeting `< 500 ms` mean and `< 2,000 ms` p99 tail latency on `rem_turns == 3`, and re-benchmark `endgame<=3` against the current live baseline (`race r=256 + endgame<=2 (W32)`) on 50 matched CRN Final Exam deals across Sense `Agitato`, Logic `好印象` (`白線`), and Logic `やる気` (`Ume`).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/cap-exact-endgame`).

## 3. Key Changes

- **`crates/gk-exam/src/endgame.rs` (`POLICY[BATTLE-20]`):**
  - Added `node_limit_t3: usize` (`0` = use `node_limit`, tighter per-candidate per-round DFS node budget at `rem_turns >= 3`) and `max_ms: u64` (`0` = disabled for strictly bit-deterministic offline runs) to `EndgameConfig`.
  - Replaced monolithic per-candidate `rem_turns >= 3` evaluation with **iterative-world CRN evaluation** across `0..worlds_t3`: each round `wi` evaluates all unique root candidates on the same `t3` CRN world `wi` (`t3_world_slice = Some(wi)`), caching round-0 world-independent candidates (`!used_t3_world`) across subsequent rounds.
  - Added zero-overhead deadline checks (`Instant::now()` is never called when `max_ms == 0`; when `max_ms > 0`, checked at world-round boundaries and every `1024` nodes with a shared `AtomicBool` across worker threads). If `max_ms` expires mid-round, the incomplete round is discarded so all root candidates stay strictly CRN-paired over the exact same `completed_rounds` worlds; if even round 0 (or a `rem_turns <= 2` solve) exceeds `max_ms`, it falls back cleanly to `race r=256` (`crate::search::evaluate`).
  - Added 3 unit tests: `node_limit_t3_terminates_cleanly_and_is_deterministic`, `max_ms_zero_is_strictly_bit_deterministic_at_t3`, and `max_ms_clean_termination_and_paired_unbiasedness` (symmetric distinct-`CardId` cards remain CRN-paired under tight and moderate `max_ms`).
- **`crates/gk-py/src/lib.rs`:**
  - Exposed optional `node_limit_t3=0` and `max_ms=0` keyword arguments on `PyExam.endgame_evaluate`.
- **`crates/gk-exam/tests/endgame_bench.rs`:**
  - Added `wave51c_capped_endgame_crn_benchmark` comparing `race r=256 + endgame<=2 (W32, w=4)` against uncapped and capped `endgame<=3` configs on 50 matched CRN Final Exam deals.
- **`docs/decision-policy.md`:**
  - Updated `POLICY[BATTLE-20]` with `node_limit_t3`, `max_ms`, iterative-world CRN slicing, and the Wave 51C post-Wave 49A benchmark results.

## 4. Verification / CRN Results

### 50-Deal Matched-CRN Final Exam Benchmark (`GK_BENCH_DEALS=50`, `workers=4` per solver, 3 SSR drinks)

Baseline across all 3 archetypes: `race r=256 + endgame<=2 (W32, w=4)` (current live Sense config, post-Wave 49A Sense heuristic fixes).

| Archetype | Arm | Base Pt | Cand Pt | Paired Δ Pt ± SE | t-stat | W–L–T | Exam Mean ms (p99) | Tail-3 Mean ms (p99) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Sense `Agitato`** | `race r=256 + eg<=2 (W32)` [base] | 131,765 | 131,765 | `+0 ± 0` | `+0.00` | `0W–0L–50T` | 3,363.8 (6,380.2) | 231.6 (2,239.6) |
| **Sense `Agitato`** | `eg<=3 W8×4 k4 nl3=50k ms=0` | 131,765 | 131,795 | `+31 ± 172` | `+0.18` | `3W–3L–44T` | 4,343.9 (11,174.3) | 1,211.7 (8,283.0) |
| **Sense `Agitato`** | `eg<=3 W8×4 k4 nl3=4k ms=0` | 131,765 | 131,795 | `+31 ± 172` | `+0.18` | `3W–3L–44T` | 4,306.1 (11,624.6) | 1,174.0 (8,733.4) |
| **Sense `Agitato`** | `eg<=3 W8×4 k4 nl3=4k ms=400` | 131,765 | 131,706 | `-59 ± 190` | `-0.31` | `2W–5L–43T` | 3,807.0 (6,413.8) | **674.8 (1,811.6)** |
| **Sense `Agitato`** | `eg<=3 W8×4 k4 nl3=8k ms=500` | 131,765 | 131,695 | `-70 ± 190` | `-0.37` | `2W–6L–42T` | 3,850.2 (6,869.7) | 718.0 (2,246.8) |
| **Sense `Agitato`** | `eg<=3 W12×4 k4 nl3=6k ms=600` | 131,765 | 131,745 | `-20 ± 127` | `-0.16` | `2W–4L–44T` | 4,081.9 (7,156.8) | 949.7 (2,658.9) |
| **Sense `Agitato`** | `eg<=3 W8×4 k0 nl3=4k ms=500` | 131,765 | 131,733 | `-31 ± 187` | `-0.17` | `2W–4L–44T` | 3,910.0 (6,671.2) | 777.8 (2,284.1) |
| **Logic `好印象` (`白線`)** | `race r=256 + eg<=2 (W32)` [base] | 147,175 | 147,175 | `+0 ± 0` | `+0.00` | `0W–0L–50T` | 2,807.3 (7,604.9) | 151.3 (3,024.1) |
| **Logic `好印象` (`白線`)** | `eg<=3 W8×4 k4 nl3=50k ms=0` | 147,175 | 146,820 | `-355 ± 386` | `-0.92` | `5W–3L–42T` | 3,671.0 (15,923.8) | 1,015.0 (13,734.1) |
| **Logic `好印象` (`白線`)** | `eg<=3 W8×4 k4 nl3=4k ms=0` | 147,175 | 146,820 | `-355 ± 386` | `-0.92` | `5W–3L–42T` | 3,401.3 (10,527.6) | 745.4 (5,759.8) |
| **Logic `好印象` (`白線`)** | `eg<=3 W8×4 k4 nl3=4k ms=400` | 147,175 | 146,976 | `-199 ± 355` | `-0.56` | `5W–2L–43T` | 3,093.2 (7,992.0) | **437.2 (1,876.2)** |
| **Logic `好印象` (`白線`)** | `eg<=3 W8×4 k4 nl3=8k ms=500` | 147,175 | 146,820 | `-355 ± 386` | `-0.92` | `5W–3L–42T` | 3,090.1 (8,070.0) | 434.1 (2,037.5) |
| **Logic `好印象` (`白線`)** | `eg<=3 W12×4 k4 nl3=6k ms=600` | 147,175 | 146,820 | `-355 ± 386` | `-0.92` | `5W–3L–42T` | 3,208.7 (8,148.3) | 552.8 (2,273.3) |
| **Logic `好印象` (`白線`)** | `eg<=3 W8×4 k0 nl3=4k ms=500` | 147,175 | 146,820 | `-355 ± 386` | `-0.92` | `5W–3L–42T` | 3,124.5 (8,449.9) | 468.5 (1,961.1) |
| **Logic `やる気` (`Ume`)** | `race r=256 + eg<=2 (W32)` [base] | 66,095 | 66,095 | `+0 ± 0` | `+0.00` | `0W–0L–50T` | 2,093.8 (7,310.0) | 127.2 (2,580.2) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W8×4 k4 nl3=50k ms=0` | 66,095 | 66,128 | `+32 ± 112` | `+0.29` | `5W–2L–43T` | 2,327.3 (7,421.8) | 360.8 (3,932.5) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W8×4 k4 nl3=4k ms=0` | 66,095 | 66,128 | `+32 ± 112` | `+0.29` | `5W–2L–43T` | 2,380.8 (8,647.8) | 414.3 (7,586.3) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W8×4 k4 nl3=4k ms=400` | 66,095 | 66,077 | `-18 ± 118` | `-0.15` | `4W–3L–43T` | 2,249.6 (5,718.2) | 283.0 (2,730.2) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W8×4 k4 nl3=8k ms=500` | 66,095 | 66,077 | `-18 ± 118` | `-0.15` | `4W–3L–43T` | 2,263.7 (5,759.0) | 297.1 (2,450.1) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W12×4 k4 nl3=6k ms=600` | 66,095 | 66,076 | `-19 ± 116` | `-0.17` | `3W–2L–45T` | 2,353.9 (5,959.1) | 387.3 (3,007.7) |
| **Logic `やる気` (`Ume`)** | `eg<=3 W8×4 k0 nl3=4k ms=500` | 66,095 | 66,077 | `-18 ± 118` | `-0.15` | `4W–3L–43T` | 2,254.3 (6,084.4) | 287.8 (2,613.8) |

### Key Findings

1. **Latency cap achieved its target:** `max_ms=400, nl3=4k` (`W8×4, k=4`) slashed Sense `Agitato` tail-3 p99 from `33.7 s` (Wave 47D) / `8,283 ms` (uncapped `w=4`) down to **`1,811.6 ms`** (with `rem_turns == 3` marginal mean `674.8 - 231.6 = 443.2 ms < 500 ms`), and cut Logic `白線` tail-3 p99 from `13,734 ms` to **`1,876.2 ms`** (`437.2 ms` mean).
2. **Post-Wave 49A Sense baseline already captured the Wave 47D `+1.8k` gap:** Wave 49A (`de0055aa`, Sense `value_timed` & `PlanWeights` fixes) lifted `race r=256 + eg<=2 (W32)` on Sense `Agitato` from `128,191 Pt` (Wave 47D) to **`131,765 Pt`** (`+3,574 Pt`, already `+1,856 Pt` above Wave 47D's `eg<=3`). Against this stronger baseline, even uncapped `eg<=3 (W8×4, k=4, nl3=50k, ms=0)` adds only `+31 ± 172 Pt` (`t=+0.18`, `3W–3L–44T`), and wall-time capped `eg<=3` trails slightly (`-20` to `-70 Pt`) on Sense and `-199` to `-355 Pt` on Logic `白線`.

### Tests & Checks

- `CARGO_BUILD_JOBS=4 cargo test --profile dev-release -p gk-exam`: all unit & integration tests pass (14/14 endgame unit tests).
- `CARGO_BUILD_JOBS=4 cargo check --profile dev-release -p gk-py`: clean.
- `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
- `git diff --check`: clean.

## 5. Next Steps

- **Keep live `road.py` on `endgame=2` (`POLICY[BATTLE-20]`)**; keep `endgame<=3` with `node_limit_t3` and `max_ms` as an opt-in bounded capability rather than enabling it live without a positive CRN gain over the post-Wave 49A `race r=256 + eg<=2 (W32)` baseline.
