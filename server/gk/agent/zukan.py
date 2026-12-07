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
from gk.agent.vision import Element
from gk.config import CONFIG

if TYPE_CHECKING:
    from gk.agent.actions import Run

ROOT = CONFIG.data / "zukan"
PANEL = (14, 88, 512, 220)  # x, y, w, h of the detail panel on the 540x960 frame
ICON = (11, 12, 110, 108)  # the icon inside the panel
TABS = (("card", "スキルカード"), ("item", "Pアイテム"), ("drink", "Pドリンク"))


def panel(frame: np.ndarray) -> np.ndarray:
    x, y, w, h = PANEL
    return frame[y:y + h, x:x + w]


def diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def key(p: np.ndarray) -> bytes:
    return hashlib.blake2b(p.tobytes(), digest_size=16).digest()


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


async def settle(r: Run, before: np.ndarray) -> np.ndarray:
    """The panel after a tap: changed and then still, or unchanged after a second (already selected, or no tile)."""
    x, y, w, h = PANEL
    frame = np.zeros((y + h, x + w, 3), np.uint8)
    frame[y:y + h, x:x + w] = before
    return panel(await r.still(PANEL, hold=0.06, timeout=1.0, moved_from=frame))


async def scrape_tab(r: Run, name: str) -> int:
    """Tap every tile of the open tab and save each distinct detail panel under raw/<name>/."""
    out = ROOT / "raw" / name
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    seen: set[bytes] = set()

    def save(p: np.ndarray) -> None:
        if (k := key(p)) not in seen:
            seen.add(k)
            cv2.imwrite(str(out / f"{len(seen) - 1:04d}.png"), p)

    async def visit(tile: Element) -> None:
        before = panel(await r.frame())
        x, y, w, h = tile.box
        await r.poke(x + w / 2, y + h / 2)
        # Unchanged: the tile was already selected, or an empty cell past the end (its panel is a repeat).
        save(await settle(r, before))
        if len(seen) % 40 == 0:
            await r.step(f"{name}: {len(seen)} so far")

    save(panel(await r.frame()))  # the tile selected on arrival
    await r.sweep_grid(visit)
    return len(seen)


async def tap_text(r: Run, word: str) -> None:
    v = await r.scene(lambda v: bool(v.find(word)), f"「{word}」")
    await r.tap(v.find(word), f"open {word}")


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
    for kind, label in TABS:
        await tap_text(r, label)
        passes = ("card", "card2") if kind == "card" else (kind,)
        for i, name in enumerate(passes):
            if i:  # the second card pass flips 強化, so it covers the other (upgraded or base) version
                await tap_text(r, "強化")
            started = time.time()
            n = await scrape_tab(r, name)
            await r.step(f"{name}: {n} panels in {time.time() - started:.0f} s")
        if len(passes) > 1:
            await tap_text(r, "強化")
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())


async def read_only(r: Run) -> str:
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())
