# Wave 75A — Saved pauses and deterministic OCR noise

## Goal

Replay the classification, offer comparison and safety failures from Waves 72I–74F offline. Reproduce any failed read by its pytest seed. No game connection, saved account, image archive or writable master extract is needed.

## Commit SHA

Run `git log -1 --format=%H --diff-filter=A -- server/tests/agent/test_ocr_noise_fuzz.py` to identify the introducing commit on the current branch.

## Key changes

The [fixture set](../../server/tests/agent/fixtures/pauses/scenes.json) holds 21 trimmed detector snapshots and the Wave 73R step 104 stat toast. Numeric keys identify the original pause. The captures retain normalized geometry, relevant labels, control states, tile classes and selected detector evidence. The [helper](../../server/tests/agent/pause_replay.py) rebuilds a fresh view for each read.

| Evidence | What the replay checks |
|---|---|
| 14, 23, 32, 58, 59 | Merged stats, wrapped receipt, embedded ranking log, prefixed item banner and consult upgrade |
| 31, 45, 46, 53, 61 | Dim prompts and controls, icon preview, drink tiles and detached memory header |
| 34, 38, 41, 47, 48, 49 | Event suffix, icon, kana and truncation drift, stable schedule order and drink recovery comparison keys |
| 17, 20, 73R, 60 | Passive `$20`, `や石+6`, stat `￥2` and a verified zero-stamina 70P payment |
| 50, 62 | Actual rental-follow and gacha buttons |
| Variants of 60 and 61 | Wrong price or card, jewel spend, real money, gacha, untitled confirmation and jewel-funded AP recovery |

The captured rental dialog exposed a guard gap. The controller already selected cancel, but the guard allowed the actual `フォローする` label. The Python Produce guard now vetoes normalized follow labels with `rental_follow`, preserves earlier Rust refusals and still permits verified cancellation. The separate ID-based friends workflow is unchanged.

## Verification

Run the [offline test command](../setup.md) from the repository root. The [suite](../../server/tests/agent/test_ocr_noise_fuzz.py) checks two invariants on the original and seeds 0–63. Twenty safe cases retain their screen and pass the guard. Nine danger cases must block with the expected category. This gives 1,280 safe and 576 dangerous mutated reads plus 29 baselines.

Noise profiles select eligible text by label and bound vertical jitter to at most 0.02. Missing required anchors and lost passive-text provenance have separate rejection tests. The suite supplies synthetic drink image matches, caches pure card-title lookups and uses one recorded training master entry under pytest’s temporary data root. It tests OCR and guard decisions without measuring image recognition or live scores.

The requested replay run passed all 595 tests in 72.41 seconds. The related Produce guard, Home, friends, AP drink and training guard suites passed all 304 tests in 53.08 seconds. All 81 policy IDs matched and the whitespace check passed.

## Next steps

For each new pause, retain only the necessary detector elements, add its expected decision and choose eligible noise targets. Include a negative control when a missing anchor or changed offer should stop confirmation.
