#!/usr/bin/env python3
"""Score the icon detector: precision and recall at IoU 0.5 on the hand-labelled frames in
eval-labels.json (screens never trained on) and on the real P図鑑 frames of the dataset's val split, then
name what it found on the hand-labelled frames with the catalogue. Writes boxed copies to
data/detector/eval/.

  eval.py [model.xml]      default: data/models/icons/model.xml
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2

from gk.agent.catalogue import Catalogue
from gk.agent.detector import MODEL, Detector

DATA = ROOT / "data"
OUT = DATA / "detector" / "eval"
W, H = 540, 960


def iou(a, b) -> float:
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    i = ix * iy
    return i / (a[2] * a[3] + b[2] * b[3] - i)


def score(found, truth) -> tuple[int, int, int]:
    used, tp = set(), 0
    for _, box, _ in sorted(found, key=lambda f: -f[2]):
        j = next((j for j, t in enumerate(truth) if j not in used and iou(box, t[:4]) >= 0.5), None)
        if j is not None:
            used.add(j)
            tp += 1
    return tp, len(found) - tp, len(truth) - tp


def main() -> None:
    det = Detector(Path(sys.argv[1]) if len(sys.argv) > 1 else MODEL)
    if not det:
        sys.exit("no model")
    cat = Catalogue()
    cat.refresh()
    OUT.mkdir(parents=True, exist_ok=True)
    frames = {k: (cv2.imread(str(DATA / "shots" / f"{k}.png")), v)
              for k, v in json.loads((Path(__file__).with_name("eval-labels.json")).read_text()).items() if k != "_"}
    for lab in sorted((DATA / "detector" / "labels" / "val").glob("real-*.txt")):
        truth = []
        for line in lab.read_text().split("\n"):
            if line:
                c, x, y, w, h = map(float, line.split())
                truth.append([(x - w / 2) * W, (y - h / 2) * H, w * W, h * H, int(c)])
        frames[lab.stem] = (cv2.imread(str(lab.parent.parent.parent / "images" / "val" / f"{lab.stem}.jpg")), truth)
    total = [0, 0, 0]
    for name, (img, truth) in frames.items():
        found = det(img)
        tp, fp, fn = score(found, truth)
        total = [a + b for a, b in zip(total, (tp, fp, fn))]
        print(f"{name:24} found {len(found):3}  tp {tp:3}  fp {fp:3}  fn {fn:3}")
        boxed = img.copy()
        for t in truth:
            x, y, w, h = map(int, t[:4])
            cv2.rectangle(boxed, (x, y), (x + w, y + h), (0, 200, 0), 1)
        for kind, (x, y, w, h), conf in found:
            cv2.rectangle(boxed, (x, y), (x + w, y + h), (0, 0, 255), 2)
            if not name.startswith("real-"):
                m = cat.match(img[y:y + w, x:x + w], min(1.0, h / w), least=0.45 if kind == "card" else 0.55)
                print(f"    {kind:5} {conf:.2f} ({x},{y},{w},{h}) {m[0]['name'] + f' {m[1]:.2f}' if m else '?'}")
        cv2.imwrite(str(OUT / f"{name}.png"), boxed)
    tp, fp, fn = total
    print(f"precision {tp / max(1, tp + fp):.3f}  recall {tp / max(1, tp + fn):.3f}  ({tp} tp, {fp} fp, {fn} fn)")


main()
