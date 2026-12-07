#!/usr/bin/env python3
"""Build the icon detector's dataset: P図鑑 icons (skill card, P item, P drink) wherever they appear.

Two sources, written as a YOLO dataset under data/detector/ (images/{train,val}, labels/{train,val},
data.yaml; classes 0 card, 1 item, 2 drink):

- real frames: P図鑑 shots under data/shots/, every grid tile labelled (the catalogue gives the tab's
  kind), plus the detail panel's big icon;
- synthetic frames: catalogue icons pasted onto shots that show no catalogue icons (home, お仕事, menus,
  dialogs), in three layouts: a grid on a light sheet, memory-style cards (an icon at the bottom left of a
  photo card, cut off at the bottom, with small non-catalogue icons beside it), and scattered icons.
  Icons are varied the ways the game shows them: 20-140 px, locked (dimmed under a lock), 強化なし
  (dimmed), pale (art not loaded), cut off at an edge, with a dark outline or a selection bracket.
  Small icons that are not in the catalogue (menu glyphs, rewards) go in unlabelled as distractors.

  synth.py [count]      default 6000 synthetic frames; real frames are always all included
"""
import json
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np

from gk.agent.catalogue import Catalogue
from gk.agent.vision import Frame, find_tiles
from gk.agent.zukan import ICON, PANEL

DATA = ROOT / "data"
OUT = DATA / "detector"
SHOTS = DATA / "shots"
CLASSES = ["card", "item", "drink"]
W, H = 540, 960
HELD_OUT = {"mem", "cur"}  # the evaluation screens: never trained on
# Shots with no catalogue icon in them: safe backgrounds (their own icons are negatives).
BACKGROUNDS = ["194908", "black", "esc1", "fee", "h", "home", "home2", "home3", "home_menu", "nowayhome",
               "restored", "missions", "m_claim", "nav1", "tabs_home", "after_agent", "work1", "work2", "work3",
               "work4", "work5", "work6", "work7", "work8", "work9", "work10", "work11", "work12", "work13",
               "work14", "work15", "work16", "work17", "work18", "work19", "work20", "work21", "work"]
LOCK = cv2.imread(str(ROOT / "server/gk/agent/refs/tile/lock.png"))


def load_icons() -> list[tuple[int, np.ndarray]]:
    data = json.loads((DATA / "zukan" / "zukan.json").read_text())["kinds"]
    out = []
    for cls, kind in enumerate(CLASSES):
        for e in data[kind]:
            img = cv2.imread(str(DATA / "zukan" / e["icon"]))
            if img is not None:
                out.append((cls, img))
    return out


def distractors(backgrounds: list[np.ndarray]) -> list[np.ndarray]:
    """Small square crops of non-catalogue icons: the menu glyphs on nav1/tabs_home, お仕事 rewards."""
    out = []
    for name in ("nav1", "tabs_home"):
        f = cv2.imread(str(SHOTS / f"{name}.png"))
        if f is None:
            continue
        for y in range(120, 560, 90):
            for x in range(20, 520, 95):
                out.append(f[y:y + 70, x:x + 70])
    for name in ("work10", "work21"):
        f = cv2.imread(str(SHOTS / f"{name}.png"))
        if f is not None:
            out += [f[575:641, 72:136], f[575:641, 143:208], f[575:641, 332:396], f[575:641, 403:468]]
    return [d for d in out if d.size]


def rounded_mask(s: int, r: float) -> np.ndarray:
    m = np.zeros((s, s), np.uint8)
    rr = max(1, int(r * s))
    cv2.rectangle(m, (rr, 0), (s - rr, s), 255, -1)
    cv2.rectangle(m, (0, rr), (s, s - rr), 255, -1)
    for cx, cy in ((rr, rr), (s - rr - 1, rr), (rr, s - rr - 1), (s - rr - 1, s - rr - 1)):
        cv2.circle(m, (cx, cy), rr, 255, -1)
    return m


def vary(icon: np.ndarray, s: int, rng: random.Random) -> np.ndarray:
    """The icon at s x s, as the game might show it."""
    img = cv2.resize(icon, (s, s), interpolation=cv2.INTER_AREA if s < icon.shape[0] else cv2.INTER_LINEAR)
    img = img.astype(np.float32)
    r = rng.random()
    if r < 0.2:  # locked: dimmed under a white lock
        img *= rng.uniform(0.45, 0.65)
        ls = max(6, int(s * rng.uniform(0.38, 0.48)))
        lock = cv2.resize(LOCK, (ls, ls)).astype(np.float32)
        white = (lock.min(2) > 200)[..., None]
        y0 = x0 = (s - ls) // 2
        patch = img[y0:y0 + ls, x0:x0 + ls]
        img[y0:y0 + ls, x0:x0 + ls] = np.where(white, 245.0, patch)
    elif r < 0.3:  # 強化なし and similar dark overlays
        img *= rng.uniform(0.4, 0.6)
        y0, h = int(s * 0.42), max(2, s // 8)  # a white label across the middle, like 強化なし
        img[y0:y0 + h, s // 6:s - s // 6] = np.where(rng.random() < 0.5, 235.0, img[y0:y0 + h, s // 6:s - s // 6] * 1.6)
    elif r < 0.42:  # art not loaded yet: washed out
        a = rng.uniform(0.3, 0.75)
        img = img * (1 - a) + 255 * a
    img *= rng.uniform(0.85, 1.12)
    img = np.clip(img, 0, 255).astype(np.uint8)
    if rng.random() < 0.3:
        img = cv2.GaussianBlur(img, (3, 3), 0)
    return img


def paste(canvas: np.ndarray, img: np.ndarray, x: int, y: int, mask: np.ndarray | None = None) -> None:
    h, w = img.shape[:2]
    ch, cw = canvas.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(cw, x + w), min(ch, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    src = img[y0 - y:y1 - y, x0 - x:x1 - x]
    if mask is None:
        canvas[y0:y1, x0:x1] = src
    else:
        m = (mask[y0 - y:y1 - y, x0 - x:x1 - x] > 0)[..., None]
        canvas[y0:y1, x0:x1] = np.where(m, src, canvas[y0:y1, x0:x1])


def bracket(canvas: np.ndarray, x: int, y: int, s: int) -> None:
    m, L, t = max(3, s // 14), max(6, s // 4), max(2, s // 28)
    c = (60, 150, 250)
    for px, py, dx, dy in ((x - m, y - m, 1, 1), (x + s + m, y - m, -1, 1), (x - m, y + s + m, 1, -1),
                           (x + s + m, y + s + m, -1, -1)):
        cv2.line(canvas, (px, py), (px + dx * L, py), c, t)
        cv2.line(canvas, (px, py), (px, py + dy * L), c, t)


class Synth:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.icons = load_icons()
        self.bgs = [cv2.imread(str(SHOTS / f"{n}.png")) for n in BACKGROUNDS]
        self.bgs = [b for b in self.bgs if b is not None and b.shape[:2] == (H, W)]
        self.distract = distractors(self.bgs)

    def icon(self, s: int) -> tuple[int, np.ndarray]:
        r = self.rng.random()
        pool = [i for i in self.icons if i[0] == (0 if r < 0.6 else 1 if r < 0.9 else 2)]
        cls, img = self.rng.choice(pool)
        return cls, vary(img, s, self.rng)

    def background(self) -> np.ndarray:
        bg = self.rng.choice(self.bgs).copy()
        if self.rng.random() < 0.3:
            bg = cv2.flip(bg, 1)
        return bg

    def photo(self, w: int, h: int) -> np.ndarray:
        src = self.rng.choice(self.bgs)
        x, y = self.rng.randrange(0, W - w), self.rng.randrange(0, H - h)
        crop = src[y:y + h, x:x + w].copy()
        return cv2.GaussianBlur(crop, (5, 5), 0) if self.rng.random() < 0.5 else crop

    def grid(self, canvas: np.ndarray, labels: list) -> None:
        s = self.rng.randint(56, 130)
        gap = int(s * self.rng.uniform(0.06, 0.25))
        cols = max(2, min(6, (W - 30) // (s + gap)))
        x0 = (W - cols * (s + gap) + gap) // 2
        y0 = self.rng.randint(-s // 2, H // 3)
        rows = self.rng.randint(2, 6)
        sheet = (self.rng.randint(235, 252),) * 3
        cv2.rectangle(canvas, (x0 - gap, max(0, y0 - gap)), (x0 + cols * (s + gap), min(H, y0 + rows * (s + gap))), sheet, -1)
        mask = rounded_mask(s, self.rng.uniform(0.05, 0.12))
        sel = (self.rng.randrange(rows), self.rng.randrange(cols)) if self.rng.random() < 0.5 else None
        for r in range(rows):
            for c in range(cols):
                if self.rng.random() < 0.05:
                    continue
                x, y = x0 + c * (s + gap), y0 + r * (s + gap)
                cls, img = self.icon(s)
                paste(canvas, img, x, y, mask)
                if sel == (r, c):
                    bracket(canvas, x, y, s)
                self.label(labels, cls, x, y, s, s)

    def memory(self, canvas: np.ndarray, labels: list) -> None:
        cw = self.rng.randint(140, 260)
        ch = int(cw * self.rng.uniform(0.5, 0.65))
        cols = max(1, (W - 20) // (cw + 10))
        y = self.rng.randint(0, H - 2 * ch)
        for row in range(self.rng.randint(1, 4)):
            for c in range(cols):
                x, yy = 15 + c * (cw + 10), y + row * (ch + 10)
                if yy + ch > H:
                    break
                card = self.photo(cw, ch)
                slate = (90, 70, 60)
                cv2.rectangle(card, (0, 0), (cw - 1, ch - 1), slate, 2)
                s = int(ch * self.rng.uniform(0.55, 0.75))
                cls, img = self.icon(s)
                cut = int(s * self.rng.uniform(0.0, 0.25))  # the card's bottom edge hides the icon's foot
                ix, iy = 3, ch - (s - cut) - 2
                vis = img[:s - cut]
                mask = rounded_mask(s, 0.12)[:s - cut]
                paste(card, vis, ix, iy, mask)
                cv2.rectangle(card, (ix, iy), (ix + s, ch - 1), slate, 2)
                k = int(s * 0.38)
                for j in range(self.rng.randint(0, 4)):
                    if self.distract:
                        d = cv2.resize(self.rng.choice(self.distract), (k, k))
                        paste(card, d, ix + s + 4 + j * (k + 3), ch - k - 4)
                paste(canvas, card, x, yy)
                if self.rng.random() < 0.15:
                    bracket(canvas, x, yy, min(cw, ch))
                self.label(labels, cls, x + ix, yy + iy, s, s - cut)

    def scatter(self, canvas: np.ndarray, labels: list) -> None:
        for _ in range(self.rng.randint(2, 10)):
            s = int(np.exp(self.rng.uniform(np.log(20), np.log(140))))
            x, y = self.rng.randint(-s // 4, W - s * 3 // 4), self.rng.randint(-s // 4, H - s * 3 // 4)
            if any(abs(x - l[1]) < s and abs(y - l[2]) < s for l in labels):
                continue
            cls, img = self.icon(s)
            mask = rounded_mask(s, self.rng.uniform(0.0, 0.15))
            if self.rng.random() < 0.3:
                cv2.rectangle(img, (0, 0), (s - 1, s - 1), (90, 70, 60), max(1, s // 40))
            paste(canvas, img, x, y, mask)
            self.label(labels, cls, x, y, s, s)
        for _ in range(self.rng.randint(0, 6)):
            if self.distract:
                k = self.rng.randint(18, 70)
                d = cv2.resize(self.rng.choice(self.distract), (k, k))
                paste(canvas, d, self.rng.randint(0, W - k), self.rng.randint(0, H - k))

    @staticmethod
    def label(labels: list, cls: int, x: int, y: int, w: int, h: int) -> None:
        x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
        if (x1 - x0) * (y1 - y0) >= 0.5 * w * h and min(x1 - x0, y1 - y0) >= 8:
            labels.append((cls, x0, y0, x1 - x0, y1 - y0))

    def frame(self) -> tuple[np.ndarray, list]:
        canvas, labels = self.background(), []
        r = self.rng.random()
        (self.grid if r < 0.35 else self.memory if r < 0.7 else self.scatter)(canvas, labels)
        if self.rng.random() < 0.3:
            self.scatter(canvas, labels)
        if self.rng.random() < 0.3:
            ok, enc = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, self.rng.randint(55, 90)])
            canvas = cv2.imdecode(enc, cv2.IMREAD_COLOR)
        return canvas, labels


def real_frames() -> list[tuple[str, np.ndarray, list]]:
    """P図鑑 shots labelled by the grid finder: every tile in the grid, the frames the game really draws.

    The catalogue gives the tab's kind (the kind most tiles in the frame match). Every tile is labelled
    with it, matched or not: locked tiles often fail to match, and leaving them out taught the model they
    were background. Tiles partly under the panel or the pills are labelled by the part in view; empty
    cells at the list's end (plain sheet) are not labelled."""
    cat = Catalogue()
    cat.refresh()
    out = []
    top, bottom = PANEL[1] + PANEL[3] + 30, 720  # the grid is visible between the panel and the pills
    for p in sorted(SHOTS.glob("*.png")):
        if p.stem in HELD_OUT or p.stem in BACKGROUNDS:
            continue
        f = cv2.imread(str(p))
        if f is None or f.shape[:2] != (H, W):
            continue
        tiles = [t.box for t in find_tiles(Frame(f))]
        if len({x for x, _, _, _ in tiles}) < 3:  # the grid finder missed columns: its labels would be wrong
            continue
        kinds = [m[0]["kind"] for x, y, w, h in tiles if (m := cat.match(f[y:y + h, x:x + w]))]
        if len(kinds) < 2:
            continue
        cls = CLASSES.index(max(set(kinds), key=kinds.count))
        labels = []
        for x, y, w, h in tiles:
            y0, y1 = max(y, top), min(y + h, bottom)
            if y1 - y0 < 0.4 * h or f[y0:y1, x:x + w].std() < 12:
                continue
            labels.append((cls, x, y0, w, y1 - y0))
        ix, iy, iw, ih = ICON
        box = (PANEL[0] + ix, PANEL[1] + iy, iw, ih)
        labels.append((cls, *box))
        out.append((p.stem, f, labels))
    return out


def write(split: str, name: str, img: np.ndarray, labels: list) -> None:
    cv2.imwrite(str(OUT / "images" / split / f"{name}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    lines = [f"{c} {(x + w / 2) / W:.5f} {(y + h / 2) / H:.5f} {w / W:.5f} {h / H:.5f}" for c, x, y, w, h in labels]
    (OUT / "labels" / split / f"{name}.txt").write_text("\n".join(lines))


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6000
    shutil.rmtree(OUT, ignore_errors=True)
    for d in ("images", "labels"):
        for s in ("train", "val"):
            (OUT / d / s).mkdir(parents=True)
    real = real_frames()
    for i, (stem, f, labels) in enumerate(real):
        write("val" if i % 5 == 0 else "train", f"real-{stem}", f, labels)
    synth = Synth(1)
    for i in range(n):
        img, labels = synth.frame()
        write("val" if i % 20 == 0 else "train", f"syn-{i:05d}", img, labels)
    (OUT / "data.yaml").write_text(f"path: .\ntrain: images/train\nval: images/val\nnames: {dict(enumerate(CLASSES))}\n")
    print(f"{len(real)} real frames, {n} synthetic, in {OUT}")


if __name__ == "__main__":
    main()
