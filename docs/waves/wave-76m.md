# Wave 76M — AccountGuard shadow denials

## Goal and commit

Recognize verified Produce inputs without granting authority to ambiguous, disabled or irreversible controls. Keep shadow mode until live evidence supports enforcement. Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76m.md`.

## Recorded denials

Kanae spans `20261231-213404` and `20261231-222500`. Kotone Sekaiichi is `20261231-231434`. The [audit replay](../setup.md#audit-recorded-accountguard-denials) matched all 201 denials to distinct inputs. Each entry reports phase, screen, reason, plan, requested capability, actual recorded target and the new verdict. The recorded reasons were `control incompatible with capability` (C) and `no matching active item at point` (T).

| Recorded shadow denials | Recorded C + T | Reproducible before → after | Unscored | Newly allowed |
|---|---:|---:|---:|---:|
| Kanae | 73 + 21 | 80 → 14 | 14 | 66 |
| Kotone Sekaiichi | 83 + 24 | 91 → 17 | 16 | 74 |
| Both | 156 + 45 | 171 → 31 | 30 | 140 |
| All eight snapshots with shadow checks | 269 total | 225 → 42 | 44 | 183 |

The other five snapshots are `20261231-211025`, `20261231-212309`, `20270101-002647`, `20270101-004030` and `20270101-010957`. The last segment was growing, so the matched replay froze the run at step 177 and evidence sequence 3707. Archives collected later can differ.

The original audit counts never change. Of the 201 inputs, 19 lack an exact outer plan or scene and 11 lack the internal memory target. Neither an absent input nor a missing detector box counts as a successful repair. The replay uses the actual memory control centre or the photo cell derived from the recorded badge. An outer Next plan never substitutes for a chained tap.

Each cell below gives **recorded C+T → still denied / unscored**. The same tap may fail a different check on replay because archived scenes precede detector enrichment.

| Phase | Screen | Action | Capability | Kanae | Kotone |
|---|---|---|---|---:|---:|
| in_produce | consult | ack_custom_receipt | advance_reward | 0+1 → 0 / 0 | 4+0 → 0 / 0 |
| in_produce | consult | cancel_custom_picker | cancel | 1+0 → 0 / 0 | 2+0 → 0 / 0 |
| in_produce | consult | delete | select_offer | 3+0 → 3 / 0 | 1+0 → 1 / 0 |
| in_produce | consult | exit | exit_visit | 1+0 → 0 / 0 | 1+0 → 0 / 0 |
| in_produce | drink_pick | confirm_overflow | confirm_offer | — | 2+0 → 0 / 0 |
| in_produce | drink_pick | select_overflow_drink | select_offer | — | 0+4 → 4 / 0 |
| in_produce | drink_pick | skip_drink | skip_offer | 1+0 → 0 / 0 | — |
| in_produce | event_choice | advance | advance_dialogue | 1+0 → 0 / 1 | — |
| in_produce | event_choice | skip | advance_dialogue | 0+7 → 3 / 4 | 3+6 → 3 / 4 |
| in_produce | popup_reward | dismiss_popup | advance_reward | 41+1 → 5 / 1 | 39+0 → 5 / 1 |
| in_produce | setup_modal | receive_legend | advance_reward | 1+0 → 0 / 0 | 1+0 → 0 / 0 |
| in_produce | week_schedule | confirm_selected | confirm_schedule | 0+1 → 1 / 0 | 0+2 → 2 / 0 |
| in_produce | week_schedule | lesson | select_schedule | — | 1+0 → 0 / 0 |
| post_produce | exam_ranking | advance_exam_ranking | advance_ranking | 2+0 → 0 / 0 | — |
| post_produce | exam_ranking | keep_final | advance_ranking | — | 0+1 → 1 / 0 |
| post_produce | exam_ranking | retry_final | free_retry | 1+0 → 1 / 0 | — |
| post_produce | result | advance_result | advance_result | — | 1+0 → 0 / 0 |
| post_produce | result | auto_memory_finish | finish_memory | 17+4 → 1 / 5 | 18+1 → 0 / 6 |
| setup | scenario_select | setup_step | navigate_setup | — | 1+0 → 0 / 0 |
| setup | setup_wizard | dismiss_another_ver_modal | navigate_setup | — | 2+0 → 0 / 0 |
| setup | setup_wizard | filter_rental_plan | navigate_setup | 0+1 → 0 / 0 | 1+0 → 0 / 0 |
| setup | setup_wizard | open_rental_picker | navigate_setup | — | 1+0 → 1 / 0 |
| setup | setup_wizard | prev_idol | navigate_setup | — | 0+9 → 0 / 5 |
| setup | setup_wizard | refresh_rental_picker | navigate_setup | 0+1 → 0 / 1 | — |
| setup | setup_wizard | scroll_rental_picker | navigate_setup | 0+5 → 0 / 1 | 0+1 → 0 / 0 |
| setup | setup_wizard | select_rental_card | navigate_setup | 3+0 → 0 / 1 | 2+0 → 0 / 0 |
| setup | setup_wizard | setup_next | navigate_setup | — | 2+0 → 0 / 0 |
| setup | setup_wizard | start_produce | start_produce | 1+0 → 0 / 0 | 1+0 → 0 / 0 |

## Changes and remaining stops

- A reward title must bind to its own OCR box. Catalogue recognition uses matching effect text or corroborating card artwork or title. Japanese particles in effect lines previously caused them to be discarded as dialogue. The receipt check retains these lines for comparison. A verified training receipt uses the existing parser, including wrapped lines. A passive deletion receipt is distinct from an actual deletion control.
- Memory controls require a post-Produce lease and the corresponding reveal, photo, comparison or detail evidence. A single Kanae Next still overlaps a different button. The 11 absent targets include four generation inputs. Their dispatch points cannot be recovered from the outer plan.
- Setup gestures repeat the existing anchor detectors on the current frame. Rust verifies the result, including both endpoints and potential buttons across a rental drag. A friend name needs its adjacent PLv and a verified rental picker. No follow control gains permission.
- The six replayable historical SKIP target failures are dim. Replanning used an active fast-forward control on five screens and produced no tap on the sixth. Kotone step 305 now selects the P-item title instead of a sentence containing 獲得時. The table scores the historical inputs.
- Eight supply chest icons and one empty rental plus were absent from the pre-detector scenes. A header alone cannot authorize them. The other unresolved targets are three schedule selections, four drink checkboxes, a dim P-point banner and a ranking Next whose OCR reads `7`. Four delete controls and one retry with a forbidden label stay denied. The original guard still owns transaction proofs and runs first.

## Matched replay including approvals

With `--include-allowed`, the tool also checks for newly denied inputs. The extra five are all deletion confirmations, four for Kanae and one for Kotone. Four originally approved taps in the eight snapshots already failed replay before the change because the archived OCR lacked their target. Both versions score exactly the same inputs.

| Shadow checks | Recorded | Replayed | Unscored | Denied before → after |
|---|---:|---:|---:|---:|
| Kanae | 319 | 274 | 45 | 81 → 19 |
| Kotone Sekaiichi | 342 | 292 | 50 | 93 → 20 |
| All eight snapshots | 865 | 738 | 127 | 229 → 51 |

## Planned-tap replay and verification

The ordinary archive replay scores outer plans only. It includes plans without a recorded shadow check and cannot reconstruct internal memory inputs. Matching after-counts on the named runs are coincidental.

| Outer plans | Plans | Checked | Unscored | Denied before → after |
|---|---:|---:|---:|---:|
| Kanae | 296 | 256 | 40 | 66 → 19 |
| Kotone Sekaiichi | 319 | 275 | 44 | 80 → 20 |
| All 825 logs | 18,754 | 12,916 | 5,838 | 4,438 → 1,703 |

Across the archive, capability denials fell from 2,901 to 835 and target denials from 1,524 to 855. All three account-danger denials and ten lease denials remained. Both builds skipped the same 2,963 missing decisions and 2,875 missing exact scenes.

The optimized extension was built locally with `CARGO_BUILD_JOBS=4 nice -n 10 cargo build --release -p gk-py`. All 205 Rust UI tests passed. The four requested Python files passed 855 tests. Another 63 passed across the replay and rental suites and three targeted controller regressions. All 89 policy IDs matched. The diff passed the whitespace check.

No live input, service changes or enforcement change. Before considering enforcement, capture another full shadow run and review unresolved controls using the dispatch-time detector evidence.
