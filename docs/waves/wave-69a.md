# Wave 69A: Derive Web Forecast Directly from Live Ops

## 1. Goal

Eliminate the separate web-only `legend_stats_v1` weekly forecast predictor (`server/gk/agent/weekly.py` → `produce_weekly_forecast`) and make the web console's `予測評価値` chart (`ProduceWeekly.tsx`) derive 100% directly from live ops' actual `produce_terminal` (W1–W17) and `produce_final_retry` (W18) evaluations.

## 2. Commit SHA

`pending` (branch `t3/wave-69a-web-forecast-from-live-ops`, pure Python + TypeScript, zero Rust changes)

## 3. Key Changes

- **`server/gk/gateway/produceweb.py`**:
  - Added shared `grade_quantiles()` (linear-interpolated `p10`/`p90` from per-seed `grades`) and preserved `p10`/`p90` inside `compact_terminal_report()` while still stripping bulky `grades` arrays.
  - Added `merge_weekly_forecasts()`, `forecast_point_from_event()`, `_campaign_segment_ids()`, and `derive_live_ops_weekly()` to derive W1–W18 weekly forecast points directly from multi-segment `.jsonl` live-ops `terminal` (`source="terminal"`) and `final_retry` (`source="final_retry"`) records, taking the latest evaluation per week, lazily recovering `p10`/`p90` from `evidence/<run_id>/events.jsonl` for pre-Wave-69A archives, and falling back to legacy `weekly.read_saved()` only when a run has zero live-ops records.
  - Wired `with_weekly()` and `run_detail()` to use `derive_live_ops_weekly()`.
- **`server/gk/agent/terminal.py`**:
  - Attached `p10` and `p90` to every ranked row in `evaluate()` directly from the `grades` array already returned by Rust `produce_terminal` (zero extra simulations).
- **`server/gk/agent/produce.py` & `server/gk/agent/campaign_state.py`**:
  - Removed all 3 `weekly.queue(...)` calls (and the dead `opening_battle` construction block) so live runs no longer spawn background `legend_stats_v1` forecasts.
  - Updated `ProduceState.from_dict()`, live `terminal`/`final_retry` step recording, and `campaign_state` resume to use `produceweb.forecast_point_from_event()`, `produceweb.merge_weekly_forecasts()`, and `produceweb.derive_live_ops_weekly()`.
- **`web/src/lib/produceWeekly.ts` & `web/src/components/ProduceWeekly.tsx`**:
  - Extended `WeeklyForecast` schema to accept `source: "terminal" | "final_retry" | "live" | "replay"` and optional `decision` label, prioritizing live-ops (`terminal`/`final_retry`) over legacy (`live`/`replay`).
  - Displayed clean source labels (`Terminal`, `Final Retry`, `Live`, `Replay`) and the winning `decision` label in the chart footer and tooltip.
- **`docs/architecture.md`**: Updated Weekly Produce forecast specification to document live-ops derivation.

## 4. Verification Results

- **Real Run #27 (`/media/gakumas/data/produce/runs/20261229-105406`..`123354`, actual `SS+ 18,984`, read-only):**
  - Extracted all 18 weeks (`W01`–`W17` `source="terminal"`, `W18` `source="final_retry"`) directly from live ops:
    - W01: `14,972` (`12,737–17,469`) vs legacy `13,891`
    - W04: `16,550` (`14,670–18,383`) vs legacy `13,902`
    - W10: `16,178` vs legacy `13,065`
    - W14: `18,120` (`16,885–20,116`) vs legacy `14,964`
    - W16: `18,337` (`15,951–21,351`) vs legacy `16,405`
    - W17: `18,376` (`16,255–20,600`) vs legacy `16,460`
    - W18: `17,550` (`15,889–19,210`, `final_retry`) vs legacy `16,138` (`15,233–17,171`)
- **Web tests & build:** `node --test tests/produceWeekly.test.mjs` (`4/4 passed`), `pnpm run typecheck` (`tsc -b`, 0 errors), `pnpm run build` (`vite build` clean).
- **Python tests:** `test_produce_web.py`, `test_weekly_forecasts.py`, `test_exam_entry.py`, and targeted `test_terminal.py` all passed.
- **Checks:** `python3 tools/check_policy_tags.py` (`81 policy IDs match`) and `git diff --check` clean.

## 5. Next Steps

- Critic review and merge into `main`; future live runs will automatically log `p10`/`p90` inline on every `terminal` decision with zero background forecast overhead.
