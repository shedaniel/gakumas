#!/usr/bin/env python3
"""Build the exam status catalogue the console shows: each status's icon and explanation.

  status_icons.py [FRAME_OR_DIR …]            fetch the wiki page (once; cached) and rebuild from it, the kept
                                              frames and any saved ones given (540x960 PNG or JPG)
  status_icons.py --watch SECONDS [FRAMES …]  first grab the live game (lossless, read only: never taps or
                                              sends input) and keep each new status list frame
  status_icons.py --refetch                   fetch the wiki page and its icons again

Text: the game's own explanation for each status, as quoted on wikiwiki's 強化/低下状態一覧 page (`PAGE`): under
each status heading the wiki gives the in-game text in a <pre> block and its small icon. One polite fetch (a
generic user agent, 0.5 s between requests) into `$GK_DATA/status/web/`, reused until --refetch.

Icons: the wiki's are ~40 px on an opaque grey square, so the battle's status list popup (a tap on any status
icon in the left column; the road agent opens it at every turn start) is the better source: it draws them
~46 px on white. Each icon in the popup's icon column is cropped to its convex hull (soft edge, the popup's
light outline dropped) and named by matching it against the wiki's icons: nearest at 32 px, accepted when
close and clearly nearer than the runner-up. The cleanest crop per status wins (PNG over JPG, then the
sharpest). A status no frame showed gets the wiki icon, cleaned the same way. Crops that match nothing are
saved to `unmatched/` for a look (メタモルフォーゼ, 応援 and 発動予約 have no wiki entry). To name one, copy it to
`labels/<status name>.png`: labels match like wiki icons, and a label's status gets a catalogue entry (icon
only; the console has its own short text for those).

Writes `$GK_DATA/status/` (served by the gateway at /api/statuses and /status/icons/…):
- `status.json`: `{updated, page, statuses: {name: {text, icon, icon_from, bad}}}`; `icon_from` is `game` or `wiki`.
- `icons/<md5(name)[:10]>.png`: 96x96 RGBA, upscaled 2x (Lanczos) for retina.
- `frames/`: the popup frames --watch kept; `labels/`: hand-named crops (above); `web/`: the cached page and icons.

Nothing at runtime needs this: without it the console keeps its dots and its own short notes.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

import cv2
import numpy as np

from gk.config import Config

PAGE = "https://wikiwiki.jp/gakumas/" + urllib.parse.quote("強化/低下状態一覧", safe="")
UA = "Mozilla/5.0 (X11; Linux x86_64)"
SIZE = 96  # output canvas (px); the icon fills ~88 of it
W, H = 540, 960
POPUP_X = (270, 564)  # the status list's round × (gk.agent.road.find_round_x)
POPUP_TOP, POPUP_FOOT = 12, 548  # the list's visible band (px); icons cut by either edge are skipped
# Wiki headings → the names the game (and the console) use.
RENAME = {
    "元気/固定元気": "元気", "スコア上昇量増加": "パラメータ上昇量増加", "スコア上昇量減少": "パラメータ上昇量減少",
    "スキル使用数追加": "スキルカード使用数追加", "特定スキル使用不可": "スキルカード使用不可",
}
# Wiki sections that are not statuses.
SKIP = {"このページについて", "倍", "直接効果", "減少するバフの仕組み"}
# 低下状態 (debuffs): the console draws their name in red.
BAD = {"体力回復無効", "消費体力増加", "消費体力追加", "不調", "緊張", "弱気", "不安", "スランプ", "気まぐれ",
       "元気増加無効", "手札減少", "スキルカード使用不可", "パラメータ上昇量減少"}
MATCH_MAX = 0.16  # mean abs difference (0–1) at 32 px for a crop to take a wiki icon's name
MATCH_MARGIN = 0.8  # …and at most this fraction of the runner-up's difference


def icon_name(name: str) -> str:
    return f"icons/{hashlib.md5(name.encode()).hexdigest()[:10]}.png"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def fetch_wiki(out: Path, refetch: bool) -> dict[str, dict]:
    """{name: {text, icon_file}} from the wiki page, fetching it and its icons unless cached."""
    out.mkdir(parents=True, exist_ok=True)
    page = out / "page.html"
    if refetch or not page.is_file():
        page.write_bytes(get(PAGE))
    src = page.read_text(encoding="utf-8")
    entries: dict[str, dict] = {}
    parts = re.split(r"<h[234] id=\"[^\"]+\"[^>]*>", src)
    for body in parts[1:]:
        head, _, rest = body.partition("</h")
        name = html.unescape(re.sub(r"<[^>]+>", "", head)).strip()
        section = re.split(r"<h[1-4][ >]", rest, maxsplit=1)[0]
        pres = [html.unescape(re.sub(r"<[^>]+>", "", p)).strip() for p in re.findall(r"<pre>(.*?)</pre>", section, re.S)]
        if name in SKIP or not pres:
            continue
        name = RENAME.get(name, name)
        e: dict = {"text": "\n".join(pres).replace("％", "%"), "icon_file": None}
        if m := re.search(r"<img src=\"(https://cdn\.wikiwiki\.jp/[^\"]+::ref/[^\"]+)\"", section):
            f = out / f"{hashlib.md5(name.encode()).hexdigest()[:10]}.png"
            if refetch or not f.is_file():
                time.sleep(0.5)
                f.write_bytes(get(html.unescape(m.group(1))))
            e["icon_file"] = f
        entries[name] = e
    return entries


def is_status_popup(frame: np.ndarray) -> bool:
    from gk.agent.road import find_round_x

    return find_round_x(frame, 540, 600) == POPUP_X


def hull_crop(img: np.ndarray, x: int, y: int, w: int, h: int, mask: np.ndarray) -> np.ndarray:
    """The blob at (x, y, w, h) as BGRA: its convex hull opaque (white glyph parts at its edge stay, the
    popup's light outline goes), drawn at 4x and averaged down for a soft edge, edge pixels un-blended from
    the light background behind them."""
    pad = 2
    ih, iw = img.shape[:2]
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(iw, x + w + pad), min(ih, y + h + pad)
    sub = img[y0:y1, x0:x1].astype(np.float32)
    bg = np.median(np.concatenate([sub[0], sub[-1], sub[:, 0], sub[:, -1]]), axis=0)
    pts = np.argwhere(mask[y0:y1, x0:x1])[:, ::-1].astype(np.int32)
    k = 4
    big = np.zeros(((y1 - y0) * k, (x1 - x0) * k), np.uint8)
    cv2.fillConvexPoly(big, (cv2.convexHull(pts) * k + k // 2).astype(np.int32), 255, lineType=cv2.LINE_AA)
    alpha = cv2.resize(big, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    a = np.maximum(alpha, 1e-3)[..., None]
    rgb = np.clip((sub - bg * (1 - alpha[..., None])) / a, 0, 255)
    return np.dstack([rgb, alpha * 255]).astype(np.uint8)


def blobs(img: np.ndarray, lo_size: int = 30, hi_size: int = 62) -> list[tuple[int, int, int, int, np.ndarray]]:
    """Icon-sized blobs on a light background: (x, y, w, h, mask), none touching the image edge."""
    lo = img.min(axis=2).astype(np.int16)
    sat = img.max(axis=2).astype(np.int16) - lo
    ink = ((lo < 228) | (sat > 30)).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
    ih, iw = ink.shape
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if lo_size <= w <= hi_size and lo_size <= h <= hi_size and area > 300 and abs(w - h) < 14 \
                and x > 0 and y > 0 and x + w < iw and y + h < ih:
            out.append((x, y, w, h, lab == i))
    return out


def to_canvas(icon: np.ndarray) -> np.ndarray:
    h, w = icon.shape[:2]
    scale = (SIZE - 8) / max(h, w)
    big = cv2.resize(icon, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_LANCZOS4)
    out = np.zeros((SIZE, SIZE, 4), np.uint8)
    bh, bw = big.shape[:2]
    oy, ox = (SIZE - bh) // 2, (SIZE - bw) // 2
    out[oy:oy + bh, ox:ox + bw] = big
    return out


def sharpness(icon: np.ndarray) -> float:
    g = cv2.cvtColor(icon[..., :3], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def signature(canvas: np.ndarray) -> np.ndarray:
    """An icon for matching: 32 px, composited on white, 0–1."""
    small = cv2.resize(canvas, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    a = small[..., 3:4]
    return small[..., :3] * a + (1 - a)


def wiki_icon(f: Path) -> np.ndarray | None:
    img = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4:  # flatten onto the wiki's grey so transparent corners read as background
        a = img[..., 3:4].astype(np.float32) / 255
        img = (img[..., :3] * a + 245 * (1 - a)).astype(np.uint8)
    if max(img.shape[:2]) > 56:  # not a status icon (のんびり's is a 90 px picture of something else)
        return None
    img = cv2.copyMakeBorder(img, 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=(245, 245, 245))
    found = blobs(img, 24, 60)
    if not found:
        return None
    x, y, w, h, mask = max(found, key=lambda b: int(b[4].sum()))
    return to_canvas(hull_crop(img, x, y, w, h, mask))


def popup_icons(frame: np.ndarray) -> list[np.ndarray]:
    """Every whole icon in the popup's icon column."""
    col = frame[POPUP_TOP:POPUP_FOOT, 30:106]
    return [hull_crop(col, x, y, w, h, m) for x, y, w, h, m in blobs(col)]


def watch(seconds: float, keep: Path) -> int:
    """Grab the live game (lossless, read only) and keep each new status list frame."""
    from gk.agent.frames import Grabber

    g = Grabber(Config())
    keep.mkdir(parents=True, exist_ok=True)
    last = None
    kept = 0
    end = time.time() + seconds
    while time.time() < end:
        f = g.grab()
        if f is not None and f.shape[:2] == (H, W) and is_status_popup(f):
            small = cv2.resize(f[:540], (54, 54)).astype(np.int16)
            if last is None or np.abs(small - last).mean() > 3:
                last = small
                p = keep / f"{time.strftime('%Y%m%d-%H%M%S')}-{kept}.png"
                cv2.imwrite(str(p), f)
                kept += 1
                print("kept", p.name, flush=True)
        time.sleep(0.3)
    return kept


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames", nargs="*", help="more frame files or directories of them")
    ap.add_argument("--watch", type=float, default=0, help="seconds to grab the live game for popups")
    ap.add_argument("--refetch", action="store_true", help="fetch the wiki page and icons again")
    args = ap.parse_args()

    out = Config().data / "status"
    (out / "icons").mkdir(parents=True, exist_ok=True)
    wiki = fetch_wiki(out / "web", args.refetch)
    refs = {name: c for name, e in wiki.items() if e["icon_file"] and (c := wiki_icon(e["icon_file"])) is not None}
    sigs = {name: signature(c) for name, c in refs.items()}
    print(f"wiki: {len(wiki)} statuses, {len(refs)} icons")
    labels = {f.stem: cv2.imread(str(f), cv2.IMREAD_UNCHANGED) for f in sorted((out / "labels").glob("*.png"))}
    sigs.update({name: signature(c) for name, c in labels.items() if c is not None and c.shape == (SIZE, SIZE, 4)})

    if args.watch:
        print("watching", args.watch, "s:", watch(args.watch, out / "frames"), "frames kept")
    files = [out / "frames", *map(Path, args.frames)]
    paths = sorted({p for f in files for p in ([f] if f.is_file() else
                    [*f.glob("*.png"), *f.glob("*.jpg")] if f.is_dir() else [])})
    best: dict[str, tuple[float, np.ndarray]] = {}
    unmatched: list[tuple[float, np.ndarray]] = []
    seen = 0
    for p in paths:
        frame = cv2.imread(str(p))
        if frame is None or frame.shape[:2] != (H, W) or not is_status_popup(frame):
            continue
        seen += 1
        lossless = p.suffix.lower() == ".png"
        for icon in popup_icons(frame):
            canvas = to_canvas(icon)
            sig = signature(canvas)
            d = sorted((float(np.abs(sig - s).mean()), name) for name, s in sigs.items())
            score = (1000.0 if lossless else 0.0) + sharpness(icon)
            if not d or d[0][0] > MATCH_MAX or (len(d) > 1 and d[0][0] > MATCH_MARGIN * d[1][0]):
                unmatched.append((score, canvas))
                continue
            name = d[0][1]
            if score > best.get(name, (-1.0, None))[0]:
                best[name] = (score, canvas)
    print(f"{seen} status list frames, game icons for {len(best)} statuses, {len(unmatched)} crops unmatched")

    for old in (out / "icons").glob("*.png"):
        old.unlink()
    (out / "unmatched").mkdir(exist_ok=True)
    for old in (out / "unmatched").glob("*.png"):
        old.unlink()
    kept_sigs: list[np.ndarray] = []
    for _, canvas in sorted(unmatched, key=lambda t: -t[0]):  # one file per distinct icon
        sig = signature(canvas)
        if all(np.abs(sig - k).mean() > 0.02 for k in kept_sigs):
            kept_sigs.append(sig)
            cv2.imwrite(str(out / "unmatched" / f"{len(kept_sigs):02d}.png"), canvas)

    statuses: dict[str, dict] = {}
    for name in labels:
        wiki.setdefault(name, {"text": None, "icon_file": None})
    for name, e in wiki.items():
        icon, frm = None, None
        if name in best:
            icon, frm = icon_name(name), "game"
            cv2.imwrite(str(out / icon), best[name][1])
        elif name in refs:
            icon, frm = icon_name(name), "wiki"
            cv2.imwrite(str(out / icon), refs[name])
        statuses[name] = {"text": e["text"], "icon": icon, "icon_from": frm, "bad": name in BAD}
        print(f"{name}: {frm or '—'}  {(e['text'] or '').split(chr(10))[0]}")
    tmp = out / "status.json.tmp"
    tmp.write_text(json.dumps({"updated": int(time.time()), "page": PAGE, "statuses": statuses},
                              ensure_ascii=False, indent=1))
    os.replace(tmp, out / "status.json")


if __name__ == "__main__":
    main()
