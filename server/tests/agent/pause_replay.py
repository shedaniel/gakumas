"""Offline perception replays. Boxes are recorded normalized xywh, never input targets."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from random import Random

from gk.agent.scene import View

FIXTURES = Path(__file__).with_name("fixtures") / "pauses"
_SCENES = json.loads((FIXTURES / "scenes.json").read_text(encoding="utf-8"))
PREFIXES = ("č", "ß", "☃", "県", "嬰", "息」")
SUFFIXES = (" +", "……", "·", " ?")
SWAPS = str.maketrans("減减審审アァ準准", "减減审審ァア准準")


def pause(number: int | str, *, ts: float = 1.0) -> View:
    """Parse a fresh copy of the saved elements without any run or account metadata."""
    return View.parse({"ts": ts, "elements": _SCENES[str(number)]})


@dataclass(frozen=True)
class Noise:
    """Opt in by observed label. Never drop a price, control, or sole danger cue."""
    optional: tuple[str, ...] = ()
    flip: tuple[str, ...] = ()
    prefix: tuple[str, ...] = ()
    suffix: tuple[str, ...] = ()
    swap: tuple[str, ...] = ()
    dy: float = 0.02


def fuzz_scene(scene: View, rng: Random, noise: Noise = Noise()) -> View:
    """Perturb independent OCR reads, leaving the input and global RNG untouched."""
    targets = set(noise.optional + noise.flip + noise.prefix + noise.suffix + noise.swap)
    missing = targets.difference(el.text for el in scene.elements)
    if missing:
        raise ValueError(f"Noise targets absent from replay: {sorted(missing)}")
    elements = []
    for el in scene.elements:
        kind, text, box = el.kind, el.text, el.box
        if kind == "text" and text in noise.optional and rng.getrandbits(1):
            continue
        if kind in ("text", "icon"):
            if text in noise.flip and rng.getrandbits(1):
                kind = "icon" if kind == "text" else "text"
            x, y, w, h = box
            y = min(1 - h, max(0, y + rng.uniform(-noise.dy, noise.dy)))
            box = (x, y, w, h)
        if el.text in noise.swap and rng.getrandbits(1):
            text = text.translate(SWAPS)
        if el.text in noise.prefix:
            text = rng.choice(PREFIXES) + text
        if el.text in noise.suffix:
            text += rng.choice(SUFFIXES)
        elements.append(replace(el, kind=kind, text=text, box=box))
    return replace(scene, elements=elements)


def bundle_views(folder: Path) -> list[View]:
    """Read a local parked decision using the same detector format as pause()."""
    raw = json.loads((folder / "bundle.json").read_text(encoding="utf-8"))
    return [View.parse(scene) for scene in raw["views"]]
