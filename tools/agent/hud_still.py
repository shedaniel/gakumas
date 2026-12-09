#!/usr/bin/env python3
"""Do the battle HUD regions ever hold still while the game waits for a play? (docs/display.md)

  python3 tools/agent/hud_still.py capture DIR SECONDS     # save /api/frame.jpg at 10 Hz (read-only)
  python3 tools/agent/hud_still.py check DIR --since 02:58 # per region, over the 1.5 s before each play's step

`check` takes the 「T… hp」 step lines from the gk-actions journal (the search runs then, so the game is waiting)
and prints, per HUD region the road reads use, the largest grey-level change between consecutive distinct
images: its minimum, median and how many pairs stayed within JPEG noise (≤ 8).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import time
import urllib.request
from collections import defaultdict
from datetime import datetime

REGIONS = {"turn": (18, 42, 50, 50), "mult": (84, 38, 90, 52), "score": (160, 96, 380, 30),
           "hp": (425, 155, 55, 35), "hand": (0, 818, 540, 36), "skip": (468, 586, 60, 26)}


def capture(out: str, seconds: float, url: str) -> None:
    os.makedirs(out, exist_ok=True)
    end = time.time() + seconds
    while time.time() < end:
        t = time.time()
        try:
            data = urllib.request.urlopen(url, timeout=2).read()
            with open(f"{out}/{t:.3f}.jpg", "wb") as f:
                f.write(data)
        except OSError:
            pass
        time.sleep(max(0.0, 0.1 - (time.time() - t)))


def check(d: str, since: str) -> None:
    import cv2
    import numpy as np

    log = subprocess.run(["journalctl", "--user", "-u", "gk-actions", "--since", since, "-o", "cat", "--no-pager"],
                         capture_output=True, text=True, timeout=120).stdout.splitlines()
    plays = [datetime.strptime(" ".join(x.split()[:2]), "%Y-%m-%d %H:%M:%S,%f").timestamp()
             for x in log if ": T" in x and " hp " in x and "road" in x]
    files = sorted(os.listdir(d))
    stamps = [float(f[:-4]) for f in files]
    got = defaultdict(list)
    for t in plays:
        prev = last = None
        for f, x in zip(files, stamps):
            if not t - 1.6 <= x <= t - 0.1:
                continue
            data = open(os.path.join(d, f), "rb").read()
            if data == last:
                continue
            last = data
            im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE).astype(int)
            if prev is not None:
                for k, (x0, y0, w, h) in REGIONS.items():
                    got[k].append(int(np.abs(im[y0:y0 + h, x0:x0 + w] - prev[y0:y0 + h, x0:x0 + w]).max()))
            prev = im
    print(f"{len(plays)} plays")
    for k, v in got.items():
        v.sort()
        print(f"{k:6} pairs {len(v):4d}  min {v[0]:3d}  median {v[len(v) // 2]:3d}  still {sum(x <= 8 for x in v)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("dir")
    c.add_argument("seconds", type=float)
    c.add_argument("--url", default="http://127.0.0.1:7000/api/frame.jpg")
    k = sub.add_parser("check")
    k.add_argument("dir")
    k.add_argument("--since", required=True)
    a = ap.parse_args()
    capture(a.dir, a.seconds, a.url) if a.cmd == "capture" else check(a.dir, a.since)


if __name__ == "__main__":
    main()
