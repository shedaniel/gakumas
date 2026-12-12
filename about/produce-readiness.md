# Can the next Legend run finish unattended?

**Still unproven.** The second Agitato campaign needed repeated restarts. The [offline check](../docs/setup.md#check-unattended-produce-readiness) covers every week and the return home. No recording yet shows the current controller completing that whole route in one attempt.

Through 19:23:36 UTC on 12 December 2026 (the start of the last included segment), the [ledger](../server/tests/agent/fixtures/readiness/interruptions.tsv) has **74 interruptions**. There were 65 with a saved run and nine before the controller created one. Three were cancellations. The other 71 comprise **35 distinct types of interruption and 36 repeats**. These are attempts within one changing campaign. They cannot predict a failure rate for the next version.

- **54 stops in 27 categories** concerned reading or acting on a screen. Examples include six unreadable card titles, five battle timeouts and five missing inventory switches. Fresh evidence may let play continue.
- **17 stops in eight categories** involved conflicting information or an unexpected screen. These include upgraded cards, changed training costs, a deletion prompt and an incorrect checkpoint. The controller should keep withholding action while the conflict persists. A replay must show how it proceeds when trustworthy evidence returns or a verified cancellation is available.

## Where confidence is lowest

1. **Finishing the exam.** Two training previews reported a changed hand and one could not verify the lifted card’s effect. The next attempt stopped on a stale screen. The final needs to follow the exact copy as the remaining cards move, then act on a fresh decision. The five timeout controls recover battle readings. They end before the next play.
2. **Completing training.** Week 17 stopped 13 times in the training menu and once before a log was created. The tests check individual choices and receipts. A continuous replay still needs to show both cards completed once, the right balance and an exit into the exam.
3. **Moving between screens.** The [offline replays](../docs/setup.md#replay-three-reward-transitions) take one Week 6 card through the reward animation to the next lesson choice. After restarting at the midterm ranking, the controller reads Next from the image and reaches the memory reward. A Week 16 restart uses the logged points receipt to acknowledge the drink once. The original points image is missing. A separate check uses an earlier lesson. The delayed drink check during battle still uses a different screen from the final.
4. **Getting home.** Separate controls cover the ranking, retry safeguards, ending, grade, photo, memory, rewards and lobby. They do not establish that this campaign passed between all those stages unaided. A changed payment or destructive prompt must still stop the controller.

A passing component test establishes one behavior. A sequence demonstrates a limited series of actions in an offline controller. A successful restart, an appropriate refusal and a series assembled from different runs cannot establish unattended completion. The report lists later linked segments separately until their history is reviewed.

### Retry through the next verified play

The offline controller replay now restores the 22 preceding actions of the second final. It uses the saved last hand, a held 楽観的+ preview, 天下無双's confirmation and two observations of the reduced hand. A second case removes the Focus line from the training preview and ranks that unreadable copy first. Both cases dismiss the preview once, confirm 天下無双 once and reproduce the recorded 25,124 → 53,725. The test substitutes recorded HUD values and rankings for live recognition and search. It verifies this sequence through the next play, leaving full unattended completion unproven.

### Evidence for the return to Home

The [Agitato ending replay](../docs/setup.md#replay-the-archived-agitato-ending-offline) now links one verified free retry request and confirmation to an offline controller sequence from the daily reset through completion. The recorded outcome was S, 13,607. The controller dismisses the reset, matches the title and bonus, resumes the linked campaign, advances the official failure and grade, saves the memory photo, generates one memory and leaves the summary. Repeated photo and generation prompts produce no duplicate action. A changed fee and a memory overwrite are refused.

The original battle is represented by its trace, and the model decision uses its saved forecast. The ranking's independently read Next label and the generation screen were reconstructed from the original action journal. The replay omits intervening animation and reward pages. Home is checked separately with a synthetic lobby after the saved completion. It establishes that the controller issues no new play there. No continuous real-frame recording exists for this whole route, so unattended completion remains unproven.
