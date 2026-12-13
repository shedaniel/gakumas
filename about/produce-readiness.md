# Can the next Legend run finish unattended?

**Still unproven.** The [second Agitato campaign](agitato-second-review.md) returned Home with **S, 13,607** and a generated memory after one free retry. The controller needed repeated restarts. The [offline check](../docs/setup.md#check-unattended-produce-readiness) remains blocked even when every individual test passes.

The checkpoint checks also load, save and reopen two Week 7 attempts written before the controller recorded parent links. Both must recover the original lesson target without starting a fresh campaign.

## What happened in the monitored campaign

On 12 December 2026 UTC there were **86 live starts** from 10:13:42 through the last restart at 20:12:57. Two dry runs are excluded. The [ledger](../server/tests/agent/fixtures/readiness/interruptions.tsv) records **85 interruptions**. Of these, 73 had saved histories (43 failures, 29 stops and one guard block) and 12 ended before a history was saved. The completed exit is counted separately.

Four stops were cancellations. That leaves **81 non-cancelled interruptions**. One cancellation followed 100 waits on the completed summary, where the controller could only read part of Next. Including that stall gives **82 incidents across 44 causes and 38 repeats**. The three other cancellations have no established controller fault. Of the 82 incidents, 62 involved reading or acting on a screen and 20 involved conflicting evidence or an unexpected screen. Withholding action can be the correct response.

The last 11 interruptions followed the stale screen in the attempt that began at 19:23:36. A final-turn check failed before logging. The controller then stopped at the first ranking and again after requesting the free retry. It confirmed the retry on restart with the ticket balance unchanged at 239. The retry exposed an upgraded title, a status overlay, mixed copies of 眠気 and a missing target for dismissing a card. The day changed after the last play. Two more attempts stopped before logging, first after returning to title and then after TAP TO START. The next attempt passed the login bonus and reopened the same Week 18 result. It stalled on the completed summary. The last restart left that summary. Home was observed separately.

## What the replays establish

### One offline run from setup to Home

The Week 11 journal (160414, steps 11–13) records おでかけ ahead of 休む and 活動支給. The next reading lost おでかけ, then the controller selected and confirmed rest. The journal called both schedules Week 10 and valued recovery at 40%. After a verified midterm pass, the activity schedule now uses Week 11 and 60% recovery. The disrupted replay removes the chosen label for five readings. Both complete runs confirm the same outing after its control is visible again. The missing original screens were reconstructed from the journal, so no live benefit has been measured.

The [campaign replay](../docs/setup.md#run-the-sparse-campaign-replay) uses one controller and one temporary save across all 18 weeks. Both the clean and disrupted runs send the same 59 actions to a disconnected test driver. A missing start button, its delayed reappearance, five stale deliveries, a clipped ranking label, 130 blank result frames and a missing exit button no longer change the expected sequence. The midterm image yields 36,833 and first place. Four training charges take 270 P to 80 P, and the final ends with S, 13,607 and one generated memory. Changing a price or inserting a memory overwrite blocks the affected transaction.

This checks the route between selected points. It reconstructs the setup and weekly menus from saved labels and uses one earlier lesson image, recorded training estimates, reconstructed training screens and a synthetic lobby. It fills in the missing resources once before training. It skips most intermediate screens and battle turns, including the retry and day change covered separately below. It therefore cannot establish a completion rate or prove that a full run needs no help.

### Delayed controls across 32 replay variations

Before the change, **0 of 32** deliberately disrupted replays reached the synthetic lobby. The first stop was a lingering setup screen in 14, Week 6 card receipt in 14, Week 10 ranking in one and Week 10 memory in three. After four observations with no new action the controller gave up, even when it recognized that it had submitted the previous action.

With the new wait, **32 of 32** reached the synthetic lobby. Each sent the expected 59 actions. The [seeded replay](../docs/setup.md#repeat-the-seeded-campaign-drills) varied the duration and location of delays. It scheduled 96 delayed controls across setup, receipt, ranking, memory and Week 16 points. All had the right following action, including the drink after the points reward. A separate delayed lobby entered Produce once. Persistent setup, expired training authorization, changed price and overwrite controls all withheld the unsafe action.

These are different deliveries of one sparse route. The 32 outcomes say nothing about the probability of success on an unfamiliar live screen. The [five interrupted battles](produce-timing-review.md#second-agitato-campaign-and-the-30-minute-target) and moving hands use separate replays. They do not fill the battle gaps in this route.

### Rewards and training

The [offline replays](../docs/setup.md#replay-three-reward-transitions) take one Week 6 card through the reward animation to the next lesson choice. After restarting at the midterm ranking, the controller reads Next from the image and reaches the memory reward. A Week 16 restart uses the logged points receipt to acknowledge the drink once. The original points image is missing. A separate check uses an earlier lesson. The delayed drink check during battle still uses a different screen from the final.

Week 17 stopped 13 times in the training menu and once before logging. The controller replay now makes four edits to two cards and carries their receipts into one final exam handoff. The balance falls from 270 to 80. Some screens are reconstructed and the choices use saved estimates. Changed costs, a different card copy and missing or inconsistent receipts must prevent a second charge or an unverified handoff. This leaves the actual exam outside that replay.

### Retry through the next verified play

The offline controller replay now restores the 22 preceding actions of the second final. It uses the saved last hand, a held 楽観的+ preview, 天下無双's confirmation and two observations of the reduced hand. A second case removes the Focus line from the training preview and ranks that unreadable copy first. Both cases dismiss the preview once, confirm 天下無双 once and reproduce the recorded 25,124 → 53,725. The test substitutes recorded HUD values and rankings for live recognition and search. It verifies this sequence through the next play, leaving full unattended completion unproven.

A further resume check covers the 19:54:27 attempt. Capture 11369 shows the final hand just before the stop. Captures 11370 and 11371 show the selected copy immediately afterward. The test withholds the first dismissal anchor because the failed OCR response was not archived, then uses the visible panel, SKIP button and marker on the next captured view. It joins that dismissal to the later verified play from the same retry. This is a reconstructed recovery across a gap.

### Evidence for the return to Home

The [Agitato ending replay](../docs/setup.md#replay-the-archived-agitato-ending-offline) now links one verified free retry request and confirmation to an offline controller sequence from the daily reset through completion. The recorded outcome was S, 13,607. The controller dismisses the reset, matches the title and bonus, resumes the linked campaign, advances the official failure and grade, saves the memory photo, generates one memory and leaves the summary. Repeated photo and generation prompts produce no duplicate action. A changed fee and a memory overwrite are refused.

The original battle is represented by its trace, and the model decision uses its saved forecast. The ranking's independently read Next label and the generation screen were reconstructed from the original action journal. The replay omits intervening animation and reward pages. The same controller now checks a synthetic lobby after a repeated completed summary. The [recorded exit check](../docs/setup.md#verify-one-recorded-produce-exit-offline) can verify the last transition of a newer run that preserved both screens and the exit tap. The old campaign lacks this evidence. It establishes that the controller issues no new play there. No continuous real-frame recording exists for this whole route, so unattended completion remains unproven.

## What would establish unattended play

- The [five battle timeout checks](produce-timing-review.md#second-agitato-campaign-and-the-30-minute-target) now link recovered readings to recorded actions and later observations. They bridge missing footage, so continuous recovery through the next play still needs observation.
- Connect setup, all 18 weeks, the final and the result flow in one guarded controller run. Keep the original observations across the midterm and Week 16 reward, training payments, retry and daily reset. Require a fresh Home observation after the completed exit. No manual input, resumed checkpoints, duplicate actions or unverified spending may count as success.
- For each unchanged controller version, report **unassisted completions divided by all monitored campaigns started**, with the counts and a 95% binomial confidence interval. Count restarts within a campaign once as an interrupted campaign. Show cancellations and safe refusals separately, and track score, final placement and any unsafe attempts independently. Exclude dry runs and synthetic replays. This campaign changed during recovery, so it provides no success-rate estimate for the current version.
