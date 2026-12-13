# Where the Agitato Legend run spent its time

[Run review](produce-retrospective.md) · [Produce agent](produce-agent.md)

On 12 December 2026, **86 minutes 43 seconds** elapsed from the start button to the stop on the memory photo sequence. The controller ran for **66 minutes 27 seconds** across five segments. The four gaps between them took **20 minutes 16 seconds**. The last segment alone lasted 31 minutes 4 seconds.

The most promising speed improvements are keeping the controller running through transitions and reducing how long it waits for the screen to be read. Foreground search waits during 99 battle moves totaled just **33.4 seconds**.

## Five segments

All times are JST. A gap begins at the previous run’s last saved update. It can include debugging, manual play, downloads and restarting the controller. We cannot tell how much of each gap the game needed.

| Local time | Active | Gap before | What ended the segment |
|---|---:|---:|---|
| 17:26:35–17:33:37 | 7:02 | — | Four unclassified 移動中 screens after the W4 download |
| 17:40:16–17:58:06 | 17:49 | 6:40 | Midterm turn schedule failed to open |
| 17:59:10–18:07:55 | 8:46 | 1:04 | Repeated an outing preview with 25 P for an 80 P choice |
| 18:19:31–18:21:17 | 1:46 | 11:36 | Stopped during the W12 lesson download |
| 18:22:14–18:53:18 | 31:04 | 0:57 | Repeated the advance plan during the memory photo transition |

The snapshots contain 523 steps, including six before the recorded プロデュース開始 tap. The table excludes 57.3 seconds of preset checks before that tap and earlier setup attempts. It ends at the controller stop. The game showed the final evaluation of 15,893 about 26 seconds earlier. Durations are rounded separately.

## Active time, counted once

| Phase | Time | Share |
|---|---:|---:|
| Weekly decisions, navigation, dialogue, loading and rewards outside battles | 30:40 | 46.2% |
| Seven battle setups through the first ready hand | 9:15 | 13.9% |
| Playing cards, using drinks and skipping, including waits between moves | 19:52 | 29.9% |
| Last move through each battle result | 2:53 | 4.3% |
| Interrupted midterm attempt before the restart | 1:04 | 1.6% |
| After the final ranking through the photo stop | 2:43 | 4.1% |

The last row includes 97.5 seconds of landscape playback between two observed orientation changes. An empty OCR scene during that playback does not mean the game has stalled.

| Battle | Setup | Moves | Result | Total | Actions |
|---|---:|---:|---:|---:|---:|
| W4 | 71 s | 97 s | 24 s | 3:12 | 9 |
| W7 | 66 s | 56 s | 26 s | 2:28 | 6 |
| W10 midterm, successful attempt | 73 s | 287 s | 34 s | 6:35 | 23 |
| W12 | 89 s | 102 s | 15 s | 3:26 | 7 |
| W14 | 78 s | 146 s | 29 s | 4:12 | 13 |
| W16 | 89 s | 124 s | 14 s | 3:47 | 12 |
| W18 final | 89 s | 380 s | 32 s | 8:21 | 29 |

The logs called both midterm attempts “final.” The table uses the actual order and ranking screens. An action is a logged move, so several can occur on one turn.

## What the controller waited for

The timing counters give a second view of the same run. They cover 50:40 of the 66:27 active, leaving **15:47 without a detailed breakdown**. The clock flushes at battle boundaries and after plays. A “before the battle” line can include the previous battle’s result. Whole segments with no battle, interrupted work and end-of-run waits can lack a flush. The table below is independent of the phase table.

| Exclusive seconds | Full scene | Region or popup OCR | Fixed sleeps | Foreground search | Tap delay | Other |
|---|---:|---:|---:|---:|---:|---:|
| Before battle handoffs | 1,053.3 | 148.5 | 38.5 | 0.6 | 48.8 | 3.0 |
| Completed setups | 158.4 | 269.5 | 95.3 | 0 | 7.2 | 24.6 |
| 99 moves | 122.0 | 753.1 | 280.2 | 33.4 | 3.6 | <0.1 |

The 411 full-scene waits averaged 3.25 seconds. The 1,848 region and popup reads averaged 0.63 seconds. Together they account for **41:45 of active time**. The 11:48 spent waiting for a playable hand, 2:16 reading statuses and 1:51 checking whether a play landed overlap these categories. Five plays needed an input retry. Search ran ahead successfully 24 times and discarded 29 predictions. Its background CPU time is separate from the time it blocked a move.

## What to improve first

These are estimates from one run. The options overlap, so adding them would overstate the savings.

1. **Prevent avoidable stops.** The two transition stops alone preceded 7:36 of gaps. The outing stop preceded another 11:36. Recognize progress and moving screens, verify affordability before previewing a choice, and recheck a missing schedule before restarting. Keep the guard on unknown dialogs. The gaps are ceilings on the possible gain. Some transition and affordability handling has already changed since this recording.
2. **Shorten scene waits.** A 25% reduction in recorded full-scene waits would save about 5:33. Request a new scene on a detected screen change, coalesce concurrent requests, and reuse a result only for the same unchanged frame. Require a fresh read after an input. Measure the full-frame service separately from popup OCR.
3. **Reduce repeated OCR.** A 25% reduction in recorded region and popup waits would save about 4:53. First avoid rereading a known non-item header. Seven retries of 通常・SPレッスン上限 still produced the same low-confidence item and occupied 65.9 seconds. Four repeat deck scans took at most 85.9 seconds until the next tab tap. Only one improved the count, from 16 to 17 of 25. Reuse a verified deck only when the acquisition history and visible count agree. Otherwise keep a fresh scan.
4. **Wait on positive visual changes.** Replacing a quarter of the fixed sleep time with earlier verified readiness would save up to 1:43. Keep a timeout and a positive check for a changed hand, resolved input or identified modal. There is no evidence that arbitrary taps would safely shorten the concert.

Even removing all four gaps leaves 66:27 of controller work. Reaching **30 minutes** would still require saving 36:27, about 55% of active time. Halving both measured screen-reading categories alone would leave about 45:35.

### Existing settings

This run used `think=1` and `deals=16`. The Produce console offers `think=0.5`, `1` or `2` seconds per battle decision and `deals=8`, `16` or `32` for offer comparisons. Cutting the battle budget in half would save about 17 seconds if the recorded foreground waits scaled linearly. It may weaken close decisions. The logs do not isolate offer ranking time, so there is no measured saving for changing `deals`. The battle loop already defaults to `fast=1` and skipped 17 status checks while retaining 33 reads. The [setup guide](../docs/setup.md) covers the optional remote OCR helper and how to [reproduce the timing report](../tools/agent/produce_time.py).

## Change after this run

The item reader now excludes the Challenge cap summary before matching names. All seven recorded item retries had this summary as their only uncertain row. Each retry still produced the same incorrect match to 美鈴からの贈り物. Those windows totaled **65.9 seconds**, a potential saving on this run. A new live run is needed to measure the actual change. Uncertain item names still get a second read, as do incomplete decks.

## Lesson reads after the review

The next SP lesson exposed a timing and scoring issue. The controller thought it was on turn 11 of 8 when the screen showed five turns remaining. Lessons now use their own goal dial and stamina heart to locate the numbers and combine the readings in one OCR request per frame. On the held W4 screen a selected card projected 30 more points. The actual score was 86. The card preview showed 21 HP after the cost. Two readings without a selected card determine the HP available to spend (23 in this example). The controller checks again after deselection and rejects conflicting observations or an incompatible battle trace. This change still needs a timed full run.

During a later Week 7 Dance lesson, the controller mistook the normal lesson for SP when trying to resume. It now checks the original lesson introduction and recovers the observed 90 CLEAR and 250 PERFECT targets. On turn two it paused safely when an orange illustration obscured the selection cue. It now checks the label position and rereads HP and score after deselecting the card.

On turns four and six, the classroom floor and the orange selection marker blended together. A second check now isolates the brighter part of the marker. The detector found the right card in 19 saved images with one to four cards in hand and rejected 14 unselected or obscured hands. These are replay results. A new background may still cause a safe pause.

At the next turn the text reader missed the digit 4 and stopped. A second check now compares the counter with the game's numeric glyphs. It recovered 4 left and 143 points from the stopped screen. A disagreement with text OCR still blocks play.

## Interruption comparison through the next midterm

The next Agitato run had **24 saved interruptions by the midterm**. The earlier run had **two by the midterm and four before the final score**. A single missed interaction can cause several stops when recovery reaches the same obstacle again. These counts measure how often control returned to the operator. They cannot estimate the failure rate of one fixed software version because the controller changed during both runs.

The comparison starts at the first プロデュース開始 tap in each run. For 12 December 2026, use the following inclusive boundaries. Times in the report are JST. Run IDs use UTC.

| Run | Saved ID range | Observation window | Progress |
|---|---|---|---|
| Earlier | 20261212-082537 through 20261212-092213 | 17:26:35–18:53:18 | Final score 15,893. Exclude the photo advance loop after the score. |
| Later | 20261212-101342 through 20261212-145742 | 19:14:55–23:58:31 | Midterm underway. The next attempt started at 23:59:54, outside this window. |

Of the 24 later interruptions, **19 were recognition or recovery failures**, two involved sensitive decisions and three were cancellations. The 19 include cases where stopping was appropriate until the screen could be verified. The two sensitive decisions were a guard reacting to the description of stamina consumption and a repeated selection in the card deletion flow. Only the second involved deletion. The logs do not establish that a person needed to decide either one. Of the three cancellations, one followed an incorrect turn count. The journal does not give a reason for the other two.

| Cause | Count | Saved IDs after 20261212- | Evidence |
|---|---:|---|---|
| Card selection or title | 9 | 140507, 141807, 142012, 142236, 142331, 142514, 142649, 142835, 143202 | Three marker misses, one missing scene timestamp, one 発勝負 alias, three failed lifts of 無自覚チャーム+ and one of 眠気 |
| Inventory layout | 4 | 135303, 135718, 141514, 143532 | Grid shown but list toggle unrecognized, three in Week 7 and one at midterm entry. The latter snapshot still said Week 9. |
| Battle readings or readiness | 4 | 104807, 105104, 145411, 145742 | Week 4 preview HP disagreement and unreadable turn, then midterm hand row missing and readiness timeout |
| Transitions | 2 | 105918, 135100 | Post-lesson transition classified as scenario selection, then a shared no-action count across reward and card screens |
| Guard and deletion | 2 | 101537, 134007 | Class description contained を消費. The delete picker kept previewing ステージングの基本. |
| Cancellation | 3 | 101342, 102424, 110428 | Opening transition, Week 4 false turn 11 and Week 5 reward |

Week 7 alone accounted for **12 of 24**. All nine selection stops and three inventory misses occurred there. The saved statuses were 17 failed, six stopped and one guard block. Three additional live attempts were refused **before a run was saved**, so they are separate. At 23:35:13 the requested lesson did not match the latest checkpoint. At 23:49:35 and 23:50:51 the exam HUD changed or remained unresolved across schedule verification. Times are attempt starts. The ambiguous shop price at 22:36 and the one-step shop preview at 22:39 were dry runs. The earlier window had no additional live refusals before a save.

The controller now reads the grid or list symbol before switching layouts. If it already sees a list, it leaves the toggle alone. After a switch it must see a newer inventory screen showing a list and a matching count. Offline replays cover the Week 7 grids, the Week 7 list and the midterm grid that had no readable toggle text.

The Week 13 supply screen can show two chests without a readable button. The controller now locates a visible chest on a verified gift screen. With a drink or card picker in front it leaves the chest alone.

The earlier Week 11 log named ステップの基本 at selection and イメチェン at confirmation. There is no proof of the actual replacement in that log. The controller now requires a matching preview and keeps the old card until it can identify the replacement from the receipt.

The earlier result sequence repeatedly aimed for a missing Next button. A text-only result now waits. A new frame can establish the button by its shape and a separate read of 次へ. An overwrite prompt pauses the controller. This was tested offline with synthetic buttons and the observed screen text.

### Prevention priorities

1. **Verify a lifted card before repeating an input.** Use the title, upgrade mark and SELECT position from the same frame. Reject malformed label geometry. If the first preview did not appear, re-read the entire hand and meter. Retry a preview only on an unchanged, unselected hand and a unique matching card. Recheck the outcome after every input. The marker and geometry repairs above address observed failures, but require another full run to measure their benefit.
2. **Recover the inventory view without guessing.** Check both toolbar glyph and content layout. Re-read a missed glyph on a stable screen. Confirm the resulting list and card count before scrolling. Preserve the last verified permanent deck when the battle shows only some cards or includes generated ones.
3. **Reset a wait counter when the screen actually changes.** A reward with no action followed by a new card picker merits its own observation window. Retain an overall timeout and the repeated-action detector. During a battle compare two independent reads against the expected turn, HP and score.
4. **Keep decision guards separate from recovery.** A repeated deletion preview must never authorize deletion. Show the exact missing proof for a stale checkpoint, ambiguous price or changed exam HUD. Correct the observation first and re-evaluate the action against current state.

Reproduce from the Linux host with [the interruption audit](../tools/agent/produce_interruptions.py) and [setup instructions](../docs/setup.md). The audit joins snapshots to the local controller journal. A missing journal range prevents a reliable breakdown.

## Second Agitato campaign and the 30-minute target

The second campaign took 9 h 59 min 18 s elapsed. Its 74 saved attempts totaled 2 h 13 min 41 s of recorded session time, which includes repeated work. Neither number measures one uninterrupted playthrough. The journal records 149 exam settling intervals with 193.96 seconds of regional reads and 159.56 seconds of additional full-scene reads. They include unsuccessful attempts.

| Workstream | Since the last report | Now and why | Next |
|---|---|---|---|
| Inventory | The original Week 12 scan took 40.756 seconds for 19 pages. A separate resumed scan took 37.817 seconds from the card tab to the close request. | The saved resume meets the stricter inventory check, avoiding the second list and item scans. It still requires fresh confirmation of the hand, score and statuses. Some of the 37.817 seconds still go to confirmation. The live saving is unknown. | Measure the next authorized resume. |
| Page reading | The same six archived responses and six wheel movements took 4.248 seconds with the old scheduling and 3.480 seconds with overlapping reads. | Replay time fell 18.1%. Real network contention and game animation can change the gain. | Check live scan times on the next authorized run. |
| Turn changes | Verified pairs of unchanged hands can replace redundant waiting. Every intervening status check still requires a fresh view. | This removes a second pair when no action occurred, and avoids requesting a full scene that was already read for this decision. | Measure how often those conditions hold. |
| Timeout recovery | Five cases now continue through the recorded action and following observed hand or resource change. | These checks bridge missing footage with recorded observations and simulated input. They cannot prove unattended completion or a 30-minute run. | Retain continuous observations in a future authorized run. |

The [reproduction steps](../docs/setup.md#measure-the-battle-read-changes) explain the benchmark. At W4 the score rose from 143 to 178. The first midterm case gained 460 points, and the second moved to the next turn with HP falling from 25 to 22. The W14 whey drink enabled the extra play, followed by 楽観的+ leaving the hand and the shield falling from two to one. The final's turn 11 went from 12 shield to nine after 大胆不敵+. These are comparisons against later observed game readings, with reconstructed confirmation events where the original images were missing.

### Battle recording overhead

The recorder can preserve the same frame the controller read, including hand and turn observations made outside the normal screen reader. On 12 local saves of the archived 540 × 960 Week 4 hand, the median delay to the caller was **0.222 ms** and the longest was **0.799 ms**. The background worker finished each PNG outside the timed interval. This measures submission and copying on one host. It cannot establish total overhead during live play or guarantee an image for every decision.

## Offline controller latency check

**The 30-minute target remains unverified.** The [offline ledger](../tools/agent/produce_latency.py) matched each of the first run's 99 logged moves to a trace by time, turn and action. They comprised 88 card plays, eight drinks and three skips. The eight handoffs, including one interrupted midterm, requested a second per decision. Foreground search waited 33.43 seconds in total. Removing even that entire wait would leave 65:53 of active work.

The first run took 66:27 of active time up to the photo stop. Reducing only the measured full-screen and regional reading waits by half would leave 45:34. A 75% reduction would leave 35:08. Hitting 30 minutes this way would require reducing those waits by **87.3%**, holding all other work fixed. The calculation retains 15:47 without detailed counters and excludes the 20:16 gaps. It does not add overlapping waits or credit any separate benchmark as observed live savings.

**Inventory parsing.** On 58 saved inventory scenes, all 218 parsed rows matched the prior implementation with the same 1,045-name catalogue. Processor time fell from 21.55 to 1.22 seconds, a 94.3% reduction. A separate trial measured 20.33 to 1.16 seconds. These timings start after OCR. The second campaign logged 700 inventory pages over 38 passes, including repeated attempts. The 58 saved scenes are a convenience sample, so multiplying this gain across the whole campaign would be unreliable.

**Continuity.** The separate inert route reached Home across all 18 weeks, with 74 accepted views and 59 authorized inputs. It omits most intermediate screens, uses a simulated clock and substitutes the battle handoff. Five separate timeout replays continued through the next action and observed effect. All 80 injected moving-hand or changed-label sequences waited for the new settled pair. These checks cannot predict elapsed time on a fresh unattended run. See the [reproduction steps](../docs/setup.md#measure-produce-controller-latency-offline).
