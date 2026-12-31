# Wave 75I — AccountGuard archive replay

## Goal and commit

Measure historical shadow denials offline, close verified targeting gaps and preserve the mandatory legacy checks. Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- tools/agent/replay_account_guard.py`.

## Changes

- The [replay CLI](../../tools/agent/replay_account_guard.py) counts planned inputs, including drags. It uses the real action mapping, lease, Challenge sanitizer and Rust authorization. An absent or ambiguous decision or scene cannot become an approval. A missing capability on an otherwise complete join is a denial.
- Passive reward text must bind at the tap on a recognized popup. A dialog anywhere or an active button at the tap disqualifies this path. Some archived メモリー効果 labels are themselves detected as active buttons and remain blocked.
- Event confirmations must match the controller index and the unique selected answer. The parser must recognize event choices and the fast-forward control. Shared OCR helpers handle noisy dialogue icons and stat-specific lesson labels above one SELECT badge.
- Memory taps now run the second check after legacy approval, before dispatch. Download recovery requests network authority after the second read. The new confirmation rule requires the download title and body and a unique 決定.
- Shadow remains the default. Setup gestures, raw input paths and live services are unchanged.

## Archive verification

Use the [setup command](../setup.md#7-check-it-works) against `/media/gakumas/data/produce`. For the baseline, use the same CLI with the guard from `2c3d5f5d` and the shared action-name extraction. Both replays loaded the worktree release library via `GK_PY_SO`. After the original build received SIGTERM, I used the same two-job release settings with optimization and LTO disabled for both builds. This full scan includes older logs without evidence and has no time cutoff. The 105-run prototype stopped after 45 seconds.

The same 817 run logs yielded 17,935 planned inputs, including 359 drags. Of these, 2,963 lacked a matching decision and 2,759 lacked an exact scene. All 5,722 stayed unscored in both runs.

| Outcome or denial class | Before | After |
|---|---:|---:|
| Checked | 12,213 | 12,213 |
| Allowed | 6,744 | 7,976 |
| Denied | 5,469 | 4,237 |
| Capability | 3,973 | 2,757 |
| Target | 1,486 | 1,470 |
| Lease | 10 | 10 |
| Account danger | 0 | 0 |

The table below combines denial reasons within each action. All other groups were unchanged, including 952 setup-wizard denials. Both scans counted 267 missing capabilities.

| Screen and action | Before | After |
|---|---:|---:|
| `popup_reward.dismiss_popup` | 2,649 | 1,875 |
| `event_choice.confirm_choice` | 294 | 8 |
| `event_choice.skip` | 217 | 79 |
| `event_choice.fast_forward` | 17 | 1 |
| `week_schedule.confirm_selected` | 141 | 123 |

The archive measures coverage of historical plans. The danger regression evidence comes from the separate Wave 75A tests. The two direct helper paths are covered by offline dispatch tests.

## Checks

All 205 Rust tests and 695 requested Python tests passed, including the Wave 75A danger cases, the isolated CLI threshold test and the memory and download dispatch tests. Two additional download tests passed with `-k data_download` on `server/tests/agent/test_day_reset.py`. All 82 policy IDs matched and the diff whitespace check passed.

## Remaining work

Keep enforcement off. Review the residual examples in the JSON before rollout. Some taps used a zoomed OCR read or an image detector after the archived scene. Replaying the original scene cannot prove those targets. Setup gesture grounding belongs to Wave 75J.
