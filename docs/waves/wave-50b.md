# Wave 50B — DRY Cleanup 3A/3B: Archive One-Off `tools/exam/agitato_*` Scripts & Document `tools/colab/`

## Goal

Reduce clutter in `tools/exam/` by archiving completed one-off December 2026 Agitato study scripts, standalone `.rs` probes, `.jsonl` trial archives, and companion archive tests into `tools/exam/archive/agitato/` while preserving every `agitato_*` file actively referenced by `server/`, `crates/`, `server/tests/`, or active tools, and document `tools/colab/` in `docs/architecture.md`.

## Commit SHA

- Local branch `t3/archive-agitato-tools` (recorded in `git log`; not pushed by sub-agent).

## Key Changes

1. **Full repo-wide reference audit (`git grep` across `server/`, `crates/`, `tools/`, `docs/`, `about/`):**
   - Identified **13 actively-referenced `agitato_*` files** (plus 2 companion unit tests `test_agitato_{formations,validation}.py`) that must remain directly in `tools/exam/`:
     - `agitato_dance_early.json` (`server/gk/agent/supervised.py`, `server/tests/agent/test_{campaign_replay,terminal}.py`, `crates/gk-produce/examples/agitato_joint.rs`, `tools/exam/{campaign_setups.json,pitem_coverage.py}`)
     - `agitato_differential.rs` (`crates/gk-produce/src/campaign.rs` via `#[path = "../../../tools/exam/agitato_differential.rs"]`)
     - `agitato_placement.py`, `agitato_search.py` (`server/tests/exam/test_agitato_placement.py`, `tools/exam/eval_intra_turn.py`)
     - `agitato_candidate.py` and its transitive dependencies `agitato_formation_confirmation.{py,jsonl}`, `agitato_formations.{py,jsonl}`, `agitato_validation.py`, `agitato_validation_baseline.jsonl`, `agitato_rerolls.py` (`tools/agent/produce_preflight.py`, `server/tests/agent/test_produce_preflight.py`)
     - `agitato_pair.py` (`tools/exam/produce_deck_review.py`)
2. **Archived 65 historical files into [`tools/exam/archive/agitato/`](../../tools/exam/archive/agitato/README.md):**
   - Moved **61** one-off `agitato_*` scripts/probes/archives (including 5 standalone `.rs` probes, 2 shell wrappers, 10 `.jsonl`/`.json` archives, and 44 historical `.py` scripts) plus **4** companion archive unit tests (`test_agitato_{dance_validation,joint,student,transfer}.py`).
   - Updated relative `Path(__file__).resolve().parents[2]` → `parents[4]` (14 files), `agitato_differential.sh` repo-root `cd`, `agitato_joint.py` / `agitato_validation_chart.py` kept-file paths, and added lightweight `tools/exam` `sys.path` shims (23 files) so archived scripts and unit tests remain directly runnable.
   - Added [`tools/exam/archive/agitato/README.md`](../../tools/exam/archive/agitato/README.md) documenting archived vs. active files and how to run archived unit tests.
3. **Documentation & link hygiene:**
   - Updated **129** links/commands across **13** markdown files in `docs/` and `about/` (`docs/architecture.md`, `docs/decision-policy.md`, `docs/setup.md`, and 10 `about/agitato-*.md` pages) to point to `tools/exam/archive/agitato/`.
   - Documented [`tools/colab/`](../../tools/colab/README.md) (dataset exporters `export_exam_dataset.py` / `export_produce_dataset.py`, schema-parity tests `test_colab_tools.py`, and Colab GPU notebooks `train_q_v3.ipynb` / `train_produce_value.ipynb`) and `tools/exam/archive/agitato/` in [`docs/architecture.md`](../architecture.md).
   - Zero edits to `crates/` or `server/gk/`.

## Verification

- `python3 tools/check_policy_tags.py`: **pass** (`81 policy IDs match the decision policy`).
- `git diff --check`: **clean** (zero whitespace/conflict issues).
- `py_compile` across all 44 archived `.py` files: **44/44 passed**.
- Active `tools/exam` unit tests (`python3 -m unittest discover -s tools/exam -p 'test_agitato_*.py'`): **10/10 passed**.
- Archived unit tests (`python3 -m unittest discover -s tools/exam/archive/agitato -p 'test_agitato_*.py'`): **17/17 passed**.
- `server/tests/exam/test_agitato_placement.py`: **3/3 passed**.
- `tools/colab/test_colab_tools.py`: **9/10 passed** (1 test requires built `libgk_py.so`, skipped/unavailable in fresh worktree since `crates/` was untouched).

## Next Steps

- Ready for main-agent integration and push.
