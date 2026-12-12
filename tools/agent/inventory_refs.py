#!/usr/bin/env python3
"""Reference crops for the inventory scrape's memory rank badge and padlock (docs/architecture.md, Inventory scrape).

The scrape keeps every memory's rank badge (list tile, top left) and padlock (memory page, top right) under
`$GK_DATA/inventory/crops/memory-<idx>-{rank,lock}.png` and labels them against
`server/gk/agent/refs/inventory/{rank,lock}-<label>[_n].png`. This builds and applies those refs:

  inventory_refs.py sheet rank|lock        cluster the crops; write crops/<kind>-sheet.png (one row per cluster,
                                           numbered) and crops/<kind>-clusters.json
  inventory_refs.py label rank|lock N=LABEL ...   save up to 3 crops of cluster N as refs labelled LABEL
                                           (rank labels: S, Sp for S+, SS, SSp, SSS, SSSp, A, Ap …; lock: open, closed)
  inventory_refs.py recrop                 rewrite the rank crops from raw/memories/<n>-page.jpg (else -stage.jpg)
  inventory_refs.py reparse                rebuild every memories.json record from the kept reads
                                           (raw/memories/<n>.json, <n>-stage.jpg, crops/), keeping the badge
                                           numbers and customisations read live; for parser fixes, no game needed
  inventory_refs.py set rank|lock FILE      take this run's ranks / padlocks from a hand-checked list (FILE: one
                                           label per list position, whitespace separated; rank labels as above,
                                           lock: open / closed); recorded as ocr.<kind>_source "labelled"
  inventory_refs.py apply                  re-label memories.json's rank / locked from the crops and the refs

Run with GK_DATA set and the repo's server on PYTHONPATH (server/.venv/bin/python does both from the repo).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np

from gk.agent import inventory as inv
from gk.config import Config

CROPS = Config().data / "inventory" / "crops"


def crops(kind: str) -> list[tuple[int, np.ndarray]]:
    out = []
    for p in sorted(CROPS.glob(f"memory-*-{kind}.png")):
        out.append((int(p.stem.split("-")[1]), cv2.imread(str(p))))
    return out


def sheet(kind: str, bar: float = 0.85) -> None:
    clusters: list[list[tuple[int, np.ndarray]]] = []
    for idx, img in crops(kind):
        best = max(((inv.crop_similarity(img, c[0][1], kind), c) for c in clusters), key=lambda t: t[0], default=(0, None))
        if best[1] is not None and best[0] >= bar:
            best[1].append((idx, img))
        else:
            clusters.append([(idx, img)])
    clusters.sort(key=len, reverse=True)
    rows = []
    for n, c in enumerate(clusters):
        tiles = [cv2.resize(img, None, fx=3, fy=3) for _, img in c[:12]]
        h, w = tiles[0].shape[:2]
        row = np.full((h, w * 13, 3), 255, np.uint8)
        cv2.putText(row, f"{n}:{len(c)}", (4, h // 2 + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
        for k, t in enumerate(tiles):
            row[:, w * (k + 1):w * (k + 2)] = t
        rows.append(row)
    cv2.imwrite(str(CROPS / f"{kind}-sheet.png"), np.vstack(rows))
    (CROPS / f"{kind}-clusters.json").write_text(json.dumps([[i for i, _ in c] for c in clusters]))
    print(f"{len(clusters)} clusters → {CROPS / f'{kind}-sheet.png'}")


def label(kind: str, pairs: list[str]) -> None:
    clusters = json.loads((CROPS / f"{kind}-clusters.json").read_text())
    inv.REFS.mkdir(parents=True, exist_ok=True)
    for pair in pairs:
        n, lab = pair.split("=", 1)
        for k, idx in enumerate(clusters[int(n)][:3]):
            img = cv2.imread(str(CROPS / f"memory-{idx:03d}-{kind}.png"))
            cv2.imwrite(str(inv.REFS / f"{kind}-{lab}_{k}.png"), img)
        print(f"cluster {n} → {kind}-{lab}")


def apply() -> None:
    path = Config().data / "inventory" / "memories.json"
    data = json.loads(path.read_text())
    for m in data["memories"]:
        for kind in ("rank", "lock"):
            p = CROPS / f"memory-{m['idx']:03d}-{kind}.png"
            if not p.exists():
                continue
            lab, score = inv.classify_crop(cv2.imread(str(p)), kind)
            m["ocr"][f"{kind}_score"] = score
            if kind == "rank":
                m["rank"] = inv.rank_label(lab)
            else:
                m["locked"] = None if lab is None else lab == "closed"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print("ranks:", {r: sum(1 for m in data["memories"] if m["rank"] == r) for r in
                     sorted({m["rank"] for m in data["memories"]}, key=str)},
          "locked:", {v: sum(1 for m in data["memories"] if m["locked"] == v) for v in (True, False, None)})


def recrop() -> None:
    x, y, w, h = inv.RANK_BOX
    raw = Config().data / "inventory" / "raw" / "memories"
    n = 0
    for p in sorted(raw.glob("*.json")):
        if not p.stem.isdigit():
            continue
        idx = int(p.stem)
        src = next((q for q in (raw / f"{idx:03d}-page.jpg", raw / f"{idx:03d}-stage.jpg") if q.exists()), None)
        if src:
            cv2.imwrite(str(CROPS / f"memory-{idx:03d}-rank.png"), cv2.imread(str(src))[y:y + h, x:x + w])
            n += 1
    print(f"{n} rank crops rewritten")


def reparse() -> None:
    path = Config().data / "inventory" / "memories.json"
    data = json.loads(path.read_text())
    raw = Config().data / "inventory" / "raw" / "memories"
    out = []
    for old in data["memories"]:
        n = old["idx"]
        reads = json.loads((raw / f"{n:03d}.json").read_text())
        (p1, p2), (s1, s2) = reads["produce"], reads["stage"]
        jpg = raw / f"{n:03d}-stage.jpg"
        frame = cv2.imread(str(jpg)) if jpg.exists() else None
        stage_ok = bool(s1.get("elements"))
        badges = {tuple(c["slot"]): c.get("custom") for c in old["ocr"]["stage"].get("cards") or []
                  if c.get("custom")}
        crop = lambda kind: cv2.imread(str(CROPS / f"memory-{n:03d}-{kind}.png"))
        rec = inv.memory_record(n, p1, p2, s1, s2, frame, stage_ok, badges, crop("rank"), crop("lock"))
        for c_new in rec["cards"] or []:  # customisations read off card pages live (inventory-customs)
            prev = next((c for c in old["cards"] or [] if c.get("id") == c_new.get("id")
                         and isinstance(c.get("custom"), dict)), None)
            if prev and not c_new.get("produce"):
                c_new["custom"] = prev["custom"]
        out.append(rec)
    data["memories"] = out
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print(f"{len(out)} memories reparsed")


def set_labels(kind: str, file: str) -> None:
    path = Config().data / "inventory" / "memories.json"
    data = json.loads(path.read_text())
    labels = Path(file).read_text().split()
    if len(labels) != len(data["memories"]):
        sys.exit(f"{len(labels)} labels for {len(data['memories'])} memories")
    for m, lab in zip(sorted(data["memories"], key=lambda m: m["idx"]), labels):
        if kind == "rank":
            m["rank"] = inv.rank_label(lab)
        else:
            m["locked"] = lab == "closed"
        m["ocr"][f"{kind}_source"] = "labelled"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print(f"{len(labels)} {kind} labels set")


cmd = sys.argv[1]
if cmd == "sheet":
    sheet(sys.argv[2])
elif cmd == "label":
    label(sys.argv[2], sys.argv[3:])
elif cmd == "recrop":
    recrop()
elif cmd == "reparse":
    reparse()
elif cmd == "set":
    set_labels(sys.argv[2], sys.argv[3])
elif cmd == "apply":
    apply()
else:
    sys.exit(__doc__)
