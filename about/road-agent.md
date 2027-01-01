# Road Agent (アイドルへの道)

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § アイドルへの道 battles](../docs/architecture.md#アイドルへの道-battles).*

**アイドルへの道 (Idol Road)** is a free-to-retry, 27-stage tower per idol where memory loadouts, stage gimmicks, and turn sequencing decide whether you clear 3★ (1st place) or push high scores on Stage 24. Because retries cost zero AP, it is both a major end-game mode and the proving ground for the agent's battle AI.

## End-to-end automation (`road-clear` & `road-play`)

The road agent (`server/gk/agent/road.py`, `memories.py`, `memform.py`) automates the full loop from the home screen:

- **`road-scout`:** Walks the アイドルへの道 idol list, records cleared stages and star counts, and optionally inspects an idol's setup, deck, P items, and stage schedule (retiring cleanly for free).
- **`road-memories`:** Opens the stage memory picker and catalogues every memory an idol owns—reading its ステージ総合力, as-Main stats/%, as-Sub deltas, 6 skill cards (matched visually via P図鑑 icons), items, and `制限`/`重複` flags—in ~3–4.5 minutes per idol.
- **`road-play`:** Takes over an already-open battle: reads the deck (including in-battle customised card text), P items, and turn schedule, syncs a live Rust mirror on every play, searches for the best card/choice, and streams live rankings to the console's Battle Assist panel. P items read off the 所持Pアイテム tab snap to their master-data entries (canonical name and master text; description lines, wrapped tails and duplicates are dropped, and produce-map-only items are left out of the battle). See [docs/architecture.md § OCR names resolve to masterdata](../docs/architecture.md#ocr-names-resolve-to-masterdata).
- **`road-clear`:** Drives an idol across stages in sequence—forming the best memory set, probing setup 応援/トラブル icons, playing battles, retrying with alternative lines or equivalent sets on misses, early-retiring doomed attempts, and seamlessly resuming mid-battle if the game restarts.

## Offline memory-set ranking (`memsets.py`)

Picking memories purely by the game's **ステージ総合力** often leaves huge score on the table—a slightly lower-power set with better skill cards, synergy, or type multipliers can outscore it dramatically.

Before a stage's first attempt, `memform.py` runs `tools/exam/memsets.py` offline:

1. **Exact stage multipliers:** Computes each candidate set's Vo/Da/Vi % from master exam-config curves (`stagepct.py`).
2. **Tiered simulation:** Screens thousands of Main + Sub combinations with fast Rust coupled-deal greedy rollouts (`gk_py.rollout_deck`), then runs **128-rollout `race` simulations** on the top candidates (32 rollouts previously undervalued 集中 decks).
3. **Live verification & re-rank:** Forms the top finalists and the ステージ総合力 baseline in the picker to read their exact preview % and stamina, re-ranks them with 32 race games each, and commits the winner.

On its first live test (藤田ことね Stage 24), the ranked set beat the ステージ総合力 set 194k vs 115k in simulation and immediately set a new live best of **219,575** (up from 196,938).

## Fixed-deal exploitation & retries

Because アイドルへの道 deals are deterministic per `(idol, stage, memory set)`:

- **Known-order search:** Every completed or retired battle is recorded into `data/road/deals/`. On the next try of that set, the mirror knows the upcoming draw order—and, once reshuffles are observed, the inferred backward Fisher–Yates intervals—so the solver plans against the **real** draws instead of random averages.
- **Smart exploration:** On retry #2 of a promising deal, `deals.explore` picks untried moves that are statistically tied with the solver's top choice, testing alternative lines at zero expected-value cost.
- **Set rotation & early retire:** After two misses on a deal, `road-clear` rotates to another set within the ranker's confidence band (getting a fresh deal). If no rollout in a search can reach the rival's target score, `doom.py` retires the attempt immediately instead of wasting minutes finishing a doomed battle.

## Battle speed, reliability & live results

Three timing and reliability passes cut wasted wall-clock time without weakening search:

- **Search-ahead (`ahead.py`):** Starts searching the next turn/play on the predicted state while the game finishes its play animation and HUD settle, keeping the result whenever the live read matches.
- **Compact single-canvas HUD OCR & pixel-gated settle:** `ocr_regions` 2D-packs HUD and digit crops into a single compact white canvas (`<= 540` px wide, `<= 960` px tall) with height-proportional horizontal spacing (`max(gap, 48, 3*h)`) and `>= 24` px shelf spacing, and requests OCR-only reads (skipping YOLO) for HUD crops and popup scrolls. On lessons and exams, `lesson_meter` and `digit-9.png` recover occluded/noisy countdown digits via glyph templates, `lesson_hud` detects orange `+N` extra-turn suffixes (such as `0 +1` from `私がスター`), `_read_lesson_hud` falls back to isolated padded single-crop OCR when `meter` or `hp` yields no alphanumeric read, and `hand` labels filter out upper-strip icons/badges (`cy >= hand_top + 0.35 * hand_h`). `_wait_ready` gates initial reads on local `SKIP` / hand-stillness checks and skips duplicate OCR confirmation when all dynamic HUD and hand ROI pixels stay calm; `_landed` returns directly once local `SKIP` disappearance is confirmed on a follow-up frame; clean label-verified turns skip the per-turn `_selection_scene` OCR+YOLO call; and `read_piles` skips a full-deck retry when an unrepeated pass already matches the tab count, zone counts, and tracked campaign deck. In live Produce validation, this delivered a **3.11× Battle OCR speedup** (`1,045 s → 336 s`, Wave 14C Agitato) and **`0` in-battle interruptions and `0` deck/item retries in the W18 Final Exam** of the Wave 15 Logic `葛城リーリヤ【白線】` campaign (Midterm 1st `49,928 Pt`, Final 3rd `207,781 Pt`, after W10–W14 fixes landed).
- **Pipelined popups & concurrent reads:** Overlaps OCR with scrolling on status/schedule/deck popups and starts choice-point races the moment a card is tapped.
- **Fast status sync & misplay protection:** Reads the multi-page status list only on event turns, every 6 turns when HUD scalars match the mirror with complete stage rules (every 4 turns if a rule is partial or a scalar is missing), or immediately on any divergence; reuses the settled Lesson T1 HUD when no status popup opened; verifies a selected card's detail-panel title before the second tap so neighbor misplays don't happen; and replays the battle's JSONL trace on resume so hidden `以降` triggers and delayed effects survive a game restart.
- **Reading close decisions.** Each saved battle trace now pairs the top five actions with the value the solver ranked and the number of rollouts for each. This lets you see why a play that saves a drink can beat a higher predicted lesson score. Older traces only show the score estimates.
- **Resuming lessons and exams.** Replay remembers the original lesson targets and how the solver valued the outcome. It reconstructs the effects of past actions once, then uses the visible drink inventory for the next decision. Two saved Week 7 and Week 9 screens exposed a gap where OCR missed every drink even though the bottles were visible. The controller now checks their artwork on the inventory row before planning.
- **Partial bottle reads.** A stage edge obscured the water bottle during the midterm, leaving only the protein drink in the plan. The controller now checks circular rims and empty cup symbols before concluding that a drink is gone. Replaying the saved turns four and seven recovered both bottles.

- **Waves 64–67 battle & Road hardening:** Wave 64A-4 and Wave 66A-1 cut live battle latency by polling cropped frames, caching verified `Pアイテム` across battles, trying `_read_hand_slots` before full-frame reads, and calibrating `_hud_pixels_stable` on core ROIs only (raising `pixel_stable` acceptance from `0%` to `89.1%` with `0%` false accepts and helping set a new `26.1m` Produce Battle active-time record in Run #26). On Idol Road itself, Waves 66C–66E hardened the `選択` copy overlay against oversized blurred background cards, reordered hand tiles (order-independent 1-to-1 bijection matching), and transient frames; Waves 67A–67C taught `Run.home()` to advance cleanly past post-stage ranking and `PERFECT`/`CLEAR` stage-clear screens via `一覧に戻る` while staying strictly fail-closed against `再挑戦`.

**Live Stage-24 gains & fidelity:**

- **Idol Road Stage 24 cleared at `1,326,124 Pt`** (building on earlier overnight jumps from 128-rollout memory ranking and fixed-deal play, such as **葛城リーリヤ Stage 24: `147,951 → 319,639`** and **藤田ことね Stage 24: `196,938 → 219,575`**).
- Across recorded traces with card customisations, the simulator matches the real game on **91–92% of single-play scores** and **89–91% of statuses**, and replays saved battles end to end in the console's `#/replays` view.
