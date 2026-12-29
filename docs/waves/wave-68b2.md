# Wave 68B-2 — Static Computed Wiki & Client-Side WASM Optimizer (`site/`)

## 1. Goal

Implement Public Release PR3: a 100% static, zero-backend-compute TypeScript + Vite + React + Tailwind web application under `site/` serving the zero-input CRN Computed Wiki (Supports with `LB0 → LB4` curves, Skill Cards & `特別指導`, P-Drinks, Idols & top rentals) and the 1-click `#box=v1.<payload>` Client-Side WASM Personalized Optimizer running `gk-wasm` inside a dedicated Web Worker (with strictly zero manual card/ability ticking UI).

## 2. Commit SHA

`pending` (branch `t3/wave-68b2-static-wiki-and-optimizer`)

## 3. Key Changes

- **Static App Scaffolding (`site/`):**
  - `site/package.json`, `site/tsconfig.json`, `site/vite.config.ts`, `site/index.html`, `site/src/index.css`, `site/src/main.tsx`, `site/src/App.tsx`.
  - Relative `base: "./"` and ES module worker bundling so `site/dist/` deploys cleanly to GitHub Pages or Cloudflare Pages.
  - Checked-in minimal sample fixture under `site/public/data-sample/{manifest,supports,cards,drinks,idols}.json` plus an empty-state instructions banner with 1-click sample preview when `site/public/data/` has not been populated yet.
- **Generic Computed Wiki Tabs (zero user input):**
  - `site/src/components/SupportsTab.tsx`: plan filter (`センス` / `ロジック` / `アノマリー`), sortable paired CRN `ΔEval ± SE`, `mean_eval`, `p90_eval`, `pass_rate`, and `LB0 → LB4` curve comparison.
  - `site/src/components/CardsTab.tsx`: plan/type/customizable search & filters, pick rates, `Δ vs Plan Mean`, and `特別指導` customization options with P-point costs.
  - `site/src/components/DrinksTab.tsx`: plan-filtered ranked table with observation rate, final held count, `Δ vs Plan Mean`, and effect lines.
  - `site/src/components/IdolsTab.tsx`: search/filter modeled P-Idols with plan/specialty badges, Vo/Da/Vi base stats + growth rates, signature card/item, and top rental priorities.
- **Client-Side `box_v1` Codec & WASM Web Worker Optimizer (zero manual card ticking UI):**
  - `site/src/lib/boxV1.ts`: pure-browser `DecompressionStream('deflate-raw')` / `CompressionStream('deflate-raw')` + unpadded `base64url` codec with fail-closed structural validation matching `tools/box_v1.py` and `crates/gk-produce/src/box_v1.rs`.
  - `site/src/worker/protocol.ts`, `site/src/worker/engine.worker.ts`, `site/src/worker/useEngineWorker.ts`: off-main-thread Web Worker wrapping `GkEngine.validate_box_v1` and `GkEngine.search_loadout_box_v1` with graceful status reporting when `public/wasm/gk_wasm.js` has not yet been built.
  - `site/src/components/OptimizerTab.tsx`: auto-imports `#box=v1.<payload>` on page load / `hashchange`, plus paste share string / drop `box_v1.json`, box summary + validation warnings, and ranked personalized loadout results.
  - `site/scripts/build_wasm.sh`: reproducible script building `crates/gk-wasm` into `site/public/wasm/` via `wasm-pack` or `cargo + wasm-bindgen`.
- **Unit Tests & Hygiene:**
  - `site/src/lib/boxV1.test.ts`: cross-checks TypeScript `#box=v1.<payload>` decoding & encoding directly against real vectors from `tools/box_v1.py`, plus fail-closed negative tests (corrupt base64url, wrong prefix, `v != 1`, invalid JSON, out-of-bounds fields).
  - Updated `.gitignore` (`site/dist/`, `site/public/data/`, `site/public/wasm/`, `*.wasm`, `site/tsconfig*.tsbuildinfo`), `docs/public-release.md` (§5.2), `docs/setup.md`, and `docs/waves/README.md`.

## 4. Verification

- `cd site && npm test`: **7 passed, 0 failed** (including live cross-checks with `python3 tools/box_v1.py`).
- `cd site && npm run typecheck` (`tsc --noEmit`): **0 errors, 0 warnings**.
- `cd site && npm run build` (`tsc --noEmit && vite build`): **clean production build** (`dist/index.html` 0.71 kB, `engine.worker.js` 6.52 kB, CSS 33.16 kB / 6.55 kB gzip, JS 279.70 kB / 83.10 kB gzip).
- `python3 tools/check_policy_tags.py` and `git diff --check`: clean.

## 5. Next Steps

- Install `wasm-pack` or `wasm-bindgen-cli` in CI/release environment and wire a static Pages workflow running `build_computed_wiki.py`, `site/scripts/build_wasm.sh`, and `site/` build.
- Proceed to PR4 (non-interactive Android companion scanner exporting `#box=v1.<payload>`).
