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
import re
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent.scene import fix_ocr, like
from gk.agent.vision import Element, tile_selected
from gk.config import CONFIG

if TYPE_CHECKING:
    from gk.agent.actions import Run


ROOT = CONFIG.data / "zukan"  # what the gateway serves; replaced whole when a scrape or re-read finishes
NEXT = CONFIG.data / "zukan.next"  # where the next one is built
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
    if await r.close_dialog(v):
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


MORE = cv2.imread(str(Path(__file__).with_name("refs") / "more.png"))  # もっとみる: the panel's text is cut short


def more_at(p: np.ndarray) -> tuple[int, int] | None:
    """Where the panel's もっとみる link is (panel coordinates of its centre), if the text is cut short."""
    h, w = MORE.shape[:2]
    area = p[-60:, -200:]
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, MORE, cv2.TM_CCOEFF_NORMED))
    return (p.shape[1] - 200 + x + w // 2, p.shape[0] - 60 + y + h // 2) if score > 0.8 else None


async def read_more(r: Run, at: tuple[int, int]) -> np.ndarray:
    """Open the full text behind もっとみる, grab it, and close it again."""
    await r.poke(PANEL[0] + at[0], PANEL[1] + at[1], hold=TAP_HOLD)
    v = await r.scene(lambda v: bool(v.find("閉じる") and v.find("詳細")), "the full text")
    title, close = v.find("詳細"), v.find("閉じる")
    f = await r.frame()
    fh, fw = f.shape[:2]
    x0 = int(title.box[0] * fw)
    y0, y1 = int((title.box[1] + title.box[3]) * fh), int(close.box[1] * fh)
    shot = f[y0:y1, x0:fw - x0]
    await r.tap(close, "close the full text")
    await r.scene(lambda v: not v.find("閉じる"), "P図鑑 again")
    return shot


TAP_HOLD = 0.03  # s; the game runs near 60 fps here, so two frames is enough for Unity to see the press
NEW_PANEL = 1.0  # % of pixels changing strongly between grabs: a new panel is >= 3, its fade-in < 0.3


def new_panel(a: np.ndarray, b: np.ndarray) -> bool:
    return (np.abs(a.astype(np.int16) - b.astype(np.int16)).max(2) > 60).mean() * 100 > NEW_PANEL


async def scrape_tab(r: Run, name: str) -> int:
    """Tap every tile of the open tab and save each distinct detail panel under raw/<name>/."""
    out = NEXT / "raw" / name
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    seen: set[bytes] = set()

    def save(p: np.ndarray) -> None:
        if (k := key(p)) not in seen:
            seen.add(k)
            cv2.imwrite(str(out / f"{len(seen) - 1:04d}.png"), p)

    # Pipelined: tap the next tile as soon as this one's panel starts drawing, and keep each panel from
    # the last grab before the next one replaces it, by when its ~100 ms fade-in is over.
    prev = await r.frame(PANEL)
    pending = True  # the tile selected on arrival

    async def visit(tile: Element) -> None:
        nonlocal prev, pending
        x, y, w, h = tile.box
        m = 8
        ring = (x - m, y - m, w + 2 * m, h + 2 * m)
        inner = (m, m, w, h)
        await r.poke(x + w / 2, y + h / 2, hold=TAP_HOLD)
        end = time.time() + 0.3
        while time.time() < end:
            cur = await r.frame(PANEL)
            if new_panel(cur, prev) or tile_selected(await r.frame(ring), inner):
                if pending:
                    save(prev)
                # The bracket can show before the panel redraws, and a near-identical panel (an item
                # and its locked "+" version) changes only a little: wait for any change, then a frame.
                changed_by = time.time() + 0.15
                while time.time() < changed_by and diff(await r.frame(PANEL), prev) < 0.05:
                    pass
                await asyncio.sleep(0.02)
                prev, pending = await r.frame(PANEL), True
                if more_at(prev):  # rare: settle, keep the panel and the full text now, before moving on
                    prev = await r.still(PANEL, hold=0.06, timeout=0.5)
                    save(prev)
                    pending = False
                    if at := more_at(prev):
                        cv2.imwrite(str(out / f"{len(seen) - 1:04d}-more.png"), await read_more(r, at))
                if len(seen) % 40 == 0:
                    await r.step(f"{name}: {len(seen)} so far")
                return
            prev = cur
        # No new panel and no bracket: the tile was already the selected one, or an empty cell.

    tiles = await r.sweep_grid(visit)
    await asyncio.sleep(0.15)
    save(await r.frame(PANEL))
    await r.step(f"{name}: {tiles} tiles visited")
    return len(seen)


OWNED = re.compile(r"(\d+)\s*/\s*(\d+)")


def owned_total(v) -> int | None:
    """The tab's catalogue size, from its 所持数 owned/total line."""
    label = v.find("所持数", ("text", "button"))
    if not label:
        return None
    for el in [label] + [e for e in v.elements if e is not label and e.near(label, 0.2)]:
        if m := OWNED.search(el.text):
            return int(m.group(2))
    return None


async def tap_text(r: Run, word: str) -> None:
    v = await r.scene(lambda v: bool(v.find(word)), f"「{word}」")
    await r.tap(v.find(word), f"open {word}")


async def open_tab(r: Run, label: str, before: int | None) -> int:
    """Switch P図鑑 tab, confirmed by its 所持数 total changing (each tab has its own); tap again once if not."""
    from gk.agent.actions import Failed

    for _ in range(2):
        await tap_text(r, label)
        try:
            v = await r.scene(lambda v: owned_total(v) not in (None, before), f"the {label} tab", timeout=4)
            return owned_total(v)
        except Failed:
            continue
    raise Failed(f"could not switch to the {label} tab")


PLAN_TYPES = ("フリー", "センス", "ロジック", "アノマリー")
CONTINUATION_X = 0.27  # effect lines start after a ✦ bullet; wrapped lines start at the column's edge
TAG = re.compile(r"重複不可|(?:レッスン|試験)中\d+回")


def tidy(text: str) -> str:
    return re.sub(r"(\d)タン", r"\1ターン", fix_ocr(text))


def parse(elements: list[dict], column: float = 0.24, wrap: float = CONTINUATION_X) -> dict:
    """OCR elements of a detail panel as fields: icon column left of `column`, text right of it, wrapped
    lines starting left of `wrap`. Boxes are normalised to the image (the 512x220 panel by default)."""
    texts = sorted((e for e in elements if e.get("text") and e["kind"] != "dialog"), key=lambda e: e["box"][1])
    left = [e for e in texts if e["box"][0] < column]
    right = [e for e in texts if e["box"][0] >= column]
    name_el = right[0] if right else None
    name = fix_ocr(name_el["text"]) if name_el else ""
    rows: list[list[dict]] = []
    for e in right[1:]:
        if rows and abs(rows[-1][0]["box"][1] - e["box"][1]) < 0.5 * min(rows[-1][0]["box"][3], e["box"][3]):
            rows[-1].append(e)
        else:
            rows.append([e])
    effects: list[str] = []
    tags: list[str] = []
    for row in rows:
        row.sort(key=lambda x: x["box"][0])
        text = tidy(" ".join(x["text"] for x in row).lstrip("+✦◆・•↓ ").strip())
        if text and not TAG.sub("", text).strip():
            tags += TAG.findall(text)
            if column > 0.25:
                break  # the full-text dialog: its card text ends at the tags; a keyword glossary follows
        elif effects and row[0]["box"][0] < wrap:
            effects[-1] += text
        elif text:
            effects.append(text)
    more = bool(effects) and "もっとみる" in effects[-1]
    if more:
        effects[-1] = effects[-1].replace("もっとみる", "").rstrip(". …")
    plan = next((p for e in left for p in PLAN_TYPES if like(e["text"], p) and len(e["text"]) <= len(p) + 2), "")
    unlock = next((e["text"] for e in left if "解放" in e["text"]), "")
    unlock = "".join(ch for ch in unlock.split("PL")[-1] if ch.isdigit())
    return {"name": name.strip(), "effects": effects, "tags": tags, "type": plan, "unlock": unlock or None,
            "truncated": more}


async def read_all(r: Run) -> dict[str, int]:
    """OCR every saved panel, cut the icons, and write zukan.json."""
    kinds: dict[str, list[dict]] = {"card": [], "item": [], "drink": []}
    names: dict[str, set] = {k: set() for k in kinds}
    if not (NEXT / "raw").is_dir():  # a re-read: start from the current scrape's panels
        shutil.rmtree(NEXT, ignore_errors=True)
        shutil.copytree(ROOT / "raw", NEXT / "raw")
    shutil.rmtree(NEXT / "icons", ignore_errors=True)
    for pass_dir in sorted((NEXT / "raw").iterdir()):
        kind = "card" if pass_dir.name.startswith("card") else pass_dir.name
        (NEXT / "icons" / kind).mkdir(parents=True, exist_ok=True)
        files = sorted(pass_dir.glob("*.png"))
        for i, p in enumerate(files):
            img = cv2.imread(str(p))
            if p.stem.endswith("-more"):
                continue
            fields = parse((await asyncio.to_thread(r.service.reader, img))["elements"])
            if (full := p.with_name(f"{p.stem}-more.png")).exists():
                more = parse((await asyncio.to_thread(r.service.reader, cv2.imread(str(full))))["elements"],
                             column=0.26, wrap=0.3)
                fields.update(effects=more["effects"], tags=more["tags"] or fields["tags"], truncated=False)
            ident = (fields["name"], tuple(fields["effects"]))
            if not fields["name"] or ident in names[kind]:
                continue
            names[kind].add(ident)
            n = len(kinds[kind])
            x, y, w, h = ICON
            icon = f"icons/{kind}/{n:04d}.png"
            cv2.imwrite(str(NEXT / icon), img[y:y + h, x:x + w])
            kinds[kind].append({"id": n, **fields, "upgraded": fields["name"].endswith("+"), "icon": icon,
                                "panel": f"raw/{pass_dir.name}/{p.name}"})
            if i % 50 == 49:
                await r.step(f"read {pass_dir.name}: {i + 1}/{len(files)}")
    (NEXT / "zukan.json").write_text(json.dumps({"updated": time.time(), "kinds": kinds}, ensure_ascii=False,
                                                indent=1))
    old = CONFIG.data / "zukan.old"
    shutil.rmtree(old, ignore_errors=True)
    if ROOT.exists():
        ROOT.rename(old)
    NEXT.rename(ROOT)
    shutil.rmtree(old, ignore_errors=True)
    return {k: len(v) for k, v in kinds.items()}


async def scrape(r: Run) -> str:
    await open_zukan(r)
    shutil.rmtree(NEXT, ignore_errors=True)
    total = None
    for kind, label in TABS:
        total = await open_tab(r, label, total)
        passes = ("card", "card2") if kind == "card" else (kind,)
        for i, name in enumerate(passes):
            if i:  # the second card pass flips 強化, so it covers the other (upgraded or base) version
                await tap_text(r, "強化")
            started = time.time()
            n = await scrape_tab(r, name)
            await r.step(f"{name}: {n} panels in {time.time() - started:.0f} s (tab has {total})")
        if len(passes) > 1:
            await tap_text(r, "強化")
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())


async def read_only(r: Run) -> str:
    counts = await read_all(r)
    return ", ".join(f"{v} {k}s" for k, v in counts.items())
