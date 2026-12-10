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

- **Architecture:** A compact 319 KB MLP (`82` dense state features + 3-zone pre-projected 32-dim card embeddings across a 1,049-card master vocabulary, hidden layers `128 → 64`), running natively inside the Rust rollout loop with zero Python/NumPy overhead.
- **Expert iteration:** Two pooled rounds of Rust self-play across all 6 sub-plans (`38,387` decisions / `156,722` actions, strictly excluding evaluation slot 0 and held-out Stage-24 decks), trained with gap-weighted ListNet KL + group-centered advantage MSE on CRN-adjusted Q-values.
- **Zero-second strength:** Pure greedy play on `q_v2` scores **2.38×** higher than tuned heuristic greedy (`0.4185` vs `0.1760` on `idolroad`), and generalizes +88% on 100% unseen `nia` problems.

## `gakumas-bench` results vs `hiro-gakumas-hero`

Evaluated on [`gakumas-bench`](https://github.com/matto49/gakumas-bench) `idolroad` (slot 0, geometric mean of `score / best-known`, single worker):

| Solver | Budget | Overall vs oracle | Shared vs `hiro` | アノマリー | センス | ロジック |
|---|---|---|---|---|---|---|
| `hiro-gakumas-hero` (`baseline-livechain-b1`) | 1.00 s | — | 0.5664 | 0.6036 | 0.4966 | 0.5974 |
| `rust-greedy` (tuned heuristic) | 0.00 s | 0.1760 | 0.1721 | 0.0770 | 0.2444 | 0.3108 |
| `rust-distill-greedy` (`q_v2`) | 0.00 s | **0.4185** | **0.4161** | **0.4559** | **0.3618** | **0.4374** |
| `rust-race` (heuristic) | 0.25 s | 0.6152 | 0.6077 | 0.7651 | 0.5106 | 0.5807 |
| `rust-distill` (`q_v2`) | 0.25 s | **0.6490** | **0.6425** | **0.9061** | **0.5496** | 0.5321 |
| `rust-hybrid` (`q_v2` アノマリー/センス + heur ロジック) | 0.25 s | **0.6810** | **0.6729** | **0.9561** | **0.5731** | 0.5584 |
| `rust-distill` (`q_v2`, fixed 256 rollouts) | ~0.23 s | **0.7058** | **0.6969** | **0.9899** | **0.5894** | **0.5835** |

At **0.25 s per decision**—a quarter of `hiro-gakumas-hero`'s 1 s budget—both `rust-race` (`0.6077`) and `rust-distill` (`0.6425` pure / `0.6729` hybrid) comfortably outperform `hiro` (`0.5664`), and at equal 256 rollouts `q_v2` reaches **0.7058** overall while winning all three plans.
