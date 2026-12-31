# Wave 75H — Battle SKIP and 元気 OCR

## Goal and commit

Detect the SKIP button through changing stage backgrounds and avoid accepting clipped shield digits. Find the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75h.md`.

## Changes

- The Produce pixel detector and polling cache use the face of the button inside the bag-relative OCR rectangle. The OCR rectangle, lift logic, input timing and core stability checks are unchanged.
- Lessons and exams reject conflicting numeric shield reads and any reliable digit-count mismatch. A conflict or strict prefix/suffix of the mirror triggers a fresh, dynamically located crop. Both 5× renderings (colour and isolated digits) must agree. A failure leaves the HUD value unknown and requests the status panel. A confirmed decrease also requests the panel.
- **Mirror finding.** At baseline `2c3d5f5d`, `plausible_genki` screened high spikes but accepted a clipped 5 from 15. `sync_status` wrote it before checking for a status list. Replaying the baseline assignment reproduced 15 → 5 with no list. The panel reports buffs and cannot confirm shield digits. All three synchronization sites now carry verification evidence, and the write itself refuses an unverified strict prefix or suffix. The retry never supplies the predicted value as an observation.

## Offline verification

[Replay commands and calibration exclusions](../setup.md#replay-battle-skip-detection-offline) use the recorded HUD images as positives and saved scenes without OCR text containing SKIP as negatives, following the prototype. The December 19 run predates its sampling range. For the other four runs we excluded the seed-7 prototype draws (four HUD and five scene files per run), even if its time limit would have stopped it earlier. These runs also predate the latest 45 runs sampled by the earlier prototypes. Thresholds stayed fixed throughout.

| Run | Idol | Battle | Detected / HUD | False accepts / scenes | Scenes with anchor |
|---|---|---|---:|---:|---:|
| 20261219-213714 | 葛城リーリヤ | Lessons | 261/264 | 0/155 | 81 |
| 20261225-153654 | 花海佑芽 | Lessons | 119/122 | 0/130 | 55 |
| 20261225-173829 | 花海佑芽 | Exam | 156/157 | 0/29 | 0 |
| 20261229-115118 | 氷渡香名江 | Lessons | 187/189 | 0/110 | 41 |
| 20261229-123354 | 氷渡香名江 | Exam | 235/235 | 0/96 | 15 |
| **Total** | | | **958/967** | **0/520** | **192** |

Overall recall was **99.07%** including both unlocated HUDs. With an anchor it was **958/965 (99.27%)**, with **0/192** false accepts. Lessons alone were 567/575 (98.61%) and exams 391/392 (99.74%). Seven rejected HUD plates showed faded SKIP lettering during card selection. The two unlocated images were December 19 HUDs 009 and 196. The scene set includes menus, transitions and faded controls, so these are OCR-labelled replay counts, not an estimate of the live false-positive rate.

The SKIP polling tests now draw the button inside the actual plate. The Wave 16A SKIP fallback assertion still expected 180 ms on the unchanged baseline. It now checks the 150 ms inter-read delay introduced in [Wave 62A-3](wave-62a3.md), with no change to runtime delays.

The final lift, settle, battle-target, plate and shield selection passed 89 tests in 41.97 s with one skip. The skipped W16 test looks under the checkout's data directory. It passed in 5.91 s with its unchanged test and archived JSON/JPEG pair in an isolated directory. The remaining late HUD, lesson HUD and battle latency cases passed 109 tests in 101.37 s with three overlapping cases deselected. All 199 distinct cases passed. The policy check matched 82 IDs and the whitespace check passed.

The five-run scan completed. A second CLI replay was interrupted after reproducing December 19. Recounting all five runs with the CLI label reader and the original scan results independently reproduced the table.

## Next check

On a separately authorized run, compare settle rejections and shield-related popup counts. This offline change has no live timing or score measurement.
