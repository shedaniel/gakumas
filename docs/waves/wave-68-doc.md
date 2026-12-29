# Wave 68-Doc — Public Release Architecture & `box_v1` Export Schema Specification

## Goal
Specify the two-piece public release architecture (static client-side Computed Wiki + WASM Personalized Optimizer, and strictly read-only non-interactive Android Companion Scanner), the compact versioned `box_v1` interchange schema, the shared Rust core boundary (`PyO3` / `wasm32` / `UniFFI`), and milestones **PR1–PR4** — docs-only with zero code or live-service edits.

## Commit SHA
`pending` (branch `docs/public-release-spec`)

## Key Changes
- **Created [`docs/public-release.md`](../public-release.md):**
  - Documented the two-piece product vision and explicit non-goals (**zero manual card/ability ticking UI**, **zero automated game input** on the companion app, **zero backend compute**).
  - Specified the **Static Client-Side Computed Wiki & Personalized Optimizer** (offline `produce_sim` / CRN `ΔEval ± SE` wiki sweeps for Supports LB0→LB4, Skill Cards & `特別指導`, P-Drinks, Idols, Reference Loadouts & Best Rentals; plus 1-click `#box=v1.<payload>` client-side WASM + Web Worker optimizer for Produce loadouts, Idol Road/Contest memsets, and personalized pull/LB `ΔEval`).
  - Specified the **Non-Interactive Android Companion Scanner** (`MediaProjection` + floating scan-counter pill while the user naturally scrolls, on-device OCR + UniFFI `gk-produce-ui` deduplication/parsing, local `box_v1` export, and optional future read-only `gk-exam` battle advisor overlay).
  - Defined the compact **`box_v1` JSON schema** grounded directly in `$GK_DATA/inventory/{supports,memories}.json` and `crates/gk-produce/src/loadout.rs` (`InvSupport`, `InvMemory`, `InvStats`, `InvAbility`, `InvCard`, `InvItem`), with `deflate-raw` + `base64url` `#box=v1.<payload>` wire encoding and empirical size budgets measured from real scraped inventory (`150 supports + 250 memories` = `207.0 KB` raw → `12.6 KB` deflated → `16,802` base64url chars).
  - Added a Mermaid `flowchart LR` architecture diagram of `gk-rules` / `gk-exam` / `gk-produce` / `gk-produce-ui` → `PyO3` / `wasm32` / `UniFFI` and the **PR1–PR4** milestone roadmap.
- **Indexed `docs/public-release.md` in:**
  - [`docs/roadmap.md`](../roadmap.md) (added Public Release PR1–PR4 summary table and link in the Overview & Architecture convergence section).
  - [`about/README.md`](../../about/README.md) (added Public Release row in the Component guide table).
  - [`docs/waves/README.md`](README.md) (added Wave 68-Doc row at the top of the reverse-chronological index).

## Verification Results
- Verified `box_v1` wire-size estimates empirically against `/media/gakumas/data/inventory/{supports,memories}.json` (`109` supports, `209` memories).
- `python3 tools/check_policy_tags.py`: clean.
- `git diff --check`: clean.

## Next Steps
- Review `docs/public-release.md` and proceed to **PR1** (`wasm32-unknown-unknown` byte-slice masterdata loaders + `crates/gk-wasm`).
