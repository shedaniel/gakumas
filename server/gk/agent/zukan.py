"""P図鑑: scrape every skill card, P item and P drink, with its icon and text, into data/zukan/.

Scraping taps each tile and grabs frames directly, with no perception round trip. It waits only until the
detail panel has changed and held still for one grab, then saves the panel as a lossless PNG. OCR runs
afterwards, over all panels, through the shared reader (the Mac helper when it is set up).

  data/zukan/raw/<pass>/<n>.png   detail panels, one per distinct panel (pass: card, card2, item, drink)
  data/zukan/icons/<kind>/<n>.png the icon cut from each panel
  data/zukan/zukan.json           {"updated", "kinds": {"card": [...], "item": [...], "drink": [...]}}
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import time
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent.scene import like
from gk.config import CONFIG

if TYPE_CHECKING:
    from gk.agent.actions import Run

ROOT = CONFIG.data / "zukan"
PANEL = (14, 88, 512, 220)  # x, y, w, h of the detail panel on the 540x960 frame
ICON = (11, 12, 110, 108)  # the icon inside the panel
GRID = (30, 340, 480, 360)  # the tile grid, for waiting until a scroll has stopped
WHEEL_AT = (270, 560)
NOTCHES = 4  # per scroll step, about 41 px each
UPGRADE_BOX = (75, 740)  # 強化 toggle on the skill card tab


class Tab:
    def __init__(self, kind: str, button: tuple[int, int], cols: tuple[int, ...], row0: float, pitch: float,
                 band: tuple[int, int]):
        self.kind, self.button, self.cols, self.row0, self.pitch, self.band = kind, button, cols, row0, pitch, band


CARD = Tab("card", (103, 810), (88, 209, 330, 451), 414, 120.5, (395, 690))
ITEM = Tab("item", (270, 810), (96, 212, 328, 444), 412, 116, (395, 700))
DRINK = Tab("drink", (437, 810), (96, 212, 328, 444), 412, 116, (395, 700))


def panel(frame: np.ndarray) -> np.ndarray:
    x, y, w, h = PANEL
    return frame[y:y + h, x:x + w]


def diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def key(p: np.ndarray) -> bytes:
    return hashlib.blake2b(p.tobytes(), digest_size=16).digest()


def scroll_dy(before: np.ndarray, after: np.ndarray, band: tuple[int, int]) -> int:
    """How far the grid moved up between two frames: a strip of the old grid matched in the new one."""
    g0 = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)
    g1 = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)
    top = band[1] - 130
    strip = g0[top:top + 110, 30:510]
    area = g1[340:band[1] + 20, 30:510]
    _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(area, strip, cv2.TM_CCOEFF_NORMED))
    if score < 0.8:
        raise RuntimeError(f"lost track of the scroll (match {score:.2f})")
    return top - (340 + loc[1])


async def open_zukan(r: Run) -> None:
    v = await r.scene()
    if like(v.title, "P図鑑"):
        return
    v = await r.home()
    menu = v.find("menu", ("icon",))
    if not menu:
        from gk.agent.actions import Failed
        raise Failed("no menu button on home")
    await r.tap(menu, "open the menu")
    v = await r.scene(lambda v: bool(v.find("P図鑑", ("icon",))), "the menu")
    await r.tap(v.find("P図鑑", ("icon",)), "open P図鑑")
    await r.scene(lambda v: like(v.title, "P図鑑"), "P図鑑")


async def settle(r: Run, before: np.ndarray, timeout: float = 1.0) -> tuple[np.ndarray, bool]:
    """The panel once it has changed from `before` and held still, and whether it changed at all."""
    end = time.time() + timeout
    prev = None
    changed = False
    while time.time() < end:
        p = panel(await r.frame())
        if not changed:
            changed = diff(p, before) > 0.5
        elif diff(p, prev) < 0.05:
            return p, True
        prev = p
    return (prev if prev is not None else before), changed


async def scrape_tab(r: Run, tab: Tab, name: str) -> int:
    """Tap every tile of the open tab, top to bottom; save each distinct panel under raw/<name>/."""
    out = ROOT / "raw" / name
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    seen: set[bytes] = set()
    await r.wheel(*WHEEL_AT, -300)
    frame = await r.still(GRID)
    offset, row, n = 0.0, 0, 0
    lo, hi = tab.band
    while True:
        while (cy := tab.row0 + row * tab.pitch - offset) <= hi:
            if cy >= lo:
                for cx in tab.cols:
                    before = panel(await r.frame())
                    await r.poke(cx, cy)
                    # No change: the tile was already selected (save it), or an empty cell (already seen).
                    p, _ = await settle(r, before)
                    if (k := key(p)) not in seen:
                        seen.add(k)
                        cv2.imwrite(str(out / f"{n:04d}.png"), p)
                        n += 1
            row += 1
        await r.step(f"{name}: {n} so far, row {row}")
        await r.wheel(*WHEEL_AT, NOTCHES)
        after = await r.still(GRID)
        dy = scroll_dy(frame, after, tab.band)
        frame = after
        if dy < 5:  # the list is at its end
            return n
        offset += dy


def parse(elements: list[dict]) -> dict:
    """A panel's OCR elements as fields. Boxes are normalised to the panel (512x220)."""
    texts = sorted((e for e in elements if e.get("text") and e["kind"] != "dialog"), key=lambda e: e["box"][1])
    left = [e for e in texts if e["box"][0] < 0.24]
    right = [e for e in texts if e["box"][0] >= 0.24]
    name = next((e["text"] for e in right if e["box"][1] < 0.17), "")
    lines: list[list[dict]] = []
    for e in (e for e in right if e["box"][1] >= 0.17):
        if lines and abs(lines[-1][0]["box"][1] - e["box"][1]) < 0.04:
            lines[-1].append(e)
        else:
            lines.append([e])
    effects = [" ".join(x["text"] for x in sorted(line, key=lambda x: x["box"][0])).lstrip("+✦◆・ ") for line in lines]
    below = [e["text"] for e in left if e["box"][1] > 0.55]
    unlock = next((t for t in below if "解放" in t), "")
    kind = next((t for t in below if "解放" not in t), "")
    return {"name": name.strip(), "effects": [x for x in effects if x], "type": kind.strip(),
            "unlock": unlock.replace("解放PLv", "").replace("解放PLV", "").strip(" -") or None}


async def read_all(r: Run) -> dict[str, int]:
    """OCR every saved panel, cut the icons, and write zukan.json."""
    kinds: dict[str, list[dict]] = {"card": [], "item": [], "drink": []}
    names: dict[str, set] = {k: set() for k in kinds}
    shutil.rmtree(ROOT / "icons", ignore_errors=True)
    for pass_dir in sorted((ROOT / "raw").iterdir()):
        kind = "card" if pass_dir.name.startswith("card") else pass_dir.name
        (ROOT / "icons" / kind).mkdir(parents=True, exist_ok=True)
        files = sorted(pass_dir.glob("*.png"))
        for i, p in enumerate(files):
            img = cv2.imread(str(p))
            fields = parse((await asyncio.to_thread(r.service.reader, img))["elements"])
            ident = (fields["name"], tuple(fields["effects"]))
            if not fields["name"] or ident in names[kind]:
                continue
            names[kind].add(ident)
            n = len(kinds[kind])
            x, y, w, h = ICON
            icon = f"icons/{kind}/{n:04d}.png"
            cv2.imwrite(str(ROOT / icon), img[y:y + h, x:x + w])
            kinds[kind].append({"id": n, **fields, "upgraded": fields["name"].endswith("+"), "icon": icon,
                                "panel": f"raw/{pass_dir.name}/{p.name}"})
            if i % 50 == 49:
                await r.step(f"read {pass_dir.name}: {i + 1}/{len(files)}")
    (ROOT / "zukan.json").write_text(json.dumps({"updated": time.time(), "kinds": kinds}, ensure_ascii=False,
                                                indent=1))
    return {k: len(v) for k, v in kinds.items()}


async def scrape(r: Run) -> str:
    await open_zukan(r)
    for tab, passes in ((CARD, ("card", "card2")), (ITEM, ("item",)), (DRINK, ("drink",))):
        await r.poke(*tab.button)
        await r.still(GRID)
        for i, name in enumerate(passes):
            if i:  # the second card pass flips 強化, so it covers the other (upgraded or base) version
                await r.poke(*UPGRADE_BOX)
                await r.still(GRID)
            started = time.time()
            n = await scrape_tab(r, tab, name)
            await r.step(f"{name}: {n} panels in {time.time() - started:.0f} s")
        if len(passes) > 1:
            await r.poke(*UPGRADE_BOX)  # put 強化 back as it was
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())


async def read_only(r: Run) -> str:
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())
