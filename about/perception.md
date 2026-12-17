# Perception

*Back to [About overview](README.md). Technical reference: [docs/architecture.md § Perception and actions](../docs/architecture.md#perception-and-actions).*

The agent never reads game memory or intercepts network traffic. Everything it knows about the live game comes from looking at the rendered pixels—reading text, buttons, icons, badges, and battle HUD numbers directly from the screen.

## Frame grabbing & settle detection

`gk-perception` grabs lossless BGR frames straight from the Android ADB frame socket (~5 ms median) or X11 game window (~9–28 ms per grab, synchronized with `gk-gamehost`'s live `capture.region` updates so window resizes never leave stale crops). It samples every 0.10 s (`GRAB_EVERY = 0.10`), wakes immediately on `perceive` requests via an `asyncio.Event`, and triggers a scene read once the image settles and differs from the previous read—or every 15 s on a still screen so timers and red notification badges stay fresh.

Because 3D idol animations keep the background moving even when the UI is idle, settle detection uses tiered thresholds (`1.5 s` calm / `3.0 s` restless for idle background watches, tightened to `0.40 s` calm / `1.5 s` restless when an action explicitly requests `perceive`)—and in battles, where the stage and glowing HUD **never** hold still, the battle loop relies on targeted HUD reads plus two proven pixel invariants (the white `SKIP` text row and a selected card's detail-panel left margin). When a forced `perceive` sees a frame with bit-exact pixel parity and unchanged P図鑑 catalogue state, perception reuses a deep-copied cached scene (skipping OCR, YOLO detection, and tile naming while still writing any requested `produce_evidence` frame receipt). Blank/black transition frames also skip the ~380 ms local CPU YOLO pass.

## OCR & optional Mac helper

Text reading is the heaviest part of perception:

- **Engine:** PP-OCRv5 mobile via RapidOCR on OpenVINO (CPU) locally, or ONNX Runtime on an optional Apple Silicon Mac helper (`gk-ocr` on `:7001`, enabled via `GK_OCR_URL`, with optional per-session thread tuning via `GK_OCR_THREADS`).
- **Lossless BMP + HTTP Keep-Alive transport:** `Reader` sends lossless BMP frames by default (`GK_OCR_FORMAT=bmp`, ~50× faster CPU encode than PNG-c1 with 100% bit-exact OCR & cache parity; `png` is optional and lossy JPEG is rejected) over thread-local persistent HTTP/1.1 Keep-Alive connections (`GK_OCR_KEEPALIVE=60` s on `gk-ocr`), transparently reconnecting once if an idle socket drops. Callers that only need text can pass `ocr_only=True` (`/recognise?ocr_only=1`) to skip UI chrome vision on both remote and local reads.
- **Shared pixel-exact crop cache:** Because the game renders UI labels pixel-for-pixel identically, `gk-ocr` workers share one lock-protected 5,000-entry text crop cache keyed by exact pixel bytes (locking only cache metadata, never inference). A known screen reads in **~90 ms** on an M2 Pro (~0.5 s locally); an uncached screen takes ~450 ms on the Mac (1.5–4 s locally).
- **Graceful fallback:** If the Mac helper fails (after a single stale-socket retry) or takes more than 8 s, `Reader` transparently falls back to local OCR for 60 s and then probes the Mac again.
- **OCR cleanup:** `scene.py` and `effects.py` normalize common Japanese/Chinese OCR confusions (e.g., `費`/`値`/`増`/`強` simplified variants, `夕` for `タ`, dropped decimal points, stray inline icon glyphs).

## Generic UI elements, tiles & YOLO11s icons

Overlapping controls can make a card label appear under its neighbour. If the detected button boundaries cannot contain all the labels, the reader keeps the text at its original location and drops the unreliable button. This restored the correct card order in two saved Week 7 lesson frames.

Rather than hardcoding brittle per-screen templates, `vision.py` turns every frame into typed, normalized UI elements:

| Element | How it is detected |
|---|---|
| `text` / `timer` | RapidOCR lines (`timer` matches `H:MM:SS` patterns) |
| `button` | Flat-filled shapes or closed outlines around text, tagged `primary`, `secondary`, or `dim` |
| `icon` | Circular icons (Hough circles) above short labels, small non-text glyph matches in `refs/` (home, back, menu, `もっとみる`), or the 所持スキルカード grid/list toggle (`view-grid` / `view-list`) |
| `badge` | Saturated red notification dots attached to the nearest button or icon |
| `dialog` | Wide white panels under a saturated header band |
| `tile` | Square inventory/P図鑑 grid tiles, including selection-bracket detection and lock/dimmed states |

To identify skill cards, P items, and P drinks visually:

1. **Catalogue matcher (`catalogue.py`):** Matches every detected tile against ~1,460 icons scraped from the in-game P図鑑 in two stages—a fast 16×16 normalized descriptor matrix product followed by 48×48 shift-tolerant normalized correlation (~13 ms per tile, 0.99–1.00 accuracy on plain grid tiles). An orange `+` badge check distinguishes upgraded cards from their base versions.
2. **YOLO11s icon detector (`detector.py`):** For icons outside clean grids (like memory lists where 60 px card icons sit cut off over photo backgrounds), a portrait-exported OpenVINO YOLO11s model (768×448 input, ~380 ms on CPU) locates icons anywhere on screen and passes only their visible rows to the catalogue matcher. The model is trained entirely on synthetically composited frames generated from the P図鑑 catalogue (`tools/detector/synth.py`), requiring zero manual bounding-box labeling.

## Battle HUD reading

During active アイドルへの道 and Produce battles, the agent bypasses full-screen perception for speed and uses `ocr_regions` to pack targeted HUD crops into a single batched OCR call (~0.15–0.27 s over the tailnet):

- **Turns left, turn type & multiplier %, score, and all 5 rival columns** (with sanity guards rejecting extra-digit OCR spikes).
- **Dynamic 体力 (HP) and 元気 (genki) crops:** Located dynamically by the yellow-green heart and cyan shield pixels under the stamina bar, preventing single-digit shifts or stage spotlights from corrupting reads.
- **Hand labels:** Splits crowded overlapping card names using known-card prefix matching and snaps each name onto the detected label strips so taps land squarely on the intended card.
- **Pipelined popup readers:** For multi-page status lists, schedules, decks, and P-item panels, OCR of page *N* runs in parallel while the game scrolls and settles page *N + 1*.
