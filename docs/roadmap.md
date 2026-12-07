# Roadmap: the layers above the game host

M0 and M1 are done. The game runs, streams to the console, and takes input. This file plans M2 to M5. Each milestone ends with something usable on its own.

Each new layer is its own process and systemd user unit. It connects to the gateway bus as `/ws/bus?role=<name>`, like the game host. The gateway already routes `input` from any layer to the game host and gates `role=agent` input behind the console's agent switch.

```
            game host ──raw frames──► perception ──screen──► agent ──input──► game host
                │                         │                    │
                └──raw frames──► recorder ◄──input, screen─────┘
                                     │
                                  data/ ──► labeller (console page) ──► recogniser tests, CNN training
```

## Starting point

- The account is live and mid-game (PLv59, home screen). It holds paid currency, so the agent must never spend it (see Guardrails).
- The box has 12 cores, 23 GB RAM, an Iris Xe and no discrete GPU. Models stay small and train on the CPU.
- The disk has about 26 GB free. Recording must sample frames, not keep video.

## Frames for machines

Perception grabs the game window straight from X with `XGetImage`, about 28 ms per frame, lossless. That was simpler than a raw stream through the game host, and the box has one display. The recorder can do the same. Frame and input times are both wall-clock on this box, so an input can still be paired with the frame the player saw.

## M2: recorder and labeller

**Recorder** (`gk-recorder`, role `recorder`). It records play sessions into data/sessions, one folder per session.

- `events.jsonl` holds every input (human or agent) and every screen event, with times.
- `frames/<ts>.webp` holds sampled frames, WebP quality 90, about 60 KB each.
- A frame is kept when it differs from the last kept one (perceptual hash distance over a threshold), at most 2 per second.
- Every tap also keeps the frame shown 150 ms before it. That is the frame the player was reacting to.
- Expected size is 100–200 MB per hour of play. The recorder stops and warns below 5 GB free disk.
- Recording is on by default while a human plays. A console switch turns it off.

**Labeller** (a console page). It turns sessions into a labelled set.

- Frames are grouped by perceptual hash, so one click labels a whole group.
- A label is a screen name such as home, produce lesson, card choice, exam, dialogue, loading or popup. The list lives in data/screens.json, and the page can add names.
- On a screen, boxes can be drawn and named, such as a button, a number or a card slot. These become the recogniser's anchors and fields.
- Done when there are at least 20 labelled frames per screen for the screens the first agent needs.

## M3: recogniser and rule agent

Started before M2, at the user's request, with the daily chores. The generic recogniser runs now, and the chores are procedures started from the console's Actions tab. An autonomous agent comes later. [architecture.md](architecture.md) describes how. Screen-specific anchors below remain the plan for screens the generic cues miss.

**Perception** (`gk-perception`, role `perception`). It reads raw frames at 5 fps and publishes a `screen` message whenever the screen or a field changes.

- `{"screen": "produce.lesson", "confidence": 0.98, "fields": {"stamina": 32, "turnsLeft": 4}, "ts": ...}`
- Screens are recognised by anchors. An anchor is a reference crop at a fixed place, matched with normalised cross-correlation (OpenCV). The labeller draws them.
- Numbers are read by matching the game font's digits, cut from recordings. This is faster and more exact than general OCR for this fixed font.
- Cards and items are matched against an icon library collected from recordings.
- The labelled set is its test suite. An eval script in tools/perception reports accuracy per screen. A change to anchors must not lower it.

**Agent** (later, role `agent`). It will act on `scene` messages by itself, choosing procedures and taps.

- A task is a state machine over screens. Each step names a target (a labelled box), taps it, and waits for the expected next screen.
- No change within a timeout means retry once, then press back, then stop and notify the console.
- Human input pauses the agent for 30 s. The console's agent switch stops it at once.
- The console gets an Agent page with the current task, step, screen and the last decisions.

First tasks, easiest first:

1. Daily collection (presents, mission rewards, 活動費, お仕事 dispatch). Fixed paths, good for proving the act-verify loop.
2. Skip through dialogue and loading screens.
3. A full produce run with a rule card policy. Each turn scores the cards in hand from the visible parameters, stamina and turns left. This is the real decision problem in the game.
4. Contest runs.

## M4: CNN recogniser

A small image classifier (MobileNetV3-small sized) learns the screen from the labelled frames. It runs next to the rules in shadow mode.

- Trained with PyTorch on the CPU, run through ONNX Runtime, under 10 ms per frame.
- Every disagreement with the rules goes into a review queue on the labeller page. Each review grows the labelled set.
- It replaces the rules for a screen once it beats them on that screen's test set. Anchors stay for fields and for verification.

## M5: learned policy

The policy replaces the rule card choice in produce runs, the one place where choices decide the outcome.

- State is the parameters, stamina, turn, hand and deck as perception reads them. The action is the chosen card or skip.
- Step one is behaviour cloning from recorded human choices.
- Step two weights choices by the run's final result, then plays against the rule policy on live runs.
- Live runs are slow and use stamina. A produce simulator built from game data would allow far more training. Worth researching before M5 starts.

## Guardrails

These hold for every agent version.

- Never confirm a purchase, a gacha pull or any screen that spends jewels. The agent stops on these screens, and data/screens.json marks them `forbidden`.
- Stop after three failed recoveries in a row, and show why on the console.
- Every agent tap is logged with the screen it was made on, so a bad run can be replayed from the recording.

## Next steps

1. Run the rewritten `work` procedure on the next finished お仕事 (both were sent out again by hand at 23:55 on 2026-12-07, for 4 h) and fix what it trips on.
2. The safety layer. Forbidden screens and buttons (purchase, gacha pull, jewel use) fail any procedure, whatever it was asked to do.
3. `gk-recorder` with sessions under data/sessions, then the labeller as a tab under the live view.
4. More chores: login bonus popups, the event and contest screens, each from recognised elements.
5. Retrain the icon detector on the corrected dataset (every grid tile labelled), with memory-ability icons from a second memories page as distractors (`mem.png` stays the test frame). About 25 Colab units for 20 epochs (`tools/detector/train.ipynb`).
