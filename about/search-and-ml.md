# Search & ML

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Search](../docs/architecture.md#search), [§ gakumas-bench](../docs/architecture.md#gakumas-bench).*

Playing a *Gakuen Idolmaster* battle well means balancing immediate score against compounding engine pieces (集中, 好調, 好印象, やる気, 全力), upcoming turn-type multipliers (Vo/Da/Vi), stamina limits, and hidden future draws—all within a fraction of a second per decision.

## CRN racing search (`race`)

The default battle solver is **Common-Random-Numbers (CRN) racing** (`crates/gk-exam/src/search.rs`):

1. **Expand root candidates:** Every playable card (expanded across its choice-point answers, such as copy targets), every unconsumed P drink, and `REST` (`SKIP`) forms a candidate action.
2. **Pair on identical worlds:** In each round, every surviving candidate is simulated to the end of the battle on the **exact same sampled draw-pile order and turn schedule** using a fast rollout policy. Pairing eliminates draw-luck variance between moves.
3. **Eliminate statistically dominated plays:** Once enough rounds have run, any candidate whose paired mean trails the leader by more than `z` standard errors is dropped. When only one candidate remains, the search stops early—typically using about half its time budget.
4. **Objective-aware scoring:** Supports maximizing expected score (`mean`), probability of beating a rival's target (`target`), or Produce lesson goals (`lesson`: perfect clear > clear > raw score, rewarding leftover stamina and unused drinks).

Why `race` over MCTS or GNRPA? Benchmarks showed that at low-to-medium rollout counts, open-loop MCTS and GNRPA lose the variance reduction of common random numbers across root actions, while `race`'s early stopping focuses budget where decisions are actually close.

## Known-deal multi-turn beam search (`beam`)

When the upcoming draw order is known (such as retrying a fixed-deal アイドルへの道 stage with `s.known` and inferred `reshuffle_u` intervals), the engine also provides a **ply-by-ply multi-turn beam search** (`solver="beam"`):

- **Latin Hypercube world coupling:** Samples `W` coupled realizations over `reshuffle_u` intervals, collapsing automatically to a single deterministic world (`W = 1`) when the remaining draws are fully pinned.
- **Discard-order aware transpositions:** Deduplicates states with a 128-bit key that preserves exact discard and hand order whenever `reshuffle_u` is active, letting the search deliberately manipulate play order and `once` removals to shape post-reshuffle hands.
- **Two-phase `shared` mode:** Expands a deterministic prefix tree up to the first uncertain draw, then evaluates the top frontier trajectories across CRN worlds—avoiding PIMC clairvoyance bias.

On 30 fixed-seed known-opening `idolroad` problems, `rust-beam:mode=shared` improves over `rust-race` by **+3.3% at 0.5 s** (`0.8052` vs `0.7798`) and **+6.1% at 2.0 s** (`0.8524` vs `0.8036`), winning all three plans. On live road runs it is currently opt-in via `GK_KNOWN_SOLVER=beam` while `race` remains the faster default.

## Distilled rollout policy (`q_v2`)

A search is only as strong as the rollout policy that finishes each simulated game. Early experiments ruled out regressing raw state value (`learn_value.py`): Monte-Carlo return regression suffers from large per-stage bias and plays worse than tuned heuristics when used as a move picker or search leaf.

What **did** work is **distilling paired search advantages** (`tools/exam/train_distill.py` → `crates/gk-exam/src/distill.rs`):

- **Architecture:** A compact 319 KB MLP (`82` dense state features + 3-zone pre-projected 32-dim card embeddings across a 1,049-card master vocabulary, hidden layers `128 → 64`), running natively inside the Rust rollout loop with zero Python/NumPy overhead. Runtime-dispatched AVX2+FMA kernels, interleaved per-card zone tables, fused register-resident Layer-2/Layer-3 (skipping ~65% zeroed ReLU1 units), parent-sibling incremental Layer-1 updates with a 2-slot `turn_over` cache, and zero-allocation `State` reuse push `q_v2` rollout throughput to **1,573–1,827 rollouts/s/thread** under multi-game load (`+48–71%` over the scalar baseline, `2,437–3,672` rollouts/s on a single core — approaching/matching heuristic speed).
- **Expert iteration:** Two pooled rounds of Rust self-play across all 6 sub-plans (`38,387` decisions / `156,722` actions, strictly excluding evaluation slot 0 and held-out Stage-24 decks), trained with gap-weighted ListNet KL + group-centered advantage MSE on CRN-adjusted Q-values.
- **Zero-second strength:** Pure greedy play on `q_v2` scores **2.38×** higher than tuned heuristic greedy (`0.4185` vs `0.1760` on `idolroad`), and generalizes +88% on 100% unseen `nia` problems.

## `gakumas-bench` results vs `hiro-gakumas-hero`

Evaluated on [`gakumas-bench`](https://github.com/matto49/gakumas-bench) `idolroad` (slot 0, geometric mean of `score / best-known`, single worker; 163 `ok` problems for the AVX2-optimized `0.25s` runs):

| Solver | Budget | Overall vs oracle | Shared vs `hiro` | アノマリー | センス | ロジック |
|---|---|---|---|---|---|---|
| `hiro-gakumas-hero` (`baseline-livechain-b1`) | 1.00 s | — | 0.5686 | 0.6036 | 0.4966 | 0.6029 |
| `rust-greedy` (tuned heuristic) | 0.00 s | 0.1760 | 0.1721 | 0.0770 | 0.2444 | 0.3108 |
| `rust-distill-greedy` (`q_v2`) | 0.00 s | **0.4185** | **0.4161** | **0.4559** | **0.3618** | **0.4374** |
| `rust-race` (heuristic) | 0.25 s | 0.6152 | 0.6076 | 0.7590 | 0.5081 | 0.5893 |
| `rust-distill` (`q_v2`, AVX2 + inc L1) | 0.25 s | **0.6833** | **0.6761** | **0.9775** | **0.5544** | 0.5720 |
| `rust-hybrid` (`q_v2` アノマリー/センス + heur ロジック) | 0.25 s | **0.6979** | **0.6900** | **0.9974** | **0.5645** | **0.5865** |
| `rust-distill` (`q_v2`, fixed 256 rollouts) | ~0.23 s | **0.7058** | **0.6969** | **0.9899** | **0.5894** | **0.5835** |

At **0.25 s per decision**—a quarter of `hiro-gakumas-hero`'s 1 s budget—`rust-distill` reaches **0.6833** overall (`0.6761` on hiro's 161 shared games vs `0.5686`) and `rust-hybrid` reaches **0.6979** (`0.9974` on アノマリー, `0.6900` shared vs hiro), while at equal 256 rollouts `q_v2` reaches **0.7058** overall and wins all three plans.

In live automation (Wave 37A + Wave 42A + Wave 54A + Wave 72A), legacy `q_v2.npz` has been completely retired and removed from default discovery and bundling. **All three plans (Logic `ロジック`, Sense `センス`, and Anomaly `アノマリー`)** run pure Rust heuristic rollouts (`weights_for`) by default across both produce rollouts (`should_use_heuristic_for_deck`) and live battle search (`gk_exam::should_use_heuristic_for_state` / `PyExam.should_use_heuristic()`), while `distill.rs` remains available strictly as an opt-in interface (`GK_DISTILL_POLICY`, `--model`, `battle_policy=distilled`) for future retrained `q_v3` models. Wave 41A's 50-run CRN benchmark on Logic `やる気` (`花海佑芽【The Rolling Riceball】`) lifted Eval by **`+851.8 ± 451.2`** (`t=+1.89`, Final Pt `+48,943`, Final #1 `6% -> 28%`, `>=SSS 6% -> 26%`, **`14%` faster**), and Wave 51B's SPSA-tuned `PlanWeights::sense()` surpassed `q_v2.npz` on every primary metric in 50-run matched CRN (`19,888.1` vs `19,827.1` Mean Eval, `20,698` vs `19,830` p50, `412,536` vs `403,091` Final Pt, `100%` vs `96%` Final pass, `52%` vs `50%` `>=SSS`, `50/50` vs `48/50` Mid #1). In Wave 44B, live produce exam search under `balanced`/`semifast` was bumped to **`256` rollouts** (`EXAM_ROLLOUTS`) for both Midterm and Final Exams (keeping lessons at `r=16` and offline `produce_sim` unchanged), backed by matched 16-deal Final Exam CRN gains across all three styles (`+58,102 Pt` `12W–4L` Sense, `+18,746 Pt` `t=+2.42` `13W–3L` Logic `やる気`, `+4,739 Pt` Logic `好印象`) at `~0.8–1.2 s` total per 12-turn exam. In Wave 45B, live **Logic (`ロジック`)** Midterm & Final Exams under `balanced`/`semifast` upgraded further to **true non-clairvoyant nested root 2-ply expectimax** (`gk_exam::nested2_evaluate`), and in Wave 48B live exams promoted two passed CRN upgrades: Logic Midterm & Final Exams upgraded to Wave 47B's **2-stage `nested2`** (`solver="nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2"`, beating Wave 45B on both Logic decks — `白線 +2,344 Pt` & `25.5%` faster, `Ume +15,502 Pt` `11W–5L`), and **all plans** (Sense, Logic, Anomaly) enabled Wave 47D's **exact / near-exact expectimax endgame solver** (`PyExam.endgame_evaluate`, `rem_turns <= 2`, `worlds_t2 = 32`, `7W–2L–141T` pooled over live baselines at `+27–300 ms`/exam) on the final 2 turns of Midterm & Final Exams (`race:endgame=2` with `r=256` on turns `>2` for Sense/Anomaly), while lessons stay on `r=16` and offline `produce_sim` stays unchanged.
