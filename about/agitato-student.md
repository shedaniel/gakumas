# A fast student for Agitato finals

**The student scored 234,693 on 256 fresh simulated finals.** The existing fast q_v2 playout averaged 130,202 on the same deals. The paired gain was 104,492 points (approximate 95% interval +92,116 to +116,868). Both test decks improved. This is evidence for a cheap way to play these particular finals. The [second-final test](#does-the-gain-transfer-to-the-second-final) found no reliable advantage on a different deck or evidence to justify using the student for offers. Production still uses its existing policies.

[Reproduce the pilot](../docs/setup.md#distill-the-agitato-final-search) · [Saved weights](../tools/exam/archive/agitato/agitato_student_model.json) · [Turn search](agitato-search.md) · [Deck assumptions](agitato-offer-check.md)

## What it learned

At each non-forced move the student scores legal cards, drinks and rest. It combines q_v2 with immediate effects, action names and current conditions such as stamina and turns remaining. Training used 6,170 decisions from 192 finals played by search with 128 rollouts per decision. The target was the chosen action. Only search controlled follow-up targets. The student uses the simulator’s ordinary handling for those choices.

The three training decks were the recorded 25 cards, the W15 天真爛漫 swap and the W16 大声援 swap. We reserved the W15 飛躍+ and W16 静かな意志 swaps and fresh deals for testing. Each swap changes just one slot. All decks share the December 12 stage, drinks and corrected turn order, omit the unresolved 26th card and exclude temporary support upgrades. The results do not cover different idols, lessons, midterms or unknown final schedules.

## Can it predict the searched move?

On 2,117 decisions from 64 held-out searched finals, the student put the searched action first more often. Giving every final equal weight, the gain was 10.54 percentage points (paired 95% interval +8.37 to +12.70). The table weights decisions equally.

| Ranking on search states | First choice matched | Mean reciprocal rank | Mean confidence | Log loss | Brier score |
|---|---:|---:|---:|---:|---:|
| q_v2 | 49.32% | 0.686 | 47.62% | 1.190 | 0.612 |
| Student | 59.90% | 0.764 | 60.05% | 0.920 | 0.494 |

Confidence estimates the chance that search chooses the same move. It says nothing about grade odds. A training-only temperature converts q_v2 scores to probabilities without changing their order. Lower loss and Brier scores are better. On the 530 decisions with at least 80% student confidence, predicted agreement was 92.3% and observed agreement was 91.9%. Search itself can miss good moves.

## Does it score when it plays independently?

Each policy starts from the same keyed deal and plays through its own decisions. For the controlled comparison, both cheap policies see a separately shuffled hypothetical pile when scoring moves. The actual game draw is reserved for executing the chosen move. The original playout column measures the engine’s existing q_v2 simulation directly. Neither its scores nor any teacher outcome enter the features.

| Sample | Finals | Original playout | q_v2 with hidden pile | Student | Search |
|---|---:|---:|---:|---:|---:|
| Initial holdout | 64 | 117,573 | 124,567 | 237,591 | 249,609 |
| Fresh W15 飛躍+ | 128 | 119,328 | 120,909 | 228,740 | — |
| Fresh W16 静かな意志 | 128 | 141,076 | 138,844 | 240,647 | — |
| Fresh combined | 256 | 130,202 | 129,876 | 234,693 | — |

On the initial holdout the student averaged 12,018 fewer points than search (paired interval −32,066 to +8,030). Equivalence is unproven. With weights frozen, the fresh sample gained 104,817 points over q_v2 under the same hidden-pile rules (+92,947 to +116,687). The two decks used different deals, so the rows cannot establish which offer is better. Intervals use the mean paired difference ±1.96 standard errors across finals and exclude simulator uncertainty.

On the fresh sample, Rust student decisions took 23.5 µs median and 40.7 µs at the 95th percentile, versus 21.0 and 39.3 µs for q_v2 in the same harness. Mean times were 42.8 and 43.6 µs on a shared host. These include private shuffling, candidate simulation and ranking, excluding state setup, legal enumeration and actual execution. Search averaged 53.1 ms per non-forced decision in the initial holdout. The policies reach different hands and host load varies.

The seeds start at 56,100,000 for training, 56,200,000 for the first holdout and 56,400,000 for confirmation. All held-out Rust predictions matched the Python calculation within tolerance. Before use in offer screening, check rankings on fresh independent menus against matched search, including decks farther from this reconstruction.


## Does the gain transfer to the second final?

**Keep the student offline.** On the second recorded Agitato final and six alternative decks, it averaged 120,907 exam points, compared with 135,779 for q_v2 and 192,342 for search. The student fell behind search on all eight shared draws after averaging the seven decks per draw. Its paired deficit was 71,435 points (approximate 95% interval 51,330 to 91,541). Its difference against q_v2 was −14,872 (−38,887 to +9,144). That interval still allows either cheap policy to win. Both cheap policies used the same hidden-pile rules.

The student matched search on 66.23% of 1,380 non-forced decisions versus 65.14% for q_v2. Giving each final equal weight and then grouping by draw, the change was +1.16 percentage points (−2.04 to +4.35). Similar agreement can coexist with very different scores when the policies make different mistakes or reach different hands.

| Archived offer | Student's highest mean | q_v2's highest mean | Search's highest mean | Search lead over runner-up, exam points |
|---|---|---|---|---:|
| W14 | 覚醒 | 天真爛漫 | 天真爛漫 | 2,262 (−38,160 to +42,685) |
| W15 | エキサイト | パンプアップ | エキサイト | 17 (−38,647 to +38,680) |
| W16 | 仕切り直し | トークタイム | トークタイム | 9,737 (−26,288 to +45,762) |

All three search leads include zero. Counting one matching winner for the student and two for q_v2 cannot establish a better offer picker. These are descriptive, paired t intervals across eight draws, without correction for picking the highest sample means or testing multiple contrasts. All pages share the same reference deck.

The [transfer check](../docs/setup.md#check-frozen-student-transfer) used eight fresh keys, 56 searched finals and 128 rollouts per search decision. Relative to the five prior decks, only 9–11 exact card copies overlap, counting repeated titles by name and upgrade. The second final starts at 36 HP with 8 Focus, two drinks and individual edits to 存在感+ and one 楽観的+. Twelve of its 26 cards have names absent from the learned vocabulary. Those actions use generic features. The stage and inventory changed together, so the test cannot attribute the drop to one factor.

Each alternative replaces one final card with the corresponding archived offer. For W15 the real class receipt was 始まりの合図+ and the other two cards retain their displayed versions. This measures a final-deck substitution. It leaves earlier rewards and upgrades fixed and does not estimate the value at the original decision week. Points are simulated exam scores, separate from Produce evaluation and SS+ probability.
