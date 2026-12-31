# Wave 76C — Idol carousel yen OCR

## Goal

Restore guarded navigation after the step 24 stop in run `20261231-211025`. The last two decisions were `prev_idol` and `wait_idol`. Evidence event 114 (`scene-027.jpg`) shows several portraits whose star and clover badges merged into `￥380.F3.080`. Rust read the prefix as a price because the letters and dots ruled out its ordinary badge format.

## Commit SHA

The introducing commit is `Fix idol carousel yen OCR in ProduceGuard`. Resolve its SHA with `git log -1 --format=%H --diff-filter=A -- docs/waves/wave-76c.md`.

## Changes

The desktop guard requires the exact first-step title, a single passive text strip between 特訓段階 and 次へ, and no dialog, other currency or purchase cues. The strip must be wider than 次へ and overlap it horizontally. It converts the separators to the existing colon format, preserving the yen prefix. Rust must independently accept the result or the original evidence stays in force. The same adapter feeds screen inspection and both tap guards.

Replaying a clean `￥380` in that same box exposed a second problem. Rust's badge exemption accepted plain yen amounts based on position alone. The Python adapter now withholds the position of bare yen labels from that exemption while preserving their text. The existing compact portrait icon cases still pass. No Rust change, new input path or account permission was needed.

## Offline verification

The [76c fixture](../../server/tests/agent/fixtures/pauses/scenes.json) reproduces every parsed element from event 114. Both the archive and the later paused read classified as `setup_wizard` / `step1_idol` and allowed `前のアイドル` and `次へ` in offline checks. Of the nine archived scenes with the exact step title, only event 114 changed danger categories compared with the raw Rust guard. Negative controls include clean yen and 円 prices, other price fragments, a second price, dialog overlays, shop and jewel cues, changed element types, missing anchors, a misplaced row and incomplete or conflicting scene metadata.

Run the [Produce account guard tests](../setup.md#7-check-it-works) and the Wave 75A OCR noise suite. The guard suites passed 161 tests and the OCR noise suite passed 595. All 87 policy IDs matched.

## Next steps

Integrate after review. Any new badge shape requires separate offline evidence. This change was tested without live input or a service restart.
