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
import difflib
import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from gk.agent.cards import card_fields, rarity
from gk.agent.scene import fix_ocr, like
from gk.agent.vision import Element, tile_dimmed, tile_selected
from gk.config import CONFIG

if TYPE_CHECKING:
    from gk.agent.actions import Run


ROOT = CONFIG.data / "zukan"  # what the gateway serves: zukan.json, icons/<kind>/, panels/<kind>/ (built by a read)
RAW = CONFIG.data / "zukan-raw"  # what scrapes save: <pass>/<n>.png panels (+ -tile, -more); not served
READERS = 4  # panels OCR'd at once; gk-ocr runs a pool of recognisers
PANEL = (14, 88, 512, 220)  # x, y, w, h of the detail panel on the 540x960 frame
ICON = (11, 12, 110, 108)  # the icon inside the panel
KINDS = {  # kind: (its P図鑑 tab, its scrape passes; skill cards are scraped with 強化 off and on)
    "card": ("スキルカード", ("card", "card2")),  # card: 強化 unticked (base), card2: ticked (upgraded)
    "item": ("Pアイテム", ("item",)),
    "drink": ("Pドリンク", ("drink",)),
}


def swap_in(built: Path, target: Path) -> None:
    """Replace `target` with `built` (a sibling directory) in two renames."""
    old = target.with_name(f".{target.name}.old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        target.rename(old)
    built.rename(target)
    shutil.rmtree(old, ignore_errors=True)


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


async def scrape_tab(r: Run, name: str, out: Path) -> int:
    """Tap every tile of the open tab and save each distinct detail panel in `out`, numbered in grid order,
    with the grid tile's image for plain tiles. A dimmed tile (locked, or 強化なし) has no usable grid
    image, so for those it waits for the panel's own art to finish loading and keeps that instead."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    seen: set[bytes] = set()
    waits: list[list] = []  # per dimmed tile: s until the art first changed, s until it was kept

    def save(p: np.ndarray, tile: np.ndarray | None) -> int | None:
        """Keep a panel (and the grid tile it came from) unless it is a repeat; its number if kept."""
        if (k := key(p)) in seen:
            return None
        seen.add(k)
        n = len(seen) - 1
        cv2.imwrite(str(out / f"{n:04d}.png"), p)
        if tile is not None:
            # The panel's art often has not loaded when the pipeline moves on; the tile's always has.
            cv2.imwrite(str(out / f"{n:04d}-tile.png"), tile)
        return n

    async def art_loaded() -> None:
        """Wait until the panel art has stopped changing for a moment after its texture arrived (a fade in
        from a washed-out placeholder). Art that was already cached never changes; that is let go at 0.6 s."""
        ix, iy, iw, ih = ICON
        art = (PANEL[0] + ix, PANEL[1] + iy, iw, ih)
        started = time.time()
        first = last = await r.frame(art)
        changed_at, still_since = None, started
        while (now := time.time()) - started < 1.5:
            cur = await r.frame(art)
            if diff(cur, last) > 0.3:
                still_since = now
                if changed_at is None:
                    changed_at = now - started
            elif now - still_since >= 0.12 and (changed_at is not None or now - started >= 0.6):
                break
            last = cur
        waits.append([None if changed_at is None else round(changed_at, 2), round(time.time() - started, 2),
                      round(diff(first, last), 1)])

    # Pipelined: tap the next tile as soon as this one's panel starts drawing, and keep each panel from
    # the last grab before the next one replaces it, by when its ~100 ms fade-in is over.
    prev = await r.frame(PANEL)
    pending, pending_tile = False, None

    async def showing(tile_img: np.ndarray) -> None:
        """The panel of the tile `tile_img` has started drawing: keep it now, or leave it pending."""
        nonlocal prev, pending, pending_tile
        dimmed = tile_dimmed(tile_img)
        prev, pending, pending_tile = await r.frame(PANEL), True, (None if dimmed else tile_img)
        if dimmed:
            await art_loaded()
            prev = await r.still(PANEL, hold=0.05, timeout=0.5)
        if dimmed or more_at(prev):
            if more_at(prev):  # rare: settle, keep the panel and the full text now, before moving on
                prev = await r.still(PANEL, hold=0.06, timeout=0.5)
            n = save(prev, pending_tile)
            pending = False
            if n is not None and (at := more_at(prev)):
                cv2.imwrite(str(out / f"{n:04d}-more.png"), await read_more(r, at))
        if len(seen) % 40 == 0:
            await r.step(f"{name}: {len(seen)} so far")

    async def selected(tile: Element) -> None:
        """The tile selected on arrival (its panel is already up): keep it in its place in the order."""
        nonlocal prev, pending
        if pending:
            save(prev, pending_tile)
            pending = False
        await r.still(PANEL, hold=0.05, timeout=0.5)
        await showing(await r.frame(tile.box))

    async def visit(tile: Element) -> None:
        nonlocal prev, pending
        x, y, w, h = tile.box
        m = 8
        ring = (x - m, y - m, w + 2 * m, h + 2 * m)
        inner = (m, m, w, h)
        tile_img = await r.frame(tile.box)
        await r.poke(x + w / 2, y + h / 2, hold=TAP_HOLD)
        end = time.time() + 0.3
        while time.time() < end:
            cur = await r.frame(PANEL)
            if new_panel(cur, prev) or tile_selected(await r.frame(ring), inner):
                if pending:
                    save(prev, pending_tile)
                    pending = False
                # The bracket can show before the panel redraws, and a near-identical panel (an item
                # and its locked "+" version) changes only a little: wait for any change, then a frame.
                changed_by = time.time() + 0.15
                while time.time() < changed_by and diff(await r.frame(PANEL), prev) < 0.05:
                    pass
                await asyncio.sleep(0.02)
                await showing(tile_img)
                return
            prev = cur
        # No new panel and no bracket: an empty cell.

    tiles = await r.sweep_grid(visit, on_selected=selected)
    await asyncio.sleep(0.15)
    if pending:
        save(await r.frame(PANEL), pending_tile)
    (r.service.cfg.logs / f"zukan-art-{name}.json").write_text(json.dumps(waits))
    await r.step(f"{name}: {tiles} tiles visited, {len(waits)} waited for art")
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
    """Switch P図鑑 tab, confirmed by its 所持数 total changing (each tab has its own); tap again once if
    not. Still the same total after that means the tab was already open."""
    from gk.agent.actions import Failed

    for _ in range(2):
        await tap_text(r, label)
        try:
            v = await r.scene(lambda v: owned_total(v) not in (None, before), f"the {label} tab", timeout=4)
            return owned_total(v)
        except Failed:
            continue
    if before is None:
        raise Failed(f"could not switch to the {label} tab")
    return before


PLAN_TYPES = ("フリー", "センス", "ロジック", "アノマリー")
CONTINUATION_X = 0.27  # effect lines start after a ✦ bullet; wrapped lines start at the column's edge
TAG = re.compile(r"重複不可|(?:レッスン|試験)中\d+回")


ICON_LETTER = re.compile(r"(?<![A-Za-z])[A-Z]\s+(?=[^\x00-\x7F])")  # an inline effect icon OCR read as a letter


# An inline effect icon OCR read as a lone glyph between spaces: a symbol, an emoji, or a kanji it looks like.
ICON_GLYPH = re.compile(r"(?:^|(?<=\s))(?:[口日心鸭]|[^\w\s+\-－()（）【】「」・、。％%×])\s+")


def tidy(text: str) -> str:
    text = re.sub(r"[■□]\s*", " ", fix_ocr(text))  # these are never text
    text = ICON_GLYPH.sub("", ICON_LETTER.sub("", text))
    return re.sub(r"\s{2,}", " ", re.sub(r"(\d)タン", r"\1ターン", text)).strip()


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


def repeat(kind: str, fields: dict, known: dict[str, list[str]]) -> bool:
    """Whether an entry was already kept; records it if not. Skill card names are unique, and the 強化 pass
    shows cards that have no upgrade again (under 強化なし), so a card repeats by name. Items and drinks
    can share a name (ポーチ(赤) comes in several), so those also need the same text, give or take OCR."""
    text = re.sub(r"\W", "", "".join(fields["effects"]))
    kept = known.setdefault(fields["name"], [])
    if kept and (kind == "card" or any(difflib.SequenceMatcher(None, text, t).ratio() > 0.9 for t in kept)):
        return True
    kept.append(text)
    return False


async def read_kind(r: Run, kind: str, out: Path) -> list[dict]:
    """OCR a kind's scraped panels (READERS at a time) into entries; icons and panels go to `out`/icons
    and `out`/panels. Repeats (see `repeat`) are dropped."""
    files = [p for name in KINDS[kind][1] for p in sorted((RAW / name).glob("*.png")) if "-" not in p.stem]
    limit = asyncio.Semaphore(READERS)
    done = 0

    async def ocr(img: np.ndarray) -> list[dict]:
        async with limit:
            return (await asyncio.to_thread(r.service.reader, img))["elements"]

    async def read(p: Path) -> tuple[Path, np.ndarray, dict]:
        nonlocal done
        img = cv2.imread(str(p))
        elements = await ocr(img)
        fields = parse(elements)
        if (full := p.with_name(f"{p.stem}-more.png")).exists():
            more = parse(await ocr(cv2.imread(str(full))), column=0.26, wrap=0.3)
            fields.update(effects=more["effects"], tags=more["tags"] or fields["tags"], truncated=False)
        x, y, w, h = ICON
        if kind == "card":
            fields["card"] = card_fields(img, ICON, elements, fields)
        else:
            fields["rarity"] = rarity(img[y:y + h, x:x + w])
        done += 1
        if done % 100 == 0:
            await r.step(f"read {kind}: {done}/{len(files)}")
        return p, img, fields

    entries: list[dict] = []
    known: dict[str, list[str]] = {}  # name -> the text of each entry kept under it
    for d in ("icons", "panels"):
        (out / d / kind).mkdir(parents=True, exist_ok=True)
    for p, img, fields in await asyncio.gather(*(read(p) for p in files)):
        if not fields["name"] or repeat(kind, fields, known):
            continue
        n = len(entries)
        tile = p.with_name(f"{p.stem}-tile.png")
        x, y, w, h = ICON
        cv2.imwrite(str(out / "icons" / kind / f"{n:04d}.png"),
                    cv2.imread(str(tile)) if tile.exists() else img[y:y + h, x:x + w])
        shutil.copyfile(p, out / "panels" / kind / f"{n:04d}.png")
        entries.append({"id": n, **fields, "upgraded": fields["name"].endswith("+"),
                        "icon": f"icons/{kind}/{n:04d}.png", "panel": f"panels/{kind}/{n:04d}.png"})
    return entries


async def read(r: Run, kind: str) -> str:
    """Rebuild one kind of the served catalogue from its latest scrape: its icons and panels are swapped in
    whole, then its entries replace that kind's in zukan.json (written to a temp file, then renamed)."""
    from gk.agent.actions import Failed

    if not all((RAW / p).is_dir() for p in KINDS[kind][1]):
        raise Failed(f"no {kind} scrape yet: run Scrape P図鑑 {kind}s first")
    started = time.time()
    built = ROOT.with_name(f".{ROOT.name}.{kind}.next")
    shutil.rmtree(built, ignore_errors=True)
    entries = await read_kind(r, kind, built)
    for sub in ("icons", "panels"):
        (ROOT / sub).mkdir(parents=True, exist_ok=True)
        swap_in(built / sub / kind, ROOT / sub / kind)
    shutil.rmtree(built, ignore_errors=True)
    path = ROOT / "zukan.json"
    data = json.loads(path.read_text()) if path.exists() else {"kinds": {}}
    data["kinds"] = {k: data["kinds"].get(k, []) for k in KINDS} | {kind: entries}
    data["updated"] = time.time()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.rename(path)
    return f"{len(entries)} {kind}s in {time.time() - started:.0f} s"


async def scrape_kind(r: Run, kind: str) -> str:
    """Scrape one P図鑑 tab into zukan-raw/; run the read action afterwards to update the catalogue."""
    from gk.agent.actions import Failed

    label, passes = KINDS[kind]
    await open_zukan(r)
    total = await open_tab(r, label, owned_total(await r.scene()))
    counts = []
    for i, name in enumerate(passes):
        if len(passes) > 1:  # skill cards: base versions with 強化 unticked, then upgraded ones with it ticked
            await r.set_toggle("強化", on=bool(i))
            if await r.checked((await r.scene()).find("強化")) != bool(i):
                raise Failed(f"{name}: 強化 should be {'on' if i else 'off'}")
            await r.step(f"{name}: 強化 {'on' if i else 'off'} confirmed")
        started = time.time()
        built = RAW / f".{name}.next"
        n = await scrape_tab(r, name, built)
        swap_in(built, RAW / name)
        counts.append(n)
        await r.step(f"{name}: {n} panels in {time.time() - started:.0f} s (tab has {total})")
    return f"{sum(counts)} {kind} panels scraped; run Read P図鑑 {kind}s to update the catalogue"


def procedures(make):
    """The P図鑑 procedures, one scrape and one read per kind, built with the actions service's `make`."""
    names = {"card": "skill cards", "item": "P items", "drink": "P drinks"}
    out = []
    for kind, label in names.items():
        out.append(make(f"zukan-{kind}", f"Scrape P図鑑 {label}", lambda r, k=kind: scrape_kind(r, k)))
        out.append(make(f"zukan-read-{kind}", f"Read P図鑑 {label}", lambda r, k=kind: read(r, k)))
    return out
