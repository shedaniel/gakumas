# Public Release Architecture & `box_v1` Export Specification

> **Status:** Design specification (Wave 68-Doc). Defines the two-piece public release architecture, the shared `box_v1` account-box interchange format, the shared Rust core boundary (`PyO3` / `wasm32` / `UniFFI`), and milestones **PR1–PR4**.

This document specifies how the internal 学マス Agent engine (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`) is packaged for public players **without running any backend compute servers, without asking users to manually tick cards/abilities, and without touching or automating the game**.

---

## 1. Product Vision & Non-Goals

The public release consists of **two decoupled, privacy-preserving pieces** connected by a single versioned payload (`box_v1`):

1. **Static Client-Side Computed Wiki & Personalized Optimizer Website** (100% static hosting — GitHub Pages / Cloudflare Pages, zero backend compute or user accounts):
   - **Generic Computed Wiki & Rankings (zero user input):** Every tier rating, card value, and recommendation is **actually simulated** offline via `produce_sim` and common-random-numbers (CRN) matched sweeps (`ΔEval ± SE`), never hand-voted tier lists:
     - **Support Cards:** LB0 → LB4 scaling curves per idol, plan (`センス` / `ロジック` / `アノマリー`), and scenario (`初` レジェンド, later `N.I.A` / `H.I.F`), showing marginal ΔEval per limit break.
     - **Skill Cards & `特別指導` Customizations:** Coupled-deal and full-campaign ΔEval for base vs `+` upgrades and `特別指導` custom picks.
     - **P-Drinks:** Slot value and reserve-timing deltas by plan and exam turn schedule.
     - **Idols:** Plan/stat-weight profiles, baseline ceiling distributions, and best-in-slot reference decks.
     - **Reference Loadouts & Best Rentals:** Precomputed optimal 5-own + 1-rental support formations and top friend-rental priorities per idol/plan.
   - **Personalized Optimizer (1-click import, 100% client-side WASM + Web Workers):**
     - Imports the player's `box_v1` payload via URL fragment (`#box=v1.<payload>`), pasted share string, or local `.json` file upload. Because URL fragments are never transmitted in HTTP requests, **the player's box never leaves their browser**.
     - Compiles `gk-rules` + `gk-exam` + `gk-produce` to `wasm32-unknown-unknown` and executes multi-threaded search across a browser **Web Worker** pool using the same pinned masterdata bundle as the desktop engine.
     - Solves:
       - **Produce Loadouts:** Optimal 5-own + 1-rental support card + 4-memory formations for any owned idol/plan/scenario (`loadout.rs` / `loadout_search.rs`).
       - **Idol Road & Contest Memsets:** Multi-rollout memory-set ranking (`gk-exam` CRN rollouts) for Idol Road stages 1–27 and Contest seasons.
       - **Personalized Pull / Limit-Break ΔEval:** Exact counterfactual `ΔEval ± SE` of pulling a banner support/idol or spending limit-break shards **given the player's actual box**, rather than generic whales-only assumptions.

2. **Non-Interactive Android Companion Scanner App** (strictly read-only, zero game input):
   - Uses Android `MediaProjection` screen capture plus a minimal floating scan-counter pill (`SYSTEM_ALERT_WINDOW`) while the **human user naturally scrolls** through their Supports, Memories, and Idols screens.
   - Runs on-device OCR + deduplication + screen parsing via the shared Rust `gk-produce-ui` crate (compiled via **UniFFI / JNI**) and masterdata name snapping (`gk-produce::resolve`). Nothing is uploaded to any server.
   - Exports a compact `box_v1` payload as:
     - a `deflate-raw` + `base64url` share string (clipboard),
     - a 1-tap `#box=v1.<payload>` deep-link that opens directly into the static web optimizer, or
     - a plain `box_v1` JSON file.
   - **Optional Future Extension:** Read-only live Exam / Idol Road battle advisor overlay powered by on-device `gk-exam` (strictly suggestion-only, `budget_ms ≈ 150`).

### Explicit Non-Goals

- **Zero manual card/ability ticking UI:** The website will **not** build a tedious 300-checkbox inventory entry form. Users either browse the zero-input Computed Wiki or import a scanned `box_v1` payload in one click (manual JSON inspection/editing remains possible for power users, not as a primary UI).
- **Zero automated game input on the companion app:** The Android companion app **never** requests `AccessibilityService`, never injects taps, clicks, swipes, or key events, never modifies memory/files, and never drives the game. All scrolling and navigation are performed solely by the user.
- **Zero backend compute or telemetry:** No server-side simulator API, no account login, and no server-side storage of player inventories. All heavy generic sweeps happen offline in CI/batch jobs (`tools/` → static JSON); all personalized search runs in client-side WASM.

---

## 2. Shared Rust Core Architecture

All portable game rules, battle simulation, produce loadout/campaign scoring, masterdata resolution, and OCR-box screen parsing live in the single Rust workspace (`crates/`). Zero rules or parser logic is duplicated in TypeScript, Python, or Kotlin:

```mermaid
flowchart LR
    subgraph Core["Shared Rust Core (crates/)"]
        R["gk-rules\n(Master AST & byte-slice loader)"]
        E["gk-exam\n(Battle sim, CRN race, beam, distill MLP)"]
        P["gk-produce\n(Masterdata, loadout & sim, resolver)"]
        U["gk-produce-ui\n(OCR norm, screen parser, safety guard)"]
        R --> E
        R --> P
        E --> P
        R --> U
        P --> U
    end

    subgraph Bindings["Thin Target Bindings"]
        PY["gk-py (PyO3)\nDesktop Python host"]
        WASM["gk-wasm (wasm-bindgen)\nBrowser Web Workers"]
        FFI["gk-ffi (UniFFI / JNI)\nAndroid Kotlin shell"]
    end

    subgraph Targets["Runtime Surfaces"]
        DESK["Internal Desktop Agent\n(server/gk/, tools/ CRN sweeps)"]
        WEB["Static Web App\n(Computed Wiki + Client Optimizer)"]
        AND["Android Companion App\n(Read-only MediaProjection Scanner)"]
    end

    E --> PY
    P --> PY
    U --> PY
    PY --> DESK

    R --> WASM
    E --> WASM
    P --> WASM
    WASM --> WEB

    P --> FFI
    U --> FFI
    E -. "future battle advisor" .-> FFI
    FFI --> AND

    DESK -- "Offline CRN sweeps\n(static wiki JSON)" --> WEB
    AND -- "box_v1 (#box=v1....)\n100% local handoff" --> WEB
```

### Crate Portability Invariant

All five portable crates (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`, `gk-wasm`) depend exclusively on pure-Rust crates (`serde`, `serde_json`, `smallvec`, `thiserror`, `web-time`, `wasm-bindgen`) with zero native C/system libraries. Wave 68A landed `wasm32-unknown-unknown` runtime safety (`web_time::Instant` + single-thread `gk_exam::clamp_workers` + sequential fast paths avoiding `std::thread::scope`), portable `&[u8]` / `&str` bundle loaders across `gk-rules`, `gk-exam`, and `gk-produce`, and the `crates/gk-wasm` `GkEngine` crate (`cargo check --target wasm32-unknown-unknown` and `--release` `.wasm` build green).

---

## 3. Shared `box_v1` Export Schema Specification

`box_v1` is the canonical, compact, versioned interchange format exported by the Android companion scanner (and optionally converted from the desktop agent's `$GK_DATA/inventory/{supports,memories}.json`) and imported by the client-side WASM optimizer.

### 3.1 Mapping from Existing Inventory & `gk-produce` Fields

Every identifier in `box_v1` uses the exact pinned `gakumasu-diff` masterdata IDs already stored in `$GK_DATA/inventory/supports.json`, `$GK_DATA/inventory/memories.json`, and deserialized by `crates/gk-produce/src/loadout.rs` (`InvSupport`, `InvMemory`, `InvStats`, `InvAbility`, `InvCard`, `InvItem`). Display names, rarities, stat types (`vo`/`da`/`vi`/`assist`), and OCR debug payloads (`ocr`, `confidence`, `runner_up`) are **omitted** because the WASM optimizer resolves all static metadata deterministically from the pinned masterdata bundle.

| Source (`inventory/*.json` & `crates/gk-produce/src/loadout.rs`) | `box_v1` field | Notes |
|---|---|---|
| `SupportInventory.scraped_at` / `MemoryInventory.scraped_at` | `exported_at` | ISO-8601 UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`) |
| `InvSupport.{id, level, limit_break}` | `supports[k]` = `[id, lv, lb]` | Compact 3-tuple; `id` is master `s_card-*`, `lv` is `u32` (1–60), `lb` is `u32` (0–4, nullable if unknown) |
| Owned P-Idols (`IdolCard`) | `idols[k]` = `[idol_card_id, lb, training_lv]` | `idol_card_id` (`i_card-*`), `lb` (才能開花 0–4), `training_lv` (特訓段階 0–6, optional/nullable) |
| `InvMemory.idol_card_id` | `memories[k].i` | Master `i_card-*` (optional if unresolved) |
| `InvMemory.plan` | `memories[k].p` | Plan code: `"S"` (`センス`), `"L"` (`ロジック`), `"A"` (`アノマリー`); loader also accepts full JP strings |
| `InvMemory.stats.{vo, da, vi}` | `memories[k].s` | `[vo, da, vi]` integer triplet (`InvStats`) |
| `InvMemory.abilities[].id` | `memories[k].a` | Array of master `MemoryAbility` IDs (`ability-*`); `level` is already encoded in the master ID |
| `InvMemory.cards[]` (`id`, `upgraded`, `custom`, `produce`) | `memories[k].c` | Array of compact tuples: `[card_id, upgraded(0\|1), custom, produce?(1)]` where `custom` is `0` (none), integer badge count, or picks array `[0, 1]` matching `InvCard.custom` |
| `InvMemory.items[].id` | `memories[k].t` | Optional array of master P-item IDs (`pitem_*`); omitted when empty |
| `InvMemory.phase` | `memories[k].ph` | Optional `"mid"` (`EndAuditionMid`); omitted for default `"ProduceStart"` |
| `InvMemory.rank` / `idx` | `memories[k].r` / `idx` | Optional rank string (`"SS+"`, `"SSS"`, …) and list index for UI display only |
| Friend rental pool (optional) | `friend_rentals` | Optional array of `[s_card_id, lv, lb]` tuples for fixed friend-list rentals; omitted if user searches against any max-LB rental |

### 3.2 Concrete JSON Example

```json
{
  "schema": "box_v1",
  "exported_at": "2026-12-29T16:00:00Z",
  "master_rev": "2026-12-27",
  "idols": [
    ["i_card-kllj-3-004", 2, 6],
    ["i_card-kllj-3-001", 1, 6]
  ],
  "supports": [
    ["s_card-3-0017", 50, 2],
    ["s_card-3-0110", 45, 4],
    ["s_card-3-0030", 45, 1]
  ],
  "memories": [
    {
      "i": "i_card-kllj-1-001",
      "p": "S",
      "s": [1123, 2209, 2137],
      "a": [
        "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal_sp-exam_status_enchant-exam_turn_timer-exam_stamina_consumption_down-03-001",
        "ability-p_cd-memory-vocal-450-001-p_memory_skill-common-p_trigger-produce_start-no_description-vocal_growth_rate_addition-02-001"
      ],
      "c": [
        ["p_card-01-men-2_011", 1, 0, 1],
        ["p_card-01-ido-3_246", 1, 0],
        ["p_card-01-act-2_001", 1, [0, 1]]
      ],
      "t": ["pitem_01-3-346-0", "pitem_00-3-027-0"]
    }
  ],
  "friend_rentals": [
    ["s_card-3-0069", 60, 4]
  ]
}
```

### 3.3 Validation & Forward-Compatibility Rules

1. **Version gate:** Parsers must require `schema === "box_v1"`. Future breaking changes bump to `box_v2` (prefix `#box=v2.<payload>`).
2. **Unknown fields & IDs:** Unknown top-level or per-memory fields are ignored; unknown masterdata IDs (e.g., a brand-new banner card scanned before the web bundle updates) are skipped with a non-fatal warning badge rather than failing the whole import.
3. **Conservative clamping:** Matching `gk-produce::loadout::resolve_support`, null/missing support levels default to `1`, levels exceeding the limit-break cap clamp to the cap, and memories with missing `p` infer their plan from `idol_card_id` / cards (`infer_memory_plan`).
4. **Canonical normalization:** `supports` are deduplicated by `id` (keeping the highest `(lb, lv)` if scanned twice during scrolling); `memories` are deduplicated on-device by `(idol_card_id, stats, sorted(abilities), sorted(cards))` before export.

### 3.4 Wire Encoding & Size Budget

For 1-click sharing and URL-fragment handoff, `box_v1` JSON is minified (UTF-8, no insignificant whitespace) and encoded as:

```text
#box=v1.<base64url_nopad(deflate_raw_level9(utf8_minified_json))>
```

- **Compression:** Raw DEFLATE (`RFC 1951`, `deflate-raw`, level 9; `gzip` also accepted on JSON file uploads). Supported natively in modern browsers via `CompressionStream("deflate-raw")` / `DecompressionStream("deflate-raw")`, in Rust via `flate2`, and on Android via `java.util.zip.Deflater(9, /*nowrap=*/true)`.
- **Encoding:** URL-safe Base64 (`RFC 4648 §5`, `-` and `_`, no `=` padding).
- **Privacy:** Placed strictly in the URL **fragment** (`#box=...`), never in query parameters (`?box=...`), so browsers never transmit the user's inventory to static hosts, CDNs, or referrer headers.

#### Empirical Size Budget (Measured on Real Scraped Inventory)

Measured directly against real scraped records from `$GK_DATA/inventory/{supports,memories}.json` (109 supports, 209 memories, extrapolated to target box sizes):

| Box Size | Minified JSON | `deflate-raw` (L9) | `base64url` Fragment Length | Transport Fit |
|---|---:|---:|---:|---|
| 150 supports, 0 memories | 3.5 KB | 444 B | 592 chars | Instant URL / QR code |
| 150 supports, 50 memories | 47.1 KB | 3.6 KB | 4,832 chars | Instant `#box=v1....` deep-link |
| 150 supports, 150 memories | 130.7 KB | 8.2 KB | 10,882 chars | Instant `#box=v1....` deep-link |
| **150 supports, 250 memories** | **207.0 KB** | **12.6 KB** | **16,802 chars** | **Safe `#box=v1....` deep-link (Chrome/Safari/Firefox support ≥64 KB–2 MB fragments)** |

If a power user exceeds ~400 memories (fragment > 28 KB), the Android scanner offers 1-tap clipboard share string (`v1.<payload>`) or `.json` file export alongside the deep-link so Android `Intent` binder limits (~1 MB) and browser URL bar limits are never hit.

### 3.5 Shared Rust Codec, WASM API & CLI Reference

- **Shared Rust crate (`crates/gk-produce/src/box_v1.rs`):** Pure-Rust, `wasm32-unknown-unknown`-clean codec (`BoxV1`, `BoxIdol`, `BoxSupport`, `BoxMemory`, `BoxMemoryCard`, `BoxV1ValidationReport`, `BoxV1Error`) with fail-closed version/bounds/ID validation and lossless bidirectional conversion (`BoxV1::from_inventory(&Inventory)`, `BoxV1::to_inventory() -> Result<Inventory, String>`).
- **WASM entry points (`crates/gk-wasm/src/lib.rs`):**
  - `GkEngine::validate_box_v1(box_v1_json: &str) -> Result<String, JsValue>` — validates structure/bounds fail-closed and cross-checks IDs against the loaded masterdata catalogs (returning non-fatal warnings for unknown future IDs).
  - `GkEngine::search_loadout_box_v1(box_v1_json: &str, request_json: &str) -> Result<String, JsValue>` — validates `box_v1`, converts via `BoxV1::to_inventory()`, and runs the shared `search_loadout` / `fast_search_loadout` path directly without duplicating `Inventory` parsing.
- **Python wire-codec CLI (`tools/box_v1.py`):**
  ```bash
  # Export desktop inventory to canonical box_v1 JSON and print fragment size stats
  python3 tools/box_v1.py export-inventory --inventory "$GK_DATA/inventory" --out /tmp/box_v1.json --fragment

  # Encode a box_v1 JSON (or inventory dir) to a #box=v1.<payload> fragment
  python3 tools/box_v1.py encode --in /tmp/box_v1.json

  # Decode a #box=v1.<payload> fragment, share string, or full URL back to JSON
  python3 tools/box_v1.py decode '#box=v1....' --pretty
  ```

---

## 4. Non-Interactive Android Companion Scanner Flow

1. **Start session:** User opens the companion app, taps **Start Scan**, grants Android `MediaProjection` permission, and switches to 学マス.
2. **Floating pill (`SYSTEM_ALERT_WINDOW`):** A tiny non-focusable pill in the corner displays live counters (`Supports: 42 · Memories: 18 · [Done]`). It intercepts **zero** game touches and never uses `AccessibilityService`.
3. **Passive scroll capture:** As the user naturally browses their Support list, Memory list/detail pages, or Idol roster:
   - Frames are throttled (~2–4 fps) and skipped while scrolling motion is detected (cheap frame-diff gate).
   - Settled frames run on-device OCR (ML Kit Japanese / PP-OCRv5 mobile ONNX) into text boxes.
   - `gk-produce-ui` (via UniFFI) classifies the screen, parses support headers / memory tabs, and snaps every name/ability/card/item against the bundled masterdata via `gk-produce::resolve`.
   - Parsed entries merge into an in-memory deduplicated set; the pill counter increments on each newly captured record.
4. **Local export:** User taps **[Done]** → app encodes `box_v1` locally and opens `https://<static-host>/#box=v1.<payload>` in the system browser (or copies `v1.<payload>` / saves `box_v1.json`).

---

## 5. Public Release Milestone Roadmap (PR1–PR4)

Public release workstreams sit alongside M4/M5 and strictly reuse the shared Rust core without branching engine logic.

| Milestone | Scope | Exit Criteria |
|---|---|---|
| **PR1 — WASM-Ready Rust Core** | Add byte-slice (`&[u8]` / `&str`) masterdata and `box_v1` loaders to `gk-rules`, `gk-exam`, and `gk-produce`; create `crates/gk-wasm` (`wasm-bindgen`) with `wasm32-unknown-unknown` CI build and a Web Worker harness. | `cargo check --target wasm32-unknown-unknown` green across `gk-rules`, `gk-exam`, `gk-produce`, `gk-wasm`; browser Web Worker executes `loadout_search` and `gk-exam` rollouts with bit-identical results to native x86_64/arm64 on deterministic seeds. |
| **PR2 — Offline CRN Sweeps & Static Computed Wiki** | Add reproducible batch sweep scripts under `tools/` generating versioned static JSON datasets (Support LB0→LB4 curves, Skill Cards & `特別指導`, P-Drinks, Idols, Reference Loadouts & Rentals with `ΔEval ± SE` and seed provenance) + build the zero-input static Computed Wiki frontend. | Static site builds to pure HTML/JS/CSS/JSON (`0` backend endpoints); every published ranking table cites sweep commit, masterdata revision, seed count, and `± SE`; deployed cleanly to static hosting. |
| **PR3 — Client-Side WASM Personalized Optimizer** | Wire `#box=v1.<payload>`, share-string paste, and JSON upload into the static site; run multi-worker WASM search for Produce loadouts, Idol Road / Contest memsets, and personalized pull/LB `ΔEval ± SE`. | Importing a 150-support / 250-memory `box_v1` fragment completes in <200 ms; 4-worker WASM loadout search produces ranked Produce & Road loadouts in <10 s on a mid-range laptop/phone with zero network requests after page load. |
| **PR4 — Non-Interactive Android Companion Scanner** | Build thin Kotlin Android app (`MediaProjection` + floating counter pill + on-device OCR + `gk-ffi` UniFFI wrapper around `gk-produce-ui` & `gk-produce::resolve`) exporting `box_v1`. | Zero `AccessibilityService` / input-injection permissions in `AndroidManifest.xml`; user-scrolled scan of 100+ supports and 150+ memories achieves ≥98% masterdata snap accuracy against desktop inventory ground truth and opens directly into the PR3 optimizer via `#box=v1....`. |

### 5.1 Offline CRN Computed Wiki Generator (`tools/build_computed_wiki.py`)

Generates the versioned static JSON datasets (`manifest.json`, `supports.json`, `cards.json`, `drinks.json`, `idols.json`) for `初` レジェンド by invoking the compiled release Rust `produce_sim` binary with matched Common Random Numbers (CRN) seeds (zero re-implemented game logic):

```bash
# Fast end-to-end smoke build (4 seeds, 2 SSR supports/plan + LB0 vs LB4 curve)
python3 tools/build_computed_wiki.py --quick --out-dir /tmp/wiki_smoke

# Full CRN sweep (32 seeds, all plan-eligible SSR supports + top-10 LB0 vs LB4 curves)
python3 tools/build_computed_wiki.py \
  --data-dir "$GK_DATA" \
  --out-dir /tmp/wiki_full \
  --seeds 32 \
  --workers 0
```

Options: `--data-dir <dir>` (default `$GK_DATA` / `/media/gakumas/data`), `--rules-dir <dir>`, `--out-dir <dir>`, `--seeds <N>`, `--seed <N>`, `--quick`, `--workers <N>`, `--max-supports <N>`, `--produce-sim <path>`, `--model <path>`.

### 5.2 Static Computed Wiki & Client-Side WASM Optimizer (`site/`)

The static frontend under `site/` (React 19 + TypeScript + Vite + Tailwind CSS v4, zero backend compute, zero manual card/ability ticking UI) reads `./data/{manifest,supports,cards,drinks,idols}.json` (with a built-in `./data-sample/` preview fallback when `site/public/data/` is not yet populated) and runs `gk-wasm` off the main thread in `site/src/worker/engine.worker.ts`.

```bash
# Install dependencies and run unit tests (cross-checked against tools/box_v1.py)
cd site && pnpm install && npm test && npm run typecheck

# Generate offline CRN wiki datasets into site/public/data/ (gitignored)
python3 tools/build_computed_wiki.py --quick --out-dir site/public/data

# Optional: compile crates/gk-wasm + export bundle.json & q_v2.npz into site/public/wasm/
# (requires wasm-pack or wasm-bindgen-cli; set SKIP_WASM_BUNDLE=1 to skip bundle export)
bash site/scripts/build_wasm.sh

# Or export only the masterdata + Q-model browser bundle (stdlib-only)
python3 tools/export_wasm_bundle.py --data-dir "$GK_DATA" --out-dir site/public/wasm

# Local dev server or static production build (deploy site/dist/ to GitHub Pages / Cloudflare Pages)
cd site && npm run dev
cd site && npm run build
```

### 5.3 Companion Scanner Core (`crates/gk-ffi`) & Read-Only Android Scaffold (`android/`)

Wave 68C adds the PR4 foundation:

- **`crates/gk-ffi`** (`crate-type = ["cdylib", "staticlib", "rlib"]`): pure-Rust companion scanner core (`#![deny(unsafe_code)]` across core logic, with an isolated panic-safe C-ABI boundary in `crates/gk-ffi/src/c_abi.rs` and an optional `jni` feature in `crates/gk-ffi/src/jni_bridge.rs` exporting the exact `NativeScannerBridge` JNI entry points). Exposes stateful `ScannerSession`:
  - `ScannerSession::new(catalogs_json)` — reuses `gk_produce::MasterResolver::from_json_bundle` directly.
  - `ScannerSession::ingest_scene(ocr_scene_json)` — classifies scenes via `gk_produce_ui::inspect_produce_screen` + inventory-screen detection, snaps observed supports / memories / P-idols against masterdata, infers support limit breaks from rarity-aware level caps (`SSR 40..=60`, `SR 30..=50`, `R 20..=40` step 5), deduplicates into canonical `BoxV1` state (retaining highest `(limit_break, level)` for supports and `(limit_break, training_level)` for idols, plus canonical `memory_dedupe_key` for memories), and returns live `ScanProgress` JSON.
  - `ScannerSession::export_box_v1_json()` — validates fail-closed via `BoxV1::validate()` and returns canonical minified `box_v1` JSON.
- **`android/`**: strictly read-only Kotlin + Jetpack Compose companion app scaffold (`android/README.md`):
  - `AndroidManifest.xml` declares **only** `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PROJECTION`, and `POST_NOTIFICATIONS` — **zero** `BIND_ACCESSIBILITY_SERVICE`, **zero** input-injection permissions, and **zero** `INTERNET` permission.
  - `ScreenCaptureService.kt`: read-only `MediaProjection` + `VirtualDisplay` + `ImageReader` frame grabber throttled to ~1.5 FPS (`650 ms`) with a coarse luma-diff stillness gate.
  - `NativeScannerBridge.kt`: thin JNI/C-ABI bridge to `libgk_ffi.so`.
  - `BoxV1Exporter.kt`: pure Kotlin `Deflater(BEST_COMPRESSION, nowrap=true)` + `Base64.URL_SAFE | NO_PADDING | NO_WRAP` encoder producing `#box=v1.<payload>` matching `tools/box_v1.py` & `site/src/lib/boxV1.ts` byte-for-byte, launching the static optimizer directly via `Intent.ACTION_VIEW`.
  - `MainActivity.kt`: minimal Start/Stop Scan UI with live Supports / Memories / Idols counters and **Open in Optimizer** / **Copy `#box=v1` Link** / **Export `.json`** actions (zero manual card/ability ticking UI).
