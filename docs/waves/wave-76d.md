# Wave 76D — Rental plan filter and refresh

## Goal

Recover the rental search in run `20261231-212309` while keeping the requested support and existing guard checks.

## Commit SHA

Resolve the introducing commit with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76d.md`.

## Changes

Step 11 opened the picker. Two loading reads preceded five downward scrolls. The saved pages showed other rewards and no matching header. Step 19 showed two `サポート重複` rows with the same non-target reward. Excluding them left zero candidates. The old planner toggled the filter on any empty result before it reached scroll or refresh. Step 20 excluded both `プラン不ー致` rows and stopped because the one toggle had already been spent.

The live planner now checks the fill near the detected label above the footer. Both states show a white tick. A gray square permits one enable per visit, including after restoring an old checkpoint that recorded a toggle off. A new pass preserves the refresh budget. Excluded rows can establish that scrolling stopped, but cannot be selected. The same 14-scroll and eight-refresh caps apply. No target, fallback or account permissions changed.

## Offline verification

- The [offline setup gesture tests](../setup.md#7-check-it-works) passed 99 tests. The additional rental cases in `test_produce.py` passed 13. All 87 policy IDs matched.
- Replayed the archived scenes and JPEGs for steps 14, 16, 17, 19 and 20 through the live planner with a read-only frame stub. Steps 15 and 18 have recorded drags but no archived scenes. The regression tests use distinct synthetic pages for those two steps.
- Step 19 still had space below the scrollbar. The planner continued to scroll. Repeating that viewport to simulate the end of the list produced refresh 1 on the circular-arrows button left of `Lv`. Both step 20 and the later paused read (`ラ適正`) produced a guarded enable from the saved state. Ambiguous fill and ambiguous labels produced no filter tap.

## Next steps

Review before integration. The replay establishes the planned actions only. No service restart, live input or successful rental was attempted.
