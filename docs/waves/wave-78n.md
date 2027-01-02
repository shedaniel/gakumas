# Wave 78N — Gateway `produceweb` Cache & Web Console Live-Ops / Post-Run Telemetry

## Goal

Eliminate the ~25 s uncached `GET /api/produce/runs` disk rescan in `server/gk/gateway/produceweb.py` via a per-file `(st_mtime_ns, st_size)` cache, expose read-only `AccountGuard` shadow-denial telemetry, 6-phase campaign timing, and per-idol PB deltas on the gateway API, surface them alongside W18 `final_retry` comparisons and visibility-aware polling / filters in the Web Console (`web/`), fix the 3 direct `localStorage` leaks, and restore a green `pnpm test` suite.

## Commit SHA

Report commit (branch `t3/wave-78n-web-gateway-telemetry-cache`).

## Key Changes

- **Gateway (`server/gk/gateway/produceweb.py`):**
  - Added thread-safe `_summary_cache` + `_dir_index` (`os.scandir` single-lock pass keyed by `(st_mtime_ns, st_size)`) for `list_runs()` and `latest_weekly()`, automatically invalidating modified files and pruning deleted files; reused cached summaries inside `_campaign_segment_ids()`.
  - Added read-only `AccountGuard` summary extraction (`_summarize_account_guard`) populating `ag_mode`, `ag_checks`, `ag_denies`, `ag_deny_counts`, plus campaign-wide `account_guard_summary` on `run_detail()`.
  - Added chained 6-bucket `compute_run_timing()` (`battle`, `think`, `setup`, `wait`, `scene`, `mem`) matching `tools/run_timings.py`, with per-segment JSON/JSONL `(mtime_ns, size)` caching (`_timing_cache`) and `null` fallback when timestamps are absent or zero-span.
  - Added `segments`, `campaign_origin`, and per-idol PB fields (`idol_pb_score`, `idol_pb_rank`, `idol_pb_run_id`, `pb_delta`, `is_pb`, ignoring `dry_run`) on both `list_runs()` and `run_detail()["summary"]`.
- **Web Console (`web/`):**
  - Extracted pure Zod schemas and formatting helpers into `web/src/lib/produceSchemas.ts` (re-exported by `web/src/lib/produce.ts`) with optional/defaulted `.catch(...)` schemas for `AccountGuardReport`, `FinalRetry*`, `ProduceRunTiming`, `AccountGuardSummary`, and PB fields.
  - Added `finalRetryComparison()` in `web/src/lib/produceDecision.ts` and `FinalRetryDetails` in `web/src/components/ProduceDecisions.tsx` to render W18 `retry_final` / `keep_final` / `confirm_final_ticket` Retry vs Keep `E[Eval]` ±1 SE plots, limiting-scenario highlights, 2×2 scenario matrices, observed score/rank/rivals, and ticket balance.
  - Added `web/src/components/ProduceTiming.tsx` rendering the 6-phase stacked bar with tooltips and Active/IRL/segment summary.
  - Updated `web/src/views/Produce.tsx` with `!document.hidden` visibility-aware polling, persisted `All`/`Done`/`Live`/`Shadow` filters + search (`useStored`), `PB` / clickable `±Δ vs PB` jump, segment and shadow-deny badges, and a 3-way partitioned **Guard Audit** panel (Blocked / Shadow / Allowed) with filter pills, `ag_mode`, deny counts, and the `entry.tap_reason ?? entry.reason` allowed-row fix.
  - Updated `web/src/components/LiveProduce.tsx` to refresh detail on `final_retry` steps and display the amber shadow-deny badge with tooltip.
  - Replaced all 3 direct `localStorage` calls (`web/src/components/common.tsx`, `web/src/lib/streamPrefs.ts`, `web/src/lib/decoders.ts`) with `load`/`save` from `web/src/lib/storage.ts`.
  - Added `"test": "node --test tests/*.test.mjs"` to `web/package.json` and made `web/tests/inventory.test.mjs` self-contained with inline `ItemSpec` fixtures.
- **Docs (`docs/architecture.md`, `docs/waves/`):** Updated `/api/produce/runs`, `/api/produce/runs/{run_id}`, and the Produce view specification.

## Verification Results

- **Benchmark (`produceweb.list_runs(Path("/media/gakumas/data"))`, 845 runs / ~83 MB):**
  - Cold: `26,883.5 ms` (`845` JSON parses)
  - Warm: `86.68 ms` min / `93.25 ms` median across 5 calls (`0` JSON parses; **~288× speedup**)
- **Gateway tests:** `PYTHONPATH="$PWD/server" uv run --project /home/shedaniel/.t3/projects/gakumas/server --with pytest --with httpx pytest server/tests/gateway/test_produce_web.py` → **14 passed, 0 skipped** (including Starlette routes, cache hit/invalidation/deletion, AccountGuard segment+campaign aggregation, 6-bucket chained timing, and per-idol PB ignoring `dry_run`).
- **Web checks & build:** `cd web && pnpm typecheck && pnpm test && pnpm build` → **0 TS errors**, **52/52 tests passed** (including new `final_retry`, `produceGuard`, and self-contained `inventory` tests), **Vite build succeeded** (`web/dist/` is untracked in git and not committed).
- **Hygiene:** `python3 tools/check_policy_tags.py` (`89 policy IDs match`), `git diff --check` clean, zero `localStorage` calls outside `web/src/lib/storage.ts`, zero raw hex leaks in touched `.tsx` components.

## Next Steps

- Track the separate exam/rules compiler issue (`362c7b01` dropping `item_spec` from `server/gk/exam/rules/items.json`) outside Wave 78N.
- After integrating and deploying to the live box, run `cd web && pnpm build` in the live checkout so `gk-gateway` serves the updated bundle on `:7000`.
