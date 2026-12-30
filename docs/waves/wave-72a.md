# Wave 72A — Completely Remove `q_v2.npz` Across Repository

## Goal

Completely remove `q_v2.npz` auto-loading, default-path discovery, WASM bundling, Anomaly default routing, and active-code/test/doc references across Rust, Python, WASM, tools, web, `site/`, `docs/`, and `about/`. All three plans (Logic `ロジック`, Sense `センス`, and Anomaly `アノマリー`) now run pure Rust heuristic rollouts by default, while `DistillModel` (`crates/gk-exam/src/distill.rs`) remains cleanly available strictly as an opt-in interface (`GK_DISTILL_POLICY`, `--model`, `battle_policy=distilled`) for future retrained models (`q_v3`).

## Commit SHA

- Branch: `t3/wave-72a-remove-q-v2-npz` (committed locally; not pushed)

## Key Changes

- **Rust core (`crates/`):**
  - `crates/gk-exam/src/search.rs`: `should_use_heuristic_for_state` now returns `true` for all plans (`POLICY[BATTLE-12]`); updated unit test to `should_use_heuristic_for_state_defaults_to_heuristic_for_all_plans`.
  - `crates/gk-exam/src/distill.rs`, `crates/gk-exam/tests/intra_turn.rs`, `crates/gk-exam/tests/search_tests.rs`: removed `find_qv2_path` / `load_real_qv2` and all `q_v2.npz` disk loads; replaced with synthetic 128×64 `DistillModel` parity/AVX2 tests and heuristic intra-turn tests so tests always execute with zero `q_v2.npz` dependency.
  - `crates/gk-produce/src/pick.rs`, `retry.rs`, `sim.rs`, `bin/produce_sim.rs`, `bin/training_replay.rs`, `examples/*.rs` (7 examples), `tests/`: `should_use_heuristic_for_deck` now returns `true` for all plans (`POLICY[PICK-03]`); Anomaly final retry now succeeds with `model: None` (explicit `BattlePolicyMode::Distilled` still fails closed); removed `q_v2.npz` auto-detection in `produce_sim.rs` (`--model` is opt-in only) and removed `find_q_v2_npz()` / `q_v2.npz` loads in `training_replay.rs`, examples, and tests.
  - `crates/gk-py/src/lib.rs`, `crates/gk-wasm/src/lib.rs`: updated `should_use_heuristic` docstring and switched `gk-wasm` parity/bundle tests to pure heuristic (`None`) with zero `q_v2.npz` dependency.
- **Python server & tests (`server/`):**
  - `server/gk/exam/_rust.py`: removed `_DEFAULT_POLICY_NAME = "q_v2.npz"` and all disk auto-discovery (`$GK_DATA/models/q_v2.npz`, `~/.cache/gk-research/q_v2.npz`); `default_policy_path()` returns `None` unless `GK_DISTILL_POLICY` is explicitly set.
  - `server/gk/exam/search.py`, `memsets.py`, `server/gk/agent/produce_evidence.py`: `_prefer_heuristic` delegates to `should_use_heuristic` for all plans; removed `models/q_v2.npz` fingerprint path.
  - `server/tests/exam/test_rust_search.py`, `test_produce_pick.py`, `server/tests/agent/test_terminal.py`, `server/tests/test_box_v1_and_wiki.py`: updated to verify zero auto-discovery, pure-heuristic defaults across all 3 plans (including Anomaly), and explicit opt-in overrides.
- **Tools, Web, Site (`tools/`, `web/`, `site/`):**
  - `tools/export_wasm_bundle.py`, `site/src/worker/{useEngineWorker.ts,engine.worker.ts,protocol.ts}`: removed `q_v2.npz` default bundling and `./wasm/q_v2.npz` fetch.
  - `tools/build_computed_wiki.py`, `tools/agent/produce_replay.py`, `tools/colab/README.md`, `tools/exam/{agitato_search.py,agitato_validation.py,produce_deck_review.py,train_distill.py}`, `web/tests/produceWeekly.test.mjs`: removed all `q_v2.npz` default paths and references (immutable historical `.jsonl` archives and `tools/exam/archive/agitato/` left untouched as historical records).
- **Docs & About (`docs/`, `about/`):**
  - Updated `docs/decision-policy.md` (`POLICY[PICK-03]`, `POLICY[BATTLE-12]`), `docs/architecture.md`, `docs/setup.md`, `docs/public-release.md`, `about/README.md`, `about/search-and-ml.md`, `about/produce-agent.md`, and `about/roadmap.md`.
- **On-disk artifact noted (not deleted by subagent):**
  - `/media/gakumas/data/models/q_v2.npz` (325,917 bytes) — ready for removal by orchestrator alongside service restart / `libgk_py.so` rebuild.

## Verification

- `git grep -niI "qv2\|q_v2" -- crates/ server/ web/ site/ docs/decision-policy.md`: **0 matches** (and **0 matches** in active `tools/` excluding immutable historical `tools/exam/archive/` and `*.jsonl` experiment logs).
- `cargo check -p gk-exam --tests` & `cargo check -p gk-produce --tests --examples`: **passed** (0 errors, 0 warnings).
- `cargo check --target wasm32-unknown-unknown -p gk-rules -p gk-exam -p gk-produce`: **passed** (0 errors, 0 warnings).
- `cargo test -p gk-rules -p gk-exam --lib`: **2 passed** (`gk-rules`) + **36 passed, 1 ignored** (`gk-exam`).
- `cargo test -p gk-exam --test parity`: **47 passed**.
- `cargo test -p gk-exam --test intra_turn`: **5 passed**.
- `GK_DATA=/media/gakumas/data cargo test -p gk-produce --lib`: **160 passed, 3 ignored**.
- `GK_DATA=/media/gakumas/data cargo test -p gk-wasm --lib`: **4 passed, 1 ignored**.
- `cargo build --profile dev-release -p gk-py`: **passed** (0 warnings).
- `pytest` (`test_rust_search.py`, `test_search.py`, `test_produce_pick.py`, `test_box_v1_and_wiki.py`, `test_terminal.py`): **131 passed** (2 pre-existing live-data-dependent failures unrelated to `q_v2`: `test_real_stage_snapshots_value_and_search` and `test_wave69b_dedup_bit_exact_parity_with_rust_produce_terminal` on refreshed live `memories.json`).
- `python3 -m unittest discover -s tools/exam -p 'test_agitato_*.py'`: **10 passed**.
- `python3 tools/check_policy_tags.py`: **81 policy IDs match the decision policy**.
- `git diff --check`: **clean**.

## Next Steps

- Rebuild `target/release/libgk_py.so` on the live box, remove `/media/gakumas/data/models/q_v2.npz`, and restart `gk-actions` cleanly.
