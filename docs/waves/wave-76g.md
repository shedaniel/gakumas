# Wave 76G — Memory pick reporting and Kanae shadow denials

## Goal and commit

Keep the confirmed memory choice in the run summary and identify the AccountGuard checks that would block Kanae's run under enforcement. Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76g.md`.

## Cause and fix

At step 366 of `20261231-222500`, A (演出計画+, 10,674.40 EV) beat B (エキサイト+, 10,667.75 EV). The audit records the switch from after to before, then `confirm before memory choice`, `confirm before memory selection modal` and finally `keep after memory and continue` on the next control.

The final detail page in `run_auto_memory` inferred the side from `reroll_confirmed` and overwrote the comparison winner. Generating B leaves A eligible. The detail handler now infers a side only when no choice exists. `produce.py` already copies that outcome into the saved event and recommendation. Selection, payment and input guards are unchanged. The archived summary still contains the original error.

## Recorded shadow decisions

The two segments are `20261231-213404` and `20261231-222500`, both ending in `-初-legend-氷渡香名江_メタモルフォーゼ_`. The snapshots contain 319 shadow checks, 225 allowed and 94 denied. The first segment had 28 capability and 10 target denials. The second had 45 and 11.

The [saved audit procedure](../setup.md#audit-recorded-accountguard-denials) matched all 94 denials to distinct recorded inputs. Each denial class had exactly one recorded reason. `capability` means `control incompatible with capability` and `target` means `no matching active item at point`.

| Screen | Action | Deny class | 213404 | 222500 | Total |
|---|---|---|---:|---:|---:|
| `popup_reward` | `dismiss_popup` | `capability` | 21 | 20 | 41 |
| `result` | `auto_memory_finish` | `capability` | 0 | 17 | 17 |
| `event_choice` | `skip` | `target` | 3 | 4 | 7 |
| `setup_wizard` | `scroll_rental_picker` | `target` | 5 | 0 | 5 |
| `result` | `auto_memory_finish` | `target` | 0 | 4 | 4 |
| `consult` | `delete` | `capability` | 2 | 1 | 3 |
| `setup_wizard` | `select_rental_card` | `capability` | 3 | 0 | 3 |
| `exam_ranking` | `advance_exam_ranking` | `capability` | 0 | 2 | 2 |
| `consult` | `ack_custom_receipt` | `target` | 0 | 1 | 1 |
| `consult` | `cancel_custom_picker` | `capability` | 0 | 1 | 1 |
| `consult` | `exit` | `capability` | 0 | 1 | 1 |
| `drink_pick` | `skip_drink` | `capability` | 1 | 0 | 1 |
| `event_choice` | `advance` | `capability` | 0 | 1 | 1 |
| `exam_ranking` | `retry_final` | `capability` | 0 | 1 | 1 |
| `popup_reward` | `dismiss_popup` | `target` | 0 | 1 | 1 |
| `setup_modal` | `receive_legend` | `capability` | 0 | 1 | 1 |
| `setup_wizard` | `filter_rental_plan` | `target` | 1 | 0 | 1 |
| `setup_wizard` | `refresh_rental_picker` | `target` | 1 | 0 | 1 |
| `setup_wizard` | `start_produce` | `capability` | 1 | 0 | 1 |
| `week_schedule` | `confirm_selected` | `target` | 0 | 1 | 1 |
| **Total** | | | **38** | **56** | **94** |

All 21 memory denials came from the single `auto_memory_finish` step with capability `finish_memory`. The 17 capability failures covered nine post-memory advances, four tab switches, two reveals, one photo advance and one carousel switch. The four target failures covered two generation taps, photo selection and the final detail advance.

## Offline verification

On the original code, the isolated `tmp_path` replay reported `after` for a confirmed `before`. It exercises both winners through confirmation, detail, summary and Home, checking the tap reasons, comparison, reported pick and summary. All 41 memory tests passed and all 89 policy IDs matched. Both regression cases also passed with an empty data directory.

## Next steps

Keep shadow mode while reviewing the 42 reward dismissals and 21 memory denials first. Verify the actual controls and target evidence for each group before changing any authorization rule. The audit alone cannot establish input safety.
