# Archived Agitato Historical Study Scripts (`tools/exam/archive/agitato/`)

One-off offline experiment scripts, standalone Rust probes, trial archives (`.jsonl` / `.json`), and companion archive unit tests from the December 2026 `葛城リーリヤ【Agitato】` study campaigns (archived in Wave 50B).

## What is archived here

- **Campaign & weekly decision studies:** `agitato_activity_*`, `agitato_class.py`, `agitato_early_shop*`, `agitato_future_deck*`, `agitato_grade_picks.py`, `agitato_growth.py`, `agitato_ledger.py`, `agitato_levels.py`, `agitato_medal*`, `agitato_midterm*.py`, `agitato_progression.py`, `agitato_retry*.py`, `agitato_second_review.py`, `agitato_shop_budget.py`, `agitato_supports.py`, `agitato_textbook.py`, `agitato_w7.py`, `agitato_w13_delete.py`, `agitato_w17_*.py`, `agitato_week_controls.json`, `agitato_differential.sh`.
- **Dance & joint validation archives + tests:** `agitato_dance_{build.sh,chart.py,deck.jsonl,deck_confirmation.jsonl,validation.py,weekly_confirmation.jsonl}`, `agitato_deck_smoke.py`, `agitato_joint.{py,jsonl}`, `agitato_validation_{chart.py,confirmation.jsonl,exploratory.jsonl,pilot.jsonl}`, `test_agitato_dance_validation.py`, `test_agitato_joint.py`.
- **Battle activation, screening, order & student distillation studies + standalone `.rs` probes:** `agitato_activation.{py,rs}`, `agitato_adaptive.{py,rs}`, `agitato_budget_results.py`, `agitato_criteria.py`, `agitato_memory_{grants,pair,review}.py`, `agitato_offer_check.{py,rs}`, `agitato_order_{probe,results}.py`, `agitato_student.{py,rs}`, `agitato_student_model.json`, `agitato_transfer.{py,rs}`, `test_agitato_student.py`, `test_agitato_transfer.py`.

## What remains active in `tools/exam/`

The following 13 `agitato_*` files (plus 2 companion unit tests) remain in `tools/exam/` because they are actively referenced by `server/`, `crates/`, `server/tests/`, or active tools:

- `agitato_dance_early.json` — referenced by `server/gk/agent/supervised.py`, `server/tests/agent/test_{campaign_replay,terminal}.py`, `crates/gk-produce/examples/agitato_joint.rs`, `tools/exam/{campaign_setups.json,pitem_coverage.py}`.
- `agitato_differential.rs` — included by `crates/gk-produce/src/campaign.rs` via `#[path = "../../../tools/exam/agitato_differential.rs"]`.
- `agitato_placement.py` & `agitato_search.py` — imported by `server/tests/exam/test_agitato_placement.py` and `tools/exam/eval_intra_turn.py`.
- `agitato_candidate.py` (and its transitive dependencies `agitato_formation_confirmation.{py,jsonl}`, `agitato_formations.{py,jsonl}`, `agitato_validation.py`, `agitato_validation_baseline.jsonl`, `agitato_rerolls.py`, plus `test_agitato_{formations,validation}.py`) — imported by `tools/agent/produce_preflight.py` and verified by `server/tests/agent/test_produce_preflight.py`.
- `agitato_pair.py` — imported by `tools/exam/produce_deck_review.py`.

## Running archived unit tests

```bash
python3 -m unittest discover -s tools/exam/archive/agitato -p 'test_agitato_*.py'
```
