# Retrying the 初 LEGEND final exam

**User confirmation, 12 December 2026.** The second result replaces the first even when worse. The player cannot choose between results or keep the better score. A pass can be lost. The user's limit is **one final-exam retry per produce**, free or using a ticket. This is a ceiling, not a requirement to retry.

## What the game documents

[試験の流れ](https://stat.game-gakuen-idolmaster.jp/html/help/c6b4e29fae184f1405f50b3bf53c1b74c2dcff351fa8d56e35551e779be2dc60/index.html) describes a repeat under the same conditions. The midterm and final share **three retries per produce**. One retry per day is free across runs. After that, [each retry costs one 再挑戦チケット](https://game8.jp/gakuen-idolmaster/609810). The [LEGEND rules](https://stat.game-gakuen-idolmaster.jp/html/help/5dd00aab0d7ffed9b9cac7c8faf053ea818ceb9c9df130eaefb3f858dd4ab763/index.html) list no exception. The [scenario settings](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/ProduceSetting.yaml#L86-L95) and [daily allowance](https://github.com/vertesan/gakumasu-diff/blob/1d29cc81e23515c1c78a525de4c7b5ef0909e92a/Setting.yaml#L138-L139) agree.

Ticket acquisition is separate. [Daily exchange help](https://stat.game-gakuen-idolmaster.jp/html/help/c8963d9e3cc422e9b420544f6b65282a8531b7ab7579a041d11a3ef1b383c276/index.html) lists AP and mentions jewels for refreshing exchange limits. [A player recorded](https://note.com/gadget_hack/n/n13f9721c45bf) 10 AP or 1,000 マニー per ticket. Current exchange prices and any direct jewel fallback are unverified.

## What players recorded

- **LEGEND.** [黒咲くるみ’s January 2026 run, around 2h 48m 35s](https://www.youtube.com/watch?v=AcM0XIVLgQs&t=10115s) shows a first-place finish with 13 HP and empty drink slots. The retry starts with 12 turns, zero scores, 30 HP, three drinks, opening P-item effects and a new deal. This supports restoring exam-entry state. Exact deck order, guaranteed opening cards and every item counter were not independently checked.
- **Earlier 初.** [Ano’s February 2025 account](https://ano-manablo.hatenablog.com/entry/2025/02/19/070000) shows [second with 6,982](https://cdn-ak.f.st-hatena.com/images/fotolife/a/anogra/20250216/20250216173007.jpg), then [sixth with 1,206 and no retries left](https://cdn-ak.f.st-hatena.com/images/fotolife/a/anogra/20250216/20250216173012.jpg) and a failed ending. Draw timing changed. The same five rivals appeared with different scores. [Famitsu’s launch preview](https://app.famitsu.com/20240513_2227423/) records the reverse improvement from second to first and the same daily and run limits. No subsequent change to those rules was identified.

[Exam help](https://stat.game-gakuen-idolmaster.jp/html/help/b56b3fcbe0ed538326d734a36802ef02bf8b3f1be04d10935150d55a557ff2b0/index.html) describes random Vo/Da/Vi turns. Whether a retry rerolls their order or changes the LEGEND rival lineup remains unknown. [N.I.A auditions](https://stat.game-gakuen-idolmaster.jp/html/help/8950993e0f2566d3e973153c130b924328e964cc4f716cef106c88f27d70efed/index.html) require first place and [H.I.F finals](https://stat.game-gakuen-idolmaster.jp/html/help/3848927b5372f010a0387005b003cb271d475eacc3a4b07a1afb8d823a33411d/index.html) combine two rounds. Neither establishes 初 retry behavior.

## When to use the single retry

The user permits at most one final retry per Produce. The controller separately checks eligibility, cost and whether that opportunity is still available. A recommendation cannot authorize purchases or top-ups. The [Rust calculation](../crates/gk-produce/src/retry.rs) asks whether replacing the current result is worth the risk.

After a resumed final, the last screen can show only the turns still to come. The controller can recover the original setup from the same battle trace when each hidden turn has a recorded play with the original subject, multiplier and remaining-turn count. It verifies the exact campaign chain, idol, trained copies, Challenge effects and original full inventory. A missing or contradictory turn blocks that forecast. A recovered setup alone cannot authorize a retry.

The evaluator restores the exam-entry HP, deck, customized rules, drinks and item effects. It uses the same search as the simulator, with 128 rollouts per turn decision. For each of 24 fresh deals, it tries the supplied turn sequence and a reshuffled prefix with the last three turns held fixed. It scores each against the observed opponents and, when master ranges are available, a fresh rival field. For every simulated outcome it recomputes placement, stat bonuses and total evaluation. It counts worse scores and a possible lost pass. The hypothetical best-of-two value appears only as a comparison.

**Decision rule.** Each scenario must have a positive mean evaluation gain after subtracting 1.96 standard errors and any stated opportunity cost. This is a conservative sampling margin, not a game rule or guarantee. It prevents a small estimated edge from consuming the only retry. The margin, deal count, rollouts, fixed three-turn suffix and independent rival draws are modeling choices. The decision has no fixed score cutoff. Expiring daily free retries (`本日あと1回無料`) carry zero opportunity cost (`0.0`), while non-free single-ticket retries (`再挑戦チケット` / `あと[1-9]回`) require clearing an additional `600` evaluation-point opportunity cost (`POLICY[RETRY-01]`, Wave 78A) so scarce tickets are saved for clear rescues rather than marginal rank-cliff flips. Missing or contradictory evidence should keep the original result.

## Recorded Agitato replay

The [offline smoke test](../docs/setup.md) recovered the actual 15,893 evaluation at 175,135 in third. On the default sample, the most conservative of four scenarios estimated a 1,059-point average gain and a 417-point lower margin, recommending a retry. A clipped fourth-place failure with the score bounded by third place also qualified. A synthetic first place at 526,936 did not. Each calculation took about nine seconds with four workers on the test host.

An independent 96-deal replay estimated 17,224 in the limiting scenario (original turn order, fresh opponents), an average gain of 1,331 and lower margin of 923. **73 improved, 23 worsened, and 16 of the 96 lost the pass.** Of the 96, 34 reached SS+ and 11 reached SSS. Keeping the better result would inflate the estimate to 17,506. This is a conditional final comparison on the 25 known cards and restored resources, without unverified support upgrades. It gives no full-run retry rate.

## One retry across matched Produce starts

**SS+ stayed at 3 of 24 starts (12.5%) in the primary comparison.** The controller spent the single opportunity in eight starts, all after failed finals. It rescued three passes. Five replacements improved evaluation and three made it worse, with a maximum loss of 652 points. Because it left every passing result alone, this sample cannot measure the risk of losing an existing pass.

| Scenario | SS+ | Passed | Mean evaluation | Paired change (95% interval) |
|---|---:|---:|---:|---:|
| Keep the first result | 3/24 | 15/24 | 15,462 | — |
| Retry if recommended, same turn order | 3/24 | 18/24 | 15,803 | +341 (+23 to +762) |
| Same decisions, reshuffled prefix | 4/24 | 22/24 | 16,169 | +707 (+268 to +1,195) |

The Wilson interval for 3/24 is 4.3% to 31.0%. Neither replacement scenario reached SSS. The second order was a sensitivity check. We could not choose between outcomes. The controller selected weak first attempts, so the average gain per retry cannot be applied to already good scores.

**Method.** Take the first 24 seeds in SHA-256 order of `one-retry-v1:<seed>` from the [96-run redraw arm](agitato-rerolls.md), with 128 rollouts per final decision. The [replay](../docs/setup.md) reproduced every first-attempt control and saved its entry state and visible score, rank and rivals separately before evaluation. The quote function had no access to replacement outcomes. It used 24 paired forecast deals from its own stream, including the same controller's unsupported-drink and SS+ protection checks. The simulation assumed a complete scan, an available ticket if needed and no timeouts. It did not check a real balance or issue a game input.

Replacement deals and opponent draws use independent seed domains. The primary replay keeps turn order. The sensitivity uses the same new deal and rivals while shuffling the prefix. Both keep the last three turns and restore the same deck, customized cards, entry HP and drinks. The forecast receives the same fields as the controller, including midterm evidence but no unverified post-exam bonus. The actual regrade retains the simulated support trigger. Forecasts took 156 seconds combined, averaging 6.5 seconds each. The paired bootstrap covers only this small sample and the simulated campaign conditions. This study does not estimate combined outcomes at a 512-rollout final budget.

## Desktop safeguards

The controller checks the actual final ranking twice and shows the estimated chance of reaching **SS+ (18,000)**, **SSS (20,000)**, and doing worse across the modeled scenarios. When the midterm score is missing, the SS+ and SSS probabilities are unavailable. Per the user's explicit policy (`POLICY[RETRY-03]`), there is no `SS+` or `SSS` retention floor veto: any verified non-jewel retry (free daily or one existing `再挑戦チケット`, up to one retry per produce) is approved whenever `lower_gain > 0`. Samples do not guarantee the outcome, so a replacement can still score lower.

A qualifying retry can use the daily free opportunity or one existing 再挑戦チケット. The account cannot be topped up by this action. The failed-exit warning and the ticket confirmation are distinct. The controller reserves the single attempt before input and never repeats an uncertain request after a crash. It checks the opening HP and drinks again when resuming the battle. Unknown drink choices, including unsupported pile selectors, block the attempt. The guarded workflow has been tested with simulated screens only. Paid confirmation wording remains unverified on this account.

### When the result screen cuts off the player's score

The player can appear sixth with the exact score hidden. If all five ordered opponent rows and the player's row are clear, the fifth score bounds the first attempt. On the second Agitato campaign, fifth had 119,360 and third had 136,457. That difference lowered the maximum possible evaluation for the failed attempt from 14,525 to 14,269. The same simulated replacements then cleared the decision's uncertainty margin by 219 evaluation points. The first, interrupted review issued no input.
