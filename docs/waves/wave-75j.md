# Wave 75J — Resolve setup gestures from visible controls

## Goal and commit

Remove fixed setup points while preserving account protections. The implementation and this report share a commit. Resolve its SHA with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-75j.md`.

## Changes

- Use detected Next buttons, scenario arrows and Legend switches. Match the icon strokes across the full frame when OCR misses them. Never tap a gap between footer buttons.
- Share the counter and footer grid with the slot 20 writer. Use the outer first-row cells for preset swipes and the last support cell for rental reopens. Retire the unused fixed-slot editor.
- Rebind each gesture to its source element before dispatch and preserve the original scene for both guards. Missing or ambiguous evidence yields no input. See the [architecture](../architecture.md#slot-20-writer).

## Offline checks

- [Setup checks](../setup.md) passed for 44 setup and rental cases and 52 AccountGuard cases. The supplied release library lacked `guard_authorize_tap`, so the guard checks used a local build from unchanged Rust sources.
- The Produce selection `-k 'setup or preset or step1 or step2 or step3 or scenario or hajime_rpm or guarded_drag'` passed 47 cases with 361 deselected.
- Archived H.I.F., N.I.A. and Hajime RPM frames resolved the intended icon at 0.75×, 1×, 1.5× and 2×. Matching the chevron shape alone also picked up small text. Requiring a minimum stroke component size relative to frame width removed that false positive.
- Additional slot writer checks had one existing failure. The Hakusen inventory test expects four Logic memories. The current inventory also returns Sense and Anomaly on unmodified base `96a034e9`.
- All 87 policy IDs matched. No game input, deployment or score experiment.

## Next steps

AccountGuard enforcement rejects the literal `⇄` and truncated `次` labels as incompatible with setup navigation even when their boxes bind. It also reserves preset tiles for editing slot 20 and vetoes a navigation drag starting on such a tile. Both shadow dispatch and the enforced veto are tested. Preserve those refusals pending a separate Rust policy review. The Python planner does not relabel these controls.
