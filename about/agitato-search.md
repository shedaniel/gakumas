# How much did turn decisions matter?

[December run](produce-retrospective.md) · [Deck reconstruction](produce-deck-review.md) · [Reproduction](../docs/setup.md#compare-final-search-policies)

**The fast policy understated the potential of the reconstructed final.** Over 96 paired openings, the production search with 128 rollouts per decision averaged **249,416** final points and beat the fast policy on 88 deals. The paired improvement was 125,492 points (approximate 95% interval +106,101 to +144,883). Even the best of those 96 scores, 591,246, fell short of the 1,078,000 required for SSS+ at this stat line.

## One final, different turn decisions

All counts are out of 96. Each grade column includes higher grades, holding opponents, pre-final stats, exam-end support bonus and midterm result fixed. The thresholds were 182,267 for SS, 272,134 for SS+, 387,597 for SSS and 1,078,000 for SSS+.

| Policy | Mean final | SS | SS+ | SSS | SSS+ |
|---|---:|---:|---:|---:|---:|
| Fast q_v2 playout | 123,924 | 14 | 1 | 0 | 0 |
| Search, 128 rollouts, Legend score curve | 249,416 | 74 | 32 | 6 | 0 |
| Search, 128 rollouts, raw points | 252,672 | 72 | 33 | 6 | 0 |
| Search, 512 rollouts, Legend score curve | 273,730 | 81 | 42 | 12 | 0 |

The estimated SS+ rates were 1.0% for the fast policy (95% Wilson interval 0.2–5.7%) and 33.3% for 128-rollout search (24.7–43.2%). The paired score correlation was only 0.29. Use the fast estimate to screen ideas, and compare the finalists with search on fresh matched deals. This check used one deck. It cannot establish whether the fast policy ranks two different decks correctly.

Changing the 128-rollout search to maximize raw points raised the mean by 3,256, with a paired interval of −3,070 to +9,582. It produced one more SS+ result and the same SSS count. These results do not justify changing the objective.

## How much is extra search worth?

With 512 rollouts on the **same 96** openings, mean final score increased 24,314 over 128 rollouts (paired 95% interval +2,491 to +46,136). SS+ was reached 17 additional times and lost on seven previously successful deals. SSS gained 11 and lost five. The strongest 512-rollout score was 586,339. The gain is in the mean. No policy demonstrated a viable SSS+ rate here.

On a separate timing repeat of the first eight openings, 128 rollouts took 1.016 seconds per entire final or 30.8 ms per action. With 512 the figures were 3.314 seconds and 92.7 ms. Search time alone at the 95th percentile was 76 and 278 ms, respectively. These are one-worker offline timings. The live controller shared a busy host with screen recognition. Of 29 observed searches, 11 used fewer than 128 rollouts and 18 fewer than 512. The candidates at a given state come from the same legal-action and choice rules. Different decisions lead to different later hands.

Test extra computation only within spare final-exam time while an input is already settling. Keep the foreground deadline, give priority to screen reads and reuse a prediction only if the fresh state agrees. A fixed minimum of 512 could slow heavily loaded turns. No budget was changed.

## Was the finisher spent too early?

The [engine discards unplayed cards](../crates/gk-exam/src/engine.rs) at turn end unless another effect changes where they go. Simply declining a strong card usually sends it to the discard pile. Future scoring also depends on draw effects, extra plays, costs and buffs.

The 128-rollout search already led by the end of turn 9 (91,150 versus 51,618) and turn 11 (162,357 versus 85,370). On the last Visual turn it gained 87,059 on average versus 38,554 for the fast policy. Only five of the search deals gained at most the recorded final turn's 16,297 points.

On the action that ended a turn, the search passed up a card with more immediate points in 25 of 90 eligible turn-10 cases, 16 of 94 on turn 11, and zero of 95 on turn 12. Eligibility required at least one playable card that immediately gained points, including any item triggers. On turn 12, no alternative single card that ended the battle beat the actual continuation when tested from the same reached states. These checks do not establish perfect play. They leave earlier draw management, alternative multi-card sequences and the effect of missing cards unresolved.

## Scope

The [pilot](../tools/exam/agitato_search.py) used the 25 known cards, omitting the unresolved slot, the three recorded drinks, 45 HP, the corrected December 12 schedule, 13 initial Focus and 15% boost. It did not simulate extra temporary support upgrades. It drew new hands and cloned each opening for all policies. Branches started with matching game RNG. Different actions can consume randomness differently. Search used an independent stream for each hidden-pile shuffle and decision. The fast arm used the Rust distilled playout directly. Search used that same q_v2 model inside the production race algorithm with the mean objective and no known future deal.

The live controller had a time budget, imperfect screen reads, and only 17 names in its archived initial scan. The December journal logged 48–5,812 rollouts, median 256 over 29 actions. Frequency estimates here are conditional on the reconstructed final and the specified search budget. They exclude reaching that deck, stats, opponent set, or result through the full 18-week route.

Both midterm and final in [the full simulator](../crates/gk-produce/src/sim.rs) already search each non-forced action, using 128 rollouts by default, separate game and search randomness, and exam-specific utility. The [fast loadout screen](../crates/gk-produce/src/loadout_search.rs) can use fewer rollouts while eliminating candidates. A standalone [deck evaluation](../crates/gk-produce/src/pick.rs) can use a single fast playout per deal. Treating those different methods as interchangeable creates a misleading gap. Live versus full-route differences also involve card availability, development, support upgrades, draw order and reading errors.

## Does optimizing for SS+ at every move help?

**Reject the direct threshold-first rule.** It delivered fewer SS+ results on both decks in a separate, held-out comparison. On the alternate deck, it also quadrupled the failure rate. The production policy remains unchanged.

The [offline experiment](../tools/exam/agitato_placement.py) compared 40 new matched openings per deck. Each decision used the same 128-rollout search. The alternatives reranked its legal actions and forced choices using expected evaluation (including placement and stat rewards), or probability of at least 18,000 with expected evaluation as a tiebreaker. The rival forecast used the five master ranges and assumed all Challenge triggers had fired (×2.25). The recorded opponents entered the analysis only after the decisions. Score and stat inputs match the earlier trial. The alternative replaces バズワード with the offered 静かな意志.

| Deck and policy | SS+ or higher | Mean evaluation | Lower tenth | Failed | SSS or higher |
|---|---:|---:|---:|---:|---:|
| Recorded, current | 15/40 | 16,941 | 14,274 | 7/40 | 1/40 |
| Recorded, expected evaluation | 13/40 | 16,859 | 14,462 | 6/40 | 2/40 |
| Recorded, SS+ first | 11/40 | 16,572 | 14,480 | 6/40 | 0/40 |
| Alternate, current | 17/40 | 17,431 | 15,536 | 3/40 | 4/40 |
| Alternate, expected evaluation | 14/40 | 17,068 | 14,484 | 5/40 | 3/40 |
| Alternate, SS+ first | 7/40 | 16,139 | 14,272 | 13/40 | 2/40 |

The SS+ change from threshold-first was −10 percentage points on the recorded deck (approximate paired 95% interval −30.8 to +10.8) and −25 points on the alternate (−41.8 to −8.2). Regrading against the distribution of possible rivals yielded nearly the same SS+ estimates, within 0.2 percentage points. Under that distribution, alternate-deck failure risk was 12.9% for current and 37.5% for threshold-first.

The search allocates samples by mean score-curve value. Reranking afterward can favour a candidate with a lucky hit among just a few draws. That is a plausible explanation, not a demonstrated cause. A future threshold-aware race should compare alternatives on shared draws before eliminating any and then validate on fresh deals. These results do not test all ways of pursuing SS+.
