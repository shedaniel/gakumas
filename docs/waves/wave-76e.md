# Wave 76E — Joint 好印象 battle weights

**REJECTED** — The combined gain missed the promotion threshold and 世界一可愛い私 regressed. No weights or saved loadouts changed.

## Goal and commit

Test a single 好印象 preset for 葛城リーリヤ【白線】 and 藤田ことね【世界一可愛い私】 while preserving 藤田ことね【ガラクタロード】 on its Wave 76A setup.
The simulator and rules came from `c727d66ffbc4`. Find the report commit with
`git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76e.md`.

## Inputs and method

[PlanWeights::for_plan](../../crates/gk-exam/src/search.rs) selects separate
Sense and Logic presets. Both Logic specialties use the Wave 57A base.
`weights_for_with_base` then scales resource prices using the deck and stage.
[produce_sim](../../crates/gk-produce/src/bin/produce_sim.rs) passes a saved
`plan_weights` object through to the simulation, including picks and battles.
A partial object defaults missing fields to the generic preset, so every
override started from the **complete** `PlanWeights::logic()` object.

| Loadout under `$GK_DATA/produce` | SHA-256 prefix | Rental | Memory rows |
|---|---|---|---|
| `loadout_hakusen.json` | `289478d9067fdb46` | 0100 | 61, 64, 139, 147 |
| `loadout_kotone_sekaiichi.json` | `441f918649c850a9` | 0079 | 61, 64, 139, 147 |
| `loadout_kotone_garakuta.json` | `138e08095c8c7f94` | 0079 | 64, 94, 132, 147 |

Rentals use prefix `s_card-3-`, level 60, limit break 4. The Legend extract
`produce_hajime_legend.json` had SHA-256 prefix `d04216b53e5758e7`.
Baseline used the saved inputs without overrides. Candidate copies added
`plan_weights` only for idols with master family `review`. ガラクタロード
(`card_play_aggressive`) ran twice without an override. This tests isolation
by known idol specialty, without reclassifying decks as they evolve.

## Joint training

The search covered all seven nonempty combinations of three groups.
Multiply each listed field by the given factor and round to six decimals.
All other fields retain their Logic values.

- **I** raises the value of current and projected 好印象. Multiply `imp` by 1.35 and `imp_rate` by 1.2.
- **M** discounts competing やる気 and 元気 payoffs. Multiply `motivation` by 0.5, `mot_genki` by 0.65, `finisher` by 0.6 and `genki` by 0.75.
- **T** favors extra turns and recurring effects. Multiply `turn_val` and `play` by 1.5 and `trig` by 1.3.
- **B** independently tests all 16 published [Wave 57A Stage B](wave-57a.md) values at α = 1.00, before shrinkage.

Each round ranked candidates by the equal-weight mean of the two idols'
paired evaluation changes. Screen all eight on seeds 76,070,000–76,070,015
with 2 deals per pick, 24 exam rollouts and 8 lesson rollouts. Rerank the
best three on 76,071,000–76,071,031 using 4 deals and 64/16 rollouts.
Only this second round selects the candidate for validation.

| Arm | Screen Δ 白線 | Screen Δ 世界一可愛い私 | Screen joint Δ ± SE | Rerank Δ 白線 | Rerank Δ 世界一可愛い私 | Rerank joint Δ ± SE |
|---|---:|---:|---:|---:|---:|---:|
| I | +350.75 | +338.88 | +344.81 ± 245.66 | +837.59 | −429.53 | +204.03 ± 204.01 |
| IT | −79.44 | +439.31 | +179.94 ± 391.50 | +464.44 | −473.03 | −4.30 ± 199.46 |
| IM | −57.06 | +148.56 | +45.75 ± 228.89 | +176.00 | −702.72 | −263.36 ± 144.98 |
| MT | −797.75 | +757.00 | −20.38 ± 280.67 | — | — | — |
| T | −495.19 | +343.56 | −75.81 ± 278.20 | — | — | — |
| M | −433.88 | +200.75 | −116.56 ± 303.83 | — | — | — |
| B | −614.69 | +248.31 | −183.19 ± 252.82 | — | — | — |
| IMT | −841.12 | +12.62 | −414.25 ± 335.34 | — | — | — |

**I** won both rounds. The locked candidate used `imp` at **2.156355** (from 1.5973) and
`imp_rate` at **0.54168** (from 0.4514). All three finalists lost points
on 世界一可愛い私 in the second round.

## Held-out comparison

Validation used seeds **76,072,000–76,072,063** once for the locked candidate and baseline
on all three idols at the same 4/64/16 budget. Final requires no failed week
and rank 1–3. Wins count strictly higher evaluation. Each held-out SE is the sample
standard deviation divided by eight, using per-seed differences for the paired
columns. For the joint test, average the two 好印象 differences **within each
seed** first to preserve covariance. The gate requires a joint gain above
1.645 times its SE, no individual 好印象 regression and unchanged やる気 results.

| Idol | Baseline mean ± SE | Candidate I mean ± SE | Paired Δ ± SE | Wins / 64 | Final baseline | Final candidate |
|---|---:|---:|---:|---:|---:|---:|
| 白線 | 17,432.484375 ± 245.656587 | 17,679.453125 ± 197.175482 | +246.968750 ± 247.379569 | 37/64 | 56/64 (87.5%) | 60/64 (93.75%) |
| 世界一可愛い私 | 16,989.906250 ± 222.081608 | 16,804.562500 ± 206.809185 | −185.343750 ± 201.671810 | 28/64 | 60/64 (93.75%) | 59/64 (92.1875%) |
| ガラクタロード | 14,789.343750 ± 331.235413 | 14,789.343750 ± 331.235413 | 0.000000 ± 0.000000 | 0/64 (64 ties) | 39/64 (60.9375%) | 39/64 (60.9375%) |

**Rejected.** The joint gain was **+30.812500 ± 155.949519**, with 36/64
seed averages improving. It fell below the **256.536959** threshold.
世界一可愛い私 also lost 185.343750 points on average and passed one fewer
Final. The lower observed mean fails the individual safeguard even though
the data do not establish a statistically significant loss. Both complete
ガラクタロード trace files matched byte for byte (SHA-256 prefix
`8b3075e0b58e7365`). This confirms the unchanged arm replayed deterministically.

## Replay and checks

Use the [offline simulator setup](../setup.md#optional-memory-targets-and-kotone-replay)
at the base revision with the matching input hashes above. Build
`cargo build --release -p gk-produce --bin produce_sim`. For each arm set
`loadout` to a local copy prepared as above, `idol` to its `idol_id` and
`dump` to a unique output path. Leave account bonuses, recommended Challenge
items and heuristic battles at their defaults. For validation run

```sh
target/release/produce_sim --data-dir "$GK_DATA/master" --rules-dir server/gk/exam/rules \
  --idol "$idol" --loadout "$loadout" --workers 8 --seed 76072000 --runs 64 \
  --deals 4 --exam-rollouts 64 --lesson-rollouts 16 --dump "$dump"
```

For training substitute the start seed, count and budget for each round.
Match JSON lines by `seed` and subtract baseline `eval_score` from candidate.

Use this complete `plan_weights` value for the two 好印象 candidate copies.

```json
{
  "imp": 2.156355, "focus": 1.0, "focus_h": 6, "good": 4.0, "perfect": 3.0,
  "motivation": 9.2626, "mot_h": 18, "genki": 0.7082, "stamina": 1.3942,
  "fullpower": 1.0, "good_focus": 0.0, "boost": 0.0, "low": 0.0, "perfect_good": 0.0,
  "timed": true, "good_excess": 0.0, "finisher": 0.6728, "imp_finisher": 0.8448,
  "mot_genki": 0.9937, "play": 0.7961, "turn_val": 50.778, "buff": 0.8269,
  "debuff": 19.4759, "trig": 0.7921, "delayed": 0.7538, "trouble": 11.6384,
  "no_genki": 1.252, "imp_rate": 0.54168, "trig_extra_play": 0.0, "trig_draw": 0.0,
  "delayed_extra_play": 0.0, "delayed_gain_good": 0.0, "pct_add_good": 0.0,
  "pct_gain_good": 0.0, "pct_boost_sense": 0.0
}
```

The release build succeeded. Nine focused Rust tests passed with
`GK_DATA=/media/gakumas/data cargo test -p gk-exam -p gk-produce --lib -- weights_for_with_base plan_weights weight_tune logic_specialty`.
A second calculation checked the training rankings and held-out statistics
from the seed-indexed traces. The policy tag and whitespace checks passed.

## Next steps

Keep the current Logic preset. To investigate the split, compare matched
early and late exam decisions on training seeds for both 好印象 idols before
trying another shared override. Reserve new seeds for any future decision.
