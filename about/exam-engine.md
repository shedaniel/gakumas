# Exam Engine

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Exam engine](../docs/architecture.md#exam-engine).*

At the heart of the agent is a fast, deterministic battle simulator for *Gakuen Idolmaster*'s turn-based exams, lessons, and アイドルへの道 stages. Originally prototyped in Python, the entire runtime engine now lives in a **shared Rust workspace** (`crates/`) exposed to Python via PyO3.

## The Rust workspace (`crates/`)

| Crate | Role |
|---|---|
| `crates/gk-rules` | Pure-Rust rule AST and JSON loader. Deserializes 100% of the compiled card, P-item, and P-drink rule databases verbatim with zero runtime text parsing. |
| `crates/gk-exam` | Flat, allocation-light battle simulator, turn/status/trigger/stance/P-drink engine, CRN racing search, known-deal beam search, coupled-deal deck evaluator, and in-loop distilled MLP inference. |
| `crates/gk-produce` | Portable produce core with zero Python dependencies for shared desktop, browser WASM, and Android use: static masterdata (`master.rs`), coupled-deal decision/scoring (`pick.rs`), offline emulator & terminal search (`sim.rs`), loadout search (`loadout.rs`, `loadout_search.rs`), and the `box_v1` interchange codec (`box_v1.rs`). |
| `crates/gk-produce-ui` | Cold UI / OCR / safety-guardrail / screen-parsing crate (`guard.rs`, `screen.rs`, `ocr_norm.rs`, `training_receipt.rs`, `event.rs`), split out so UI/OCR edits rebuild in seconds at `opt-level = 0` under `dev-release` without recompiling `-O3` `gk-exam` or `gk-produce`. |
| `crates/gk-py` | PyO3 `cdylib` (`target/release/libgk_py.so`) that exposes `PyExam`, `PyLibrary` (with `ScreenCatalog`), `PyDistillModel`, `PyProduceMaster`, `PyProduceGuard`, `rollout_deck`, `produce_*`, `guard_*`, and `inspect_produce_screen`/`parse_*` to Python with the GIL released across worker threads. |
| `crates/gk-wasm` | `wasm32-unknown-unknown` `wasm-bindgen` bindings (`GkEngine`, `1.62 MiB` gzipped + `0.36 MiB` gzipped masterdata bundle) powering the 100% client-side browser Web Worker optimizer (`site/`). |
| `crates/gk-ffi` | Panic-safe C-ABI and optional JNI bridge (`ScannerSession`, `#![deny(unsafe_code)]` core) wrapping `gk-produce-ui` and `gk-produce` for the strictly read-only Android companion scanner (`android/`). |

`server/gk/exam/sim.py`, `produce_master.py`, `produce_pick.py`, and `server/gk/agent/produce_guard.py` are thin Python facades over the Rust workspace, and `server/gk/agent/produce.py` delegates all pure screen classification and OCR-box parsing to `gk-produce::screen`—there is no duplicate pure-Python simulator, masterdata query layer, safety guard, screen classifier, or produce ranker left to drift out of sync. On one CPU core, Rust executes **~7,174 heuristic rollouts/second (~127× faster than the old Python interpreter)** and evaluates **~298 coupled decks/second/core**.

## Inside a policy rollout

Each search worker reuses a battle state across candidate deals. Sibling actions share the card catalogue, drink definitions and compiled trigger rules. Their counters, card piles and turn schedules stay independent because a card can add turns. Most action lists and pending effect batches fit on the stack. Larger batches can grow without dropping actions.

An event mask lets the engine skip hooks with no listeners. An expired trigger still gets checked on the next event, even on an unrelated hook. The engine snapshots matching and expired IDs in registration order so nested effects can remove triggers safely.

The distilled policy maps card names to model rows once per pool (plus an L1-hot `CardId`-indexed projection table for small pools on `128×64` networks), splits dense weights into aligned halves, extracts dense deltas directly from two `turn_over` scratch slots, and reuses feature and hidden buffers. On AVX2/FMA hosts the 128×64 network checks 96-float aligned buffers via three 32-bit masks, keeps Layer-1 sibling checkpoints and zone deltas in YMM registers, and visits positive rows in the same order as before. Unit tests compare the exact output bits and first winning action against a bit-exact scalar implementation across synthetic stress cases and real `q_v2.npz` battles. Search horizons, rollout budgets and tie rules are unchanged. Root race search also provides an opt-in `intra_turn_expand` mode (off by default) that deterministically chains same-turn zero-play drinks and legal cards up to any draw/redraw/random-generation boundary with zero hidden-card peeking, still returning one root action.

The Wave 4 offline replay used the same q_v2 model and 128 exam rollouts. All 256 week 17 venue grades and 672 week 8 shop grades matched, including pass counts, complete rankings and winning indices. The venue call used 746.80 CPU seconds (754.90 previously) and the shop call used 7,994.61 (9,574.56 previously). Wall times increased from 119.50 to 152.45 seconds and from 1,059.31 to 1,252.44 seconds respectively. Tests and other jobs overlapped the replay on the shared machine, so these measurements do not establish a latency improvement.

With Wave 6 merged (`distill.rs` AVX2+FMA incremental kernels on P-core 0 via `microbench_qv2_distill_eval`), `q_v2.npz` evaluation runs at **247 ns/eval incremental** (`272 ns/eval` full vs `19,595 ns` bit-exact scalar fallback, `0.0e0` max diff). In 32-seed CRN-paired Agitato final trials (`tools/exam/eval_intra_turn.py`, `workers=2`), opt-in `intra_turn_expand=True` lifted mean final score by **+15,291** (`246,816 → 262,108`, SSS `4/32 → 6/32`, Turn-1 `アイスコーヒー` `5 → 17 / 32`, `0.28s → 0.38s` think/game) at fixed `128` rollouts, and **+27,208** (`284,151 → 311,359`, Turn-1 `アイスコーヒー` `9 → 17 / 32`, `13.18s → 16.82s` think/game) at timed `1.0s` budget (`intra_turn_expand` remains `false` by default until promoted).

The workspace `[profile.release]` uses `opt-level = 3`, cross-crate `lto = "thin"`, `codegen-units = 1`, and `panic = "unwind"` (preserving PyO3 and `catch_unwind` compatibility while keeping release builds portable and faster to link than `lto = "fat"`). Alongside lossless engine and rollout-loop optimizations (dirty-masked sibling state restoration, zero-copy `Rest` evaluation, zero per-play `Arc<CardPool>`/`support_upgrades` refcount churn, exact `TriggerList` mask maintenance, inline `ceil`, and single-pass `KeyedRng` hashing), portable release builds ran the 256-grade `w17_venue.json` replay (`--workers 12`) in **70.43s wall / 540.15s CPU** in 8A (`59.32s wall / 534.02s CPU` in the quiet idle-box Wave 8 integration run on `main`, **2.01×** wall speedup vs Wave 4 with `0/256` mismatches vs Wave 7B's `77.47s` wall / `672.73s` CPU); opting into `RUSTFLAGS="-C target-cpu=native"` locally trims this further to **68.30s wall / 531.57s CPU**.

Wave 10A extended `gk-exam` for large produce card libraries and inner campaign search: `CardPool::extend_from_base` shares an immutable `Arc<BasePool>` across customized decks (with per-pool `pool_id` tracking) instead of cloning or rehashing the full ~1,045-card catalogue; `PoolVocabMap` builds a deck-compact L2-hot `proj_local` table (`build_compact` / `with_compact_for_state`) for pools exceeding 256 cards while falling back bit-exactly to `model.proj` for newly generated mid-battle cards; `SearchWorkspace` reuses battle scratch buffers and pool mappings across turns; and opt-in `AdaptiveRaceConfig` tightens CRN elimination inside non-lossless inner produce battles while leaving lossless battle search bit-exact.

## P-items

Four items now grant permanent random upgrades during Produce. [Agitato’s support review](agitato-supports.md#which-missing-items-could-affect-agitato) explains which two the account can bring and how a free upgrade can also earn stats.

The collection and inventory show when a P-item activates, what it requires and what it awards. 仲良しアルバム grants 20 Vocal and restores up to 3 HP when you choose 活動支給 or 差し入れ with at least 400 Vocal, twice per run. The produce simulator checks that condition before spending a use.

All 1,129 master entries have readable rules, including 167 upgrades. Fifteen Challenge items use their own simulator rules. An exam joined partway through can lack the history needed to calculate a bonus. The simulator still has gaps for 315 entries. Their warnings remain visible, including items that offer a card choice or change a later audition. [Coverage details](../docs/architecture.md#p-item-descriptions-across-produce-and-battle) explain how the count is checked.

## Compile once, never parse at runtime

Card, P-item, P-drink, and stage-event Japanese text is **never** regex-parsed during a battle or search:

1. **Master data extraction:** `tools/exam/masterdata.py` extracts card, P-item, P-drink, stage schedule, rival, exam-config, and card-customisation tables, plus the support-card catalog (218 cards with per-level skills and events) and the memory catalog (rollable abilities and pre-made memories), from a pinned commit of [`gakumasu-diff`](https://github.com/vertesan/gakumasu-diff) (kept in `data/master/`, never committed to git).
2. **Rule compilation:** `tools/exam/compile_rules.py` compiles the extracted text into typed JSON rules (`server/gk/exam/rules/{cards,items,drinks}.json`), attaching P図鑑 icon paths and OCR-name aliases.
3. **Zero-parser runtime:** `gk-rules` loads those JSON rules directly. Every effect (`score`, `score_pct`, `gain`, `buff`, `stance`, `zone`, `card_mod`, `delayed`, `trigger`, `growth`, `replay`, `if`, etc.) and condition executes as typed Rust enums.

This pipeline eliminated OCR card overrides entirely and pushed `gakumas-bench` `idolroad` clean rule conversion to **163/163 (100% `ok`, 0 `no`)**, with **0 `no` problems across all four bench sets** (`idolroad`, `hif`, `nia`, `hajime`) and **33/33 P-drink coverage** (including `初星スペシャル青汁X`).

## Battle mechanics modeled

The simulator models the full exam loop calibrated against recorded live battle traces and open-source engine references:

- **All three plans:** センス (集中, 好調, 絶好調, メタモルフォーゼ), ロジック (好印象, やる気, 元気 scaling), and アノマリー (強気 / 温存 / 全力 / のんびり stances, 保留, 熱意, 成長).
- **Exact status & debuff semantics:** LIFO `低下状態回復` debuff curing, `不安` (×0.667), `不調`, `スランプ`, `気まぐれ`, `低下状態無効`, stackable percentage buffs, and `直接効果で` direct-effect scoping (distinguishing card direct effects from P-item, drink, or gimmick triggers).
- **Choice points & advanced mechanics:** Interactive copy/hold popups (`初星オブジェ(紫)` etc.), `再演` self-replays, `強化状態コスト増加` resource cost doubling, `ターン追加` (added turns played at dial 1 with the last scheduled turn's type), and card customisations (`カスタマイズ`).
- **P drinks & Produce lesson mode:** P drinks execute without spending `plays_left` (`direct=False`), and Produce lesson mode (`is_lesson`, `clear_score`, `perfect_score`) terminates immediately on `perfect_score` while preserving `State.stamina` in the simulator, valuing post-lesson HP recovery (`+2 HP` per remaining turn after early `PERFECT`, capped at `max_stamina`) in lesson search, and conserving carry-over P-drinks for midterm/final exams unless needed to reach clear/perfect.

- **Waves 30–37 live-mirror parity fixes:** Fixed `RepeatEntry::turns`/`fresh` turn expiration and dedup (`d407661b`), `王者の風格` delayed seal plus dimmed-hand unplayable-card guarding (`0fea7e9c`), and Wave 36D Logic `好印象` parity (`55369ae8`: `好調`/`絶好調`/`集中`/`熱意` excluded from `好印象` scoring, SP lessons have no T4 gimmick, and top-level card `Effect::If` predicates snapshot into a pre-effect bitmask) — achieving **`0 Pt` mirror error** across all 7 battles of Live Run #10 (`Agitato` `SSS 21,744`) and Live Run #11's `白線` Midterm, and lifting `白線` 50-run CRN `p90 +1,057` (`>=SSS 10% → 16%`).

Across recorded live traces with customisations applied, the engine achieves **91–92% exact single-play score** and **89–91% exact status parity** against the real game (reaching `0 Pt` mirror error on calibrated Run #10 Sense and Run #11 Logic Midterm battles).

## Exact backward Fisher–Yates reshuffle modeling

On アイドルへの道, retries with the same memory set on the same stage share a **fixed deterministic deal**. Controlled scripted trials (`E0–E3b` on 氷渡香名江 stage 12, confirmed retroactively on 有村麻央 stages 10 and 12) revealed the game's exact reshuffle algorithm:

- When the draw pile empties, the game shuffles `discard` (in **discard-entry order**: played non-`once` cards enter when played, remaining hand cards enter left-to-right at turn end) using **backward Fisher–Yates** (`for i = n-1 down to 1: swap(arr[i], arr[floor(u_k * (i+1))])`) and draws from the **front** (`arr[0], arr[1], …`).
- All reshuffles (`R1 → R2 → …`) consume from **one continuous uniform RNG stream** (`u_0, u_1, …`).

`deals.py` decomposes observed reshuffles into `[lo_k, hi_k)` uniform intervals and intersects them across retries. Both Python and Rust (`gk_exam::engine::reshuffle_discard`) sample directly from those intervals—meaning once a deal has been seen, steps pinned to a single swap index become **100% deterministic**, letting the search plan accurately across reshuffles.

### Trained copies during exams

A second blue plus can appear on a trained card, even when the deck has only one copy. The controller checks the full preview against the earned edit, including costs, added effects and durations. A changed standalone score requires two matching reads. The simulator keeps that value on the verified copy through replay. One bad preview prompts a fresh read. Repeated failures on the same hand exclude that title for the decision, and persistent uncertainty pauses play.

### Checking a battle after a restart

The engine applies opening items once and keeps the observed hand, piles and stamina. During play it checks status readings against the running simulation and visible counters. A drink stays unconfirmed until the toolbar and changed buffs agree. A missing opening card blocks retry verification.

The December 13 finals illustrate why these checks matter. With the closing counters verified against saved screenshots, the simulator reproduces both 最高傑作 finishes at **207,892** and **388,906**. These are closing-play checks using earlier action history. The action logs alone do not establish every buff.
