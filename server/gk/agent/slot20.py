"""Write the loadout search's winner into preset slot 20 and equip the Challenge P-items (docs/architecture.md,
Slot 20 writer).

The produce setup (Home → プロデュース → レジェンド) shows the Challenge P-item panel (「通常・SPレッスン上限 合計 +N」
and three slots) on steps 1–3; 「4. 開始確認」 only shows it read-only (「未設定」). Its picker lists the owned items by
their effect lines only: an item's name shows in the detail panel once its row is selected. The support and memory
pickers are grids of art tiles without names: the selected tile's name is in the header (support: the line above
「獲得」; memory: the produce card under 「獲得可能スキルカード」, its abilities on header page 2). So every pick here
is tap a candidate, read the header, resolve it, and only then 決定.

Every target is found on the current frame (AGENTS.md, No hardcoded coordinates): text from perception, layout
derived from found anchors (the preset counter, リセット / おまかせ, the header page indicator, the picker heading),
and the tile grid from the frame's white gutters inside an anchor-derived band. When a target is not found the
run stops with the reason; nothing falls back to a fixed point.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import cv2
import numpy as np

from gk.agent import inventory as inv, memory_thumbnail, ocr_norm
from gk.agent.scene import El, View, fix_ocr, norm
from gk.config import FREE_PLAN as FREE, PLANS

if TYPE_CHECKING:
    from gk.agent.actions import Run
    from gk.agent.produce_guard import ProduceGuard

log = logging.getLogger("gk.slot20")

TARGET_PRESET = 20
PRESET_SETTLE_TIMEOUT_S = 12.0
PRESET_SETTLE_POLL_S = 0.4
HEADER_PAGE_TIMEOUT_S = 12.0
MAX_GRID_SCROLLS = 120
MAX_TOP_SCROLLS = 40
WHEEL_TOP_PROBE_NOTCHES = 6
WHEEL_TOP_BURST_NOTCHES = 60

# Words a tap here must never carry. The inventory scrape's list (inv.FORBIDDEN_TAPS) minus what setting a
# formation needs: 決定 (a picker's confirm), OK (only on the キャンセル確認 dialog, see `_cancel_picker`), and
# 編成 (no tap carries it; 編成詳細 is never tapped either).
SETUP_ALLOWED = ("決定", "OK", "編成")
FORBIDDEN_TAPS = tuple(w for w in inv.FORBIDDEN_TAPS if w not in SETUP_ALLOWED) + (
    "おまかせ", "リセット", "編成詳細", "外す", "プロデュース開始", "使う", "フォロー", "レンタル")


def forbidden_label(label: str) -> str | None:
    t = _n(label)
    return next((w for w in FORBIDDEN_TAPS if _n(w) in t), None)


# ───────────────────────────── the winner ─────────────────────────────

@dataclass
class Winner:
    idol: str
    plan: str
    supports: list[dict]  # supports.json records (id, name, plan, level, …), in the report's order
    memories: list[dict]  # memories.json records (idx, plan, cards, abilities, …)
    source: str = ""
    notes: list[str] = field(default_factory=list)
    inventory: list[dict] = field(default_factory=list, repr=False)
    setup: dict = field(default_factory=dict, repr=False)

    def bound_setup(self) -> dict:
        """Record the actual selection, including identity for legacy index-only reports."""
        entries = self.setup.get("memories") or []
        return dict(self.setup, memories=[memory_snapshot(rec, entry)
                                         for rec, entry in zip(self.memories, entries, strict=True)])


def plan_allows(idol_plan: str, entry_plan: str | None) -> bool:
    """The loadout search's rule (`loadout.rs` `plan_allows`): the idol's plan or フリー; unknown is refused."""
    return bool(entry_plan) and (entry_plan == idol_plan or entry_plan == FREE)


def _card_id_origin(card_id: str) -> str:
    """The id segment telling where a skill card comes from (`act`, `men`, `sup`, `ido`, `acc`)."""
    parts = card_id.split("-")
    return parts[2] if len(parts) > 2 else ""


def _base_card_name(name: str | None) -> str:
    return (name or "").strip().rstrip("+＋").strip()


@dataclass(frozen=True)
class _MemoryMasterCatalog:
    idols_by_id: dict[str, dict]
    idol_by_sig_id: dict[str, dict]
    idol_by_sig_name: dict[str, dict]
    cards_by_id: dict[str, dict]
    card_id_by_name: dict[str, str]

    def card_row(self, card: dict | None) -> dict | None:
        if not isinstance(card, dict):
            return None
        cid = str(card.get("id") or "").strip()
        if cid and cid in self.cards_by_id:
            return self.cards_by_id[cid]
        base = _base_card_name(card.get("name"))
        if base and base in self.card_id_by_name:
            return self.cards_by_id.get(self.card_id_by_name[base])
        return None


_EMPTY_MASTER_CATALOG = _MemoryMasterCatalog({}, {}, {}, {}, {})
_MASTER_CATALOG_CACHE: dict[tuple[str, float | None, float | None], _MemoryMasterCatalog] = {}


def _default_master_dir(inventory_dir: Path | None = None) -> Path | None:
    if inventory_dir is not None:
        sibling = inventory_dir.parent / "master"
        if (sibling / "cards.json").is_file() or (sibling / "produce_hajime_legend.json").is_file():
            return sibling
    try:
        from gk.config import Config
        cand = Config().data / "master"
        if (cand / "cards.json").is_file() or (cand / "produce_hajime_legend.json").is_file():
            return cand
    except Exception:
        return None
    return None


def _memory_master_catalog(master_dir: Path | None = None) -> _MemoryMasterCatalog:
    mdir = master_dir if master_dir is not None else _default_master_dir()
    if mdir is None:
        return _EMPTY_MASTER_CATALOG
    legend_p = mdir / "produce_hajime_legend.json"
    cards_p = mdir / "cards.json"
    leg_mtime = legend_p.stat().st_mtime if legend_p.is_file() else None
    cards_mtime = cards_p.stat().st_mtime if cards_p.is_file() else None
    key = (str(mdir), leg_mtime, cards_mtime)
    cached = _MASTER_CATALOG_CACHE.get(key)
    if cached is not None:
        return cached
    idols_by_id: dict[str, dict] = {}
    idol_by_sig_id: dict[str, dict] = {}
    idol_by_sig_name: dict[str, dict] = {}
    if leg_mtime is not None:
        try:
            raw_idols = json.loads(legend_p.read_text()).get("idols") or {}
            if isinstance(raw_idols, dict):
                for iid in sorted(raw_idols):
                    idol = raw_idols[iid]
                    if not isinstance(idol, dict):
                        continue
                    idols_by_id[iid] = idol
                    sid = str(idol.get("signature_card_id") or "").strip()
                    sname = str(idol.get("signature_card_name") or "").strip()
                    if sid:
                        idol_by_sig_id.setdefault(sid, idol)
                    if sname:
                        idol_by_sig_name.setdefault(sname, idol)
        except (OSError, ValueError) as e:
            log.warning("master produce_hajime_legend.json unreadable: %s", e)
    cards_by_id: dict[str, dict] = {}
    card_id_by_name: dict[str, str] = {}
    if cards_mtime is not None:
        try:
            raw_cards = json.loads(cards_p.read_text())
            if isinstance(raw_cards, list):
                for row in raw_cards:
                    if not isinstance(row, dict) or not row.get("id"):
                        continue
                    cid = str(row["id"])
                    cur = cards_by_id.get(cid)
                    if cur is None or int(row.get("upgrade") or 0) < int(cur.get("upgrade") or 0):
                        cards_by_id[cid] = row
                for cid in sorted(cards_by_id):
                    name = str(cards_by_id[cid].get("name") or "").strip()
                    if name:
                        card_id_by_name.setdefault(name, cid)
        except (OSError, ValueError) as e:
            log.warning("master cards.json unreadable: %s", e)
    cat = _MemoryMasterCatalog(idols_by_id, idol_by_sig_id, idol_by_sig_name, cards_by_id, card_id_by_name)
    _MASTER_CATALOG_CACHE[key] = cat
    return cat


def infer_memory_idol_and_plan(
    m: dict,
    *,
    master_dir: Path | None = None,
    loadout_plan: str | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Infer a scraped memory's authoritative `(idol_card_id, idol_name, plan)`, matching Rust
    `crates/gk-produce/src/loadout.rs::infer_memory_idol_and_plan`:
    1. Unique idol signature card (`-ido-` / `signature_card_id` or `signature_card_name`) in `m['cards']`.
    2. Unanimous plan-exclusive cards (non-フリー entries in `master/cards.json`) in `m['cards']`.
    3. Fallback to `m['idol_card_id']`'s master plan, else scraped `m['plan']`, else `loadout_plan`."""
    cat = _memory_master_catalog(master_dir)
    cards = m.get("cards") or []

    # 1. Unique idol signature card in `m["cards"]`.
    sig_idols: dict[str, dict] = {}
    for c in cards:
        if not isinstance(c, dict):
            continue
        base_name = _base_card_name(c.get("name"))
        card_id = str(c.get("id") or "").strip() or (cat.card_id_by_name.get(base_name) if base_name else None)
        matched = None
        if card_id and _card_id_origin(card_id) == "ido":
            matched = cat.idol_by_sig_id.get(card_id)
        if matched is None and card_id:
            matched = cat.idol_by_sig_id.get(card_id)
        if matched is None:
            name = base_name or (str(cat.cards_by_id.get(card_id, {}).get("name") or "").strip() if card_id else "")
            if name:
                matched = cat.idol_by_sig_name.get(name)
        if matched and str(matched.get("plan") or "").strip():
            sig_idols[str(matched.get("id") or "")] = matched
    if len(sig_idols) == 1:
        idol = next(iter(sig_idols.values()))
        idol_id = str(idol.get("id") or "").strip() or m.get("idol_card_id")
        idol_name = str(idol.get("full_name") or "").strip() or m.get("idol_name")
        return idol_id, idol_name, str(idol.get("plan") or "").strip()

    # 2. Unanimous plan-exclusive cards in `m["cards"]`.
    card_plans: set[str] = set()
    for c in cards:
        row = cat.card_row(c)
        if row is not None:
            p = str(row.get("plan") or "").strip()
            if p and p != FREE:
                card_plans.add(p)
    if len(card_plans) == 1:
        return m.get("idol_card_id"), m.get("idol_name"), next(iter(card_plans))

    # 3. Fallback: scraped idol_card_id -> master idol plan, else scraped plan, else loadout plan.
    oid = str(m.get("idol_card_id") or "").strip()
    master_plan = str(cat.idols_by_id.get(oid, {}).get("plan") or "").strip() if oid else ""
    scraped_plan = str(m.get("plan") or "").strip()
    fallback_plan = str(loadout_plan or "").strip()
    return m.get("idol_card_id"), m.get("idol_name"), (master_plan or scraped_plan or fallback_plan or None)


def infer_memory_plan(
    m: dict,
    *,
    master_dir: Path | None = None,
    loadout_plan: str | None = None,
) -> str | None:
    """Authoritative plan inferred for a memory record (matching Rust `resolve_memory`)."""
    return infer_memory_idol_and_plan(m, master_dir=master_dir, loadout_plan=loadout_plan)[2]


def memory_produce_card_plan(m: dict, *, master_dir: Path | None = None) -> str | None:
    """Master plan of the produce card a memory brings into a produce (`None` if unknown)."""
    row = _memory_master_catalog(master_dir).card_row(memory_card(m))
    if row is None:
        return None
    return str(row.get("plan") or "").strip() or None


def _card_key(card: dict) -> tuple[str, bool]:
    name = norm(card.get("name"))
    return name.rstrip("+"), card.get("upgraded", name.endswith("+"))


def _ability_ids(entry: dict) -> list[str]:
    return [a.get("id") if isinstance(a, dict) else a for a in entry.get("abilities", [])]


def _matches_memory(entry: dict, rec: dict) -> bool:
    """Compare SearchReport identity against an inferred inventory record. Never break ties by idx."""
    card = entry.get("card", {})
    actual = memory_card(rec)
    if isinstance(card, str):
        card = {"name": card}
    if not isinstance(card, dict) or not actual.get("name"):
        return False
    if "card" in entry and not (card.get("id") or card.get("name")):
        return False
    if "id" in card and (not card["id"] or card["id"] != actual.get("id")):
        return False
    base, upgraded = _card_key(actual)
    if "name" in card:
        if not isinstance(card["name"], str) or _card_key(card)[0] != base:
            return False
        # A suffix always asserts an upgrade. An explicit flag may qualify an unsuffixed base name.
        if norm(card["name"]).endswith("+") and not upgraded:
            return False
        if "upgraded" not in entry and "upgraded" not in card and _card_key(card)[1] is not upgraded:
            return False
    for source in (entry, card):
        if "upgraded" in source and source["upgraded"] is not upgraded:
            return False
        if "phase" in source and (source["phase"] not in ("ProduceStart", "EndAuditionMid")
                                  or source["phase"] != rec.get("phase")):
            return False
        if "after_midterm" in source:
            if rec.get("phase") not in ("ProduceStart", "EndAuditionMid"):
                return False
            if source["after_midterm"] is not (rec["phase"] == "EndAuditionMid"):
                return False
    if "idol_card_id" in entry and (not entry["idol_card_id"] or entry["idol_card_id"] != rec.get("idol_card_id")):
        return False
    if "abilities" in entry:
        if not isinstance(entry["abilities"], list):
            return False
        expected, owned = _ability_ids(entry), _ability_ids(rec)
        if not all(isinstance(a, str) and a for a in expected + owned) or sorted(expected) != sorted(owned):
            return False
    return True


def resolve_memories(entries: list, inventory: list[dict], *, master_dir: Path | None = None) -> list[dict]:
    """Return current inventory rows in slot order. Call plan_problems before using the result."""
    owned = {}
    for row in inventory:
        idx = row.get("idx")
        if type(idx) is not int or idx < 0 or idx in owned:
            raise ValueError(f"missing or duplicate inventory memory index {idx}")
        iid, name, plan = infer_memory_idol_and_plan(row, master_dir=master_dir)
        owned[idx] = dict(row, idol_card_id=iid, idol_name=name, plan=plan)
    selected = []
    for entry in entries:
        if type(entry) is int:
            entry = {"idx": entry}
        if not isinstance(entry, dict):
            raise ValueError("invalid loadout memory")
        idx = entry.get("idx")
        if entry.keys() <= {"idx", "plan"}:
            matches = [owned[idx]] if type(idx) is int and idx in owned else []
        else:
            if not entry.keys() & {"card", "idol_card_id", "abilities", "phase", "after_midterm", "upgraded"}:
                raise ValueError(f"unrecognized identity for memory #{idx}")
            matches = [m for m in owned.values() if _matches_memory(entry, m)]
        if len(matches) != 1:
            raise ValueError(f"memory #{idx} has {len(matches)} matches in memories.json (expected exactly one)")
        selected.append(matches[0])
    return selected


def memory_snapshot(rec: dict, entry: dict | int) -> dict:
    """Freeze the selected identity in Rust's OwnedMemory shape, retaining custom picks."""
    saved = entry if isinstance(entry, dict) else {}
    card = memory_card(rec)
    original = saved.get("card")
    bound = dict(original) if isinstance(original, dict) else {}
    bound["name"] = _base_card_name(card["name"]) + ("+" if _card_key(card)[1] else "")
    if card.get("id"):
        bound["id"] = card["id"]
    if rec.get("phase"):
        bound["after_midterm"] = rec["phase"] == "EndAuditionMid"
    snapshot = dict(saved, idx=rec["idx"], card=bound, plan=rec["plan"], abilities=_ability_ids(rec))
    for key in ("phase", "idol_card_id", "idol_name"):
        if rec.get(key):
            snapshot[key] = rec[key]
    return snapshot


def load_winner(path: Path, inventory_dir: Path, *, master_dir: Path | None = None) -> Winner:
    """The loadout search's report (`produce_sim --search-loadout --out`, `SearchReport`) joined with the scraped
    inventory. Supports by `supports[].id` (a string list works too), memories by unique identity."""
    rep = json.loads(Path(path).read_text())
    sup_inv = {s.get("id"): s for s in json.loads((inventory_dir / "supports.json").read_text())["supports"]}
    notes: list[str] = []
    sups = []
    for s in rep.get("supports") or []:
        sid = s if isinstance(s, str) else s.get("id")
        rec = sup_inv.get(sid)
        if rec is None:
            notes.append(f"support {sid} is not in supports.json")
            rec = {"id": sid, "name": None if isinstance(s, str) else s.get("name"),
                   "plan": None if isinstance(s, str) else s.get("plan")}
        sups.append(rec)
    winner = memory_winner(rep, inventory_dir, master_dir=master_dir)
    winner.source = str(path)
    winner.supports = sups
    winner.notes.extend(notes)
    return winner


def memory_winner(rep: dict, inventory_dir: Path, *, master_dir: Path | None = None) -> Winner:
    """Bind only memories. Terminal replay must preserve the recorded support levels."""
    inventory = json.loads((inventory_dir / "memories.json").read_text())["memories"]
    mdir = master_dir if master_dir is not None else _default_master_dir(inventory_dir)
    winner = Winner(str(rep.get("idol") or ""), str(rep.get("plan") or ""), [], [],
                    inventory=inventory, setup=rep)
    try:
        winner.memories = resolve_memories(rep.get("memories") or [], inventory, master_dir=mdir)
    except ValueError as exc:
        winner.notes.append(str(exc))
    return winner


def plan_problems(w: Winner, idol_plan: str, *, master_dir: Path | None = None) -> list[str]:
    """Why this winner must not be written for an idol of `idol_plan` (empty: fine). The plan guard: every
    support, memory, and memory produce card must be the idol's plan or フリー."""
    out = list(w.notes)
    if idol_plan not in PLANS:
        out.append("the idol's plan is unknown")
    if w.plan and idol_plan and w.plan != idol_plan:
        out.append(f"the loadout was searched for {w.plan}, the idol is {idol_plan}")
    if len(w.supports) > 5:
        out.append(f"{len(w.supports)} supports (5 own slots)")
    if len(w.memories) > 4:
        out.append(f"{len(w.memories)} memories (4 slots)")
    ids = [s.get("id") for s in w.supports]
    if len(set(ids)) != len(ids):
        out.append("a support card twice")
    for s in w.supports:
        if not plan_allows(idol_plan, s.get("plan")):
            out.append(f"support {s.get('name') or s.get('id')} is {s.get('plan') or 'of unknown plan'}")
    if len({m["idx"] for m in w.memories}) != len(w.memories):
        out.append("a memory twice")
    entries = w.setup.get("memories") or []
    for i, m in enumerate(w.memories):
        entry = entries[i] if entries else None
        if isinstance(entry, dict) and entry.get("plan") and entry["plan"] != m.get("plan"):
            out.append(f"memory #{m['idx']} is {m.get('plan')}, expected {entry['plan']}")
        if not memory_card(m).get("name"):
            out.append(f"memory #{m.get('idx')} has no produce card")
        m_plan = infer_memory_plan(m, master_dir=master_dir)
        if not plan_allows(idol_plan, m_plan):
            out.append(f"memory #{m.get('idx')} ({memory_card(m).get('name')}) is "
                       f"{m_plan or 'of unknown plan'}")
        pc_plan = memory_produce_card_plan(m, master_dir=master_dir)
        if not plan_allows(idol_plan, pc_plan):
            out.append(f"memory #{m.get('idx')} produce card {memory_card(m).get('name')} is {pc_plan}")
    return out


def memory_card(m: dict) -> dict:
    """The card a memory brings into a produce: `produce: true`, else the first (loadout.rs rule)."""
    cards = m.get("cards") or []
    return next((c for c in cards if c.get("produce")), cards[0] if cards else {})


# ───────────────────────────── scene helpers (pure) ─────────────────────────────

_n = norm
E = El


def els(scene: dict, kinds=("text", "button", "icon")) -> list[El]:
    return [e for e in View.parse(scene).elements if e.kind in kinds and e.text.strip()]


def find(scene: dict, pred: Callable[[str], bool], kinds=("text", "button", "icon")) -> list[El]:
    return [e for e in els(scene, kinds) if pred(_n(e.text))]


def first(found: list[El]) -> El | None:
    return min(found, key=lambda e: (e.cy, e.cx)) if found else None


PRESET_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[/／]\s*(\d{1,2})(?!\d)")
SETUP_PRESET_CUES = (
    "サポート選択",
    "サポートカード選択",
    "メモリー選択",
    "サポートカード編成",
    "メモリー編成",
)


def _is_setup_preset_screen(scene: dict) -> bool:
    """True when `scene` carries a step 2 / step 3 preset-screen cue (matching Rust `is_setup_preset_screen`)."""
    return any(
        any(cue in _n(e.text) for cue in SETUP_PRESET_CUES)
        for e in els(scene, ("button", "text", "icon"))
    )


def _challenge_step_ready(scene: dict, *, require_preset: bool) -> bool:
    """True when `scene` shows the Challenge panel and (on preset steps 2–3) a readable preset counter."""
    if challenge_anchor(scene) is None:
        return False
    if require_preset or _is_setup_preset_screen(scene):
        return preset_counter(scene) is not None
    return True


def preset_counter(scene: dict) -> tuple[E, int, int] | None:
    """The saved-formation counter (「三20/20」) on steps 2 and 3: the left-half element reading n/total."""
    return view_preset_counter(View.parse(scene))


def view_preset_counter(view: View) -> tuple[El, int, int] | None:
    """Reject conflicting counters, including two superimposed carousel pages."""
    hits = []
    for e in view.elements:
        if e.kind not in ("button", "text", "icon") or "親" in e.text or "レンタル" in e.text:
            continue
        if e.cx >= 0.5 or not 0.3 < e.cy < 0.8:
            continue
        for m in PRESET_RE.finditer(_n(e.text)):
            current, total = map(int, m.groups())
            if 1 <= current <= total and 2 <= total <= 50:
                hits.append((e, current, total))
    return hits[0] if len(hits) == 1 else None


@dataclass(frozen=True)
class SlotGrid:
    cells: tuple[tuple[float, float, float, float], ...]  # x0, y0, x1, y1 per slot, reading order
    counter: El
    reset: El
    omakase: El

    @property
    def anchors(self) -> tuple[El, El, El]:
        return self.counter, self.reset, self.omakase

    def centre(self, i: int) -> tuple[float, float]:
        x0, y0, x1, y1 = self.cells[i]
        return (x0 + x1) / 2, (y0 + y1) / 2


def setup_slot_grid(scene: dict, memory: bool) -> SlotGrid | None:
    """Slots of a step 2 / step 3 formation, from anchors: the preset counter (top left; the grid starts under
    it), リセット (the grid ends above it) and おまかせ (its right edge is the grid's). Supports: 3 × 2 (the sixth,
    bottom right, is the rental slot); memories: 2 × 2."""
    return view_slot_grid(View.parse(scene), memory)


def view_slot_grid(view: View, memory: bool) -> SlotGrid | None:
    pc = view_preset_counter(view)
    controls = [e for e in view.elements if e.kind in ("button", "text")]
    resets = [e for e in controls if _n(e.text) == "リセット"]
    autos = [e for e in controls if "おまかせ" in _n(e.text)]
    if not pc or len(resets) != 1 or len(autos) != 1:
        return None
    reset, omakase = resets[0], autos[0]
    if not (pc[0].x1 < reset.cx < omakase.cx and max(reset.y0, omakase.y0) < min(reset.y1, omakase.y1)):
        return None
    left, top, right, bottom = pc[0].x0, pc[0].y1, omakase.x1, reset.y0
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1 and right - left > 0.5 and 0.08 < bottom - top < 0.4):
        return None
    cols, rows = (2, 2) if memory else (3, 2)
    cw, rh = (right - left) / cols, (bottom - top) / rows
    cells = tuple((left + c * cw, top + r * rh, left + (c + 1) * cw, top + (r + 1) * rh)
                  for r in range(rows) for c in range(cols))
    return SlotGrid(cells, pc[0], reset, omakase)


EMPTY_SLOT = {"+", "＋", "×", "x", "X"}


def slot_is_empty(scene: dict, grid: SlotGrid, i: int) -> bool:
    """True when slot `i` shows only a centered empty-slot `+`/`×` marker (not a card's `+` upgrade badge or
    art OCR noise inside a populated slot)."""
    x0, y0, x1, y1 = grid.cells[i]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = x1 - x0, y1 - y0
    inside = [e for e in els(scene, ("button", "text", "icon")) if x0 <= e.cx <= x1 and y0 <= e.cy <= y1]
    if not inside:
        return False
    markers = [e for e in inside if _n(e.text).split("メ")[0].strip() in EMPTY_SLOT]
    if not markers or len(markers) != len(inside):
        return False
    return any(abs(e.cx - cx) <= 0.25 * w and abs(e.cy - cy) <= 0.25 * h for e in markers)


# Challenge panel (steps 1–3: 「通常・SPレッスン上限 合計 +N」; step 4: compact 「合計 +N」) + slots 1 2 3 to its right.
_CHALLENGE_ICON_GLYPHS_RE = re.compile(r"[①-⑳↑⇑⬆^∧△▲○◎●⊕]")
TOTAL_RE = re.compile(r"合[計叶]?\D{0,3}[+＋]\s*(\d{1,3})(?![\d.%])")
_SETUP_STEP_TITLE_RE = re.compile(r"(?:[1-4][.．]|開始確認|アイドル選択|サポート|メモリー)")


def _clean_challenge_total_text(text: str | None) -> str:
    """Strip circled-digit / arrow icon glyphs before NFKC (so `④` is not folded to `4`), then run
    `ocr_norm.strip_icon_glyphs` (handling leading `P合計 +90`, `🏡 合計+0`, etc.) and OCR normalization."""
    raw = _CHALLENGE_ICON_GLYPHS_RE.sub("", text or "")
    return _n(ocr_norm.strip_icon_glyphs(raw, strip_p=True))


def _parse_challenge_total(text: str | None) -> int | None:
    m = TOTAL_RE.search(_clean_challenge_total_text(text))
    return int(m.group(1)) if m else None


def _is_cap_panel(t: str) -> bool:
    return "上限" in t and ("合" in t or "+" in t)


def _is_compact_total_panel(text: str | None) -> bool:
    """Compact 「合計 +N」 Challenge P-item badge (e.g. `4.開始確認`: `④合計 +90`, `P合計 +90`, `合計④）+90`)."""
    cleaned = _clean_challenge_total_text(text).lstrip("()（）・·.:")
    return bool(TOTAL_RE.fullmatch(cleaned))


def _has_conflicting_non_setup_header(scene: dict) -> bool:
    """True when the scene visibly belongs to a picker or non-setup screen."""
    if find(scene, lambda t: "アイテム選択" in t or "キャンセル確認" in t, ("button", "text")):
        return True
    top_btns = [
        _n(e.text) for e in els(scene, ("button",))
        if e.y0 < 0.08 and e.x0 < 0.4 and len(_n(e.text)) >= 2
    ]
    return bool(top_btns) and not any(_SETUP_STEP_TITLE_RE.search(t) for t in top_btns)


def is_setup_step_screen(scene: dict, *, memory: bool) -> bool:
    """True only when `scene` is the settled step 2 (support) or step 3 (memory) formation screen."""
    if View.parse(scene).dialog is not None or _has_conflicting_non_setup_header(scene):
        return False
    if setup_slot_grid(scene, memory=memory) is None:
        return False
    want_kw = "メモリー" if memory else "サポート"
    other_kw = "サポート" if memory else "メモリー"
    has_want = False
    for e in els(scene, ("button", "text")):
        t = _n(e.text)
        is_header = e.cy < 0.15
        if is_header and ("アイドル選択" in t or "開始確認" in t):
            return False
        if other_kw in t and (is_header or "編成" in t):
            return False
        if want_kw in t and (is_header or "編成" in t):
            has_want = True
    return has_want


@dataclass(frozen=True)
class ChallengePanel:
    anchor: E
    total: int | None
    slots: tuple[tuple[float, float], ...]  # centres of slots 1..3


def challenge_anchor(scene: dict) -> E | None:
    """The 「通常・SPレッスン上限 合計 +N」 panel of setup steps 1–3, or the compact primary
    「合計 +N」 (`N > 0`) Challenge badge on `4.開始確認`."""
    cap = first([e for e in find(scene, _is_cap_panel, ("button",)) if 0.3 < e.cy < 0.8])
    if cap is not None:
        return cap
    if _has_conflicting_non_setup_header(scene):
        return None
    return first([
        e for e in els(scene, ("button",))
        if e.state == "primary"
        and 0.25 < e.cy < 0.6
        and 0.2 <= e.x0 and e.x1 <= 0.72
        and _is_compact_total_panel(e.text)
        and (_parse_challenge_total(e.text) or 0) > 0
    ])


_CHALLENGE_BADGE_RE = re.compile(r"^[①-⑳↑⇑⬆+＋^∧△▲○◎●⊕]?[+＋]?(?:10|20|30|40|50)$")
_CHALLENGE_BADGE_CURRENCY_MISREAD_RE = re.compile(r"^[$＄¥￥](10|20|30|40|50)$")
_CHALLENGE_BADGE_SANITIZE_DISQUALIFIERS: tuple[str, ...] = (
    "購入", "課金", "ショップ", "ガシャ", "ガチャ", "ジュエル", "有償",
    "AP回復", "リアルマネー", "決済", "円", "USD", "JPY",
)


def _challenge_badge_misread_band(scene: dict) -> tuple[float, float, float, float] | None:
    """Anchor-derived `(x0, y0, x1, y1)` band of equipped Challenge P-item slot badges where OCR can
    misread the circled `↑` icon in `↑10`..`↑50` as `$`/`¥` (e.g. `$30`), or `None` outside a verified
    dialog-free Challenge P-item picker / setup panel. Strictly fail-closed on dialogs or billing cues."""
    raw_els = scene.get("elements") or ()
    if any(isinstance(e, dict) and e.get("kind") == "dialog" for e in raw_els):
        return None
    for e in raw_els:
        if not isinstance(e, dict):
            continue
        raw_t = str(e.get("text") or "")
        nt = _n(raw_t)
        if any(q in raw_t or q in nt for q in _CHALLENGE_BADGE_SANITIZE_DISQUALIFIERS):
            return None
    if challenge_picker(scene) is not None:
        cap_el = first([
            e for e in els(scene, ("text", "button"))
            if "通常" in _n(e.text) and "上限" in _n(e.text)
        ])
        if cap_el is not None:
            total_el = first([
                e for e in els(scene, ("text", "button"))
                if _parse_challenge_total(e.text) is not None
                and abs(e.cx - cap_el.cx) < 0.15
                and 0.0 <= e.y0 - cap_el.y0 < 0.08
            ])
            if total_el is not None:
                return (0.0, cap_el.y0 - 0.01, min(cap_el.x0, total_el.x0) + 0.01, total_el.y1 + 0.025)
    anchor = challenge_anchor(scene)
    if anchor is not None:
        return (anchor.x1 - 0.01, anchor.y0 - 0.015, 1.0, anchor.y1 + 0.025)
    return None


def _box_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0.0 else 0.0


def _item_tile_boxes_from_raw(raw_els: list[Any] | tuple[Any, ...]) -> list[tuple[float, float, float, float]]:
    boxes: list[tuple[float, float, float, float]] = []
    for e in raw_els:
        if not isinstance(e, dict) or e.get("kind") != "tile":
            continue
        if (e.get("class") or e.get("tile_class")) != "item":
            continue
        box = e.get("box")
        if box and len(box) == 4:
            boxes.append((float(box[0]), float(box[1]), float(box[2]), float(box[3])))
    return boxes


def _challenge_badge_currency_replacement(
    raw_text: str,
    kind: str,
    box: Any,
    band: tuple[float, float, float, float],
    *,
    state: str = "",
    item_tiles: list[tuple[float, float, float, float]] | tuple[tuple[float, float, float, float], ...] = (),
) -> str | None:
    """Return `↑N` when `(raw_text, kind, box)` is an equipped Challenge P-item slot badge whose
    leading `↑` icon was misread as `$`/`¥` inside `band`, else `None`.

    Allows `kind in ("text", "icon")`, or `kind == "button"` ONLY when `state == "dim"` AND the
    box overlaps a detected `tile` (`class == "item"`) with IoU >= 0.5 (the perception detector
    occasionally classifies an equipped Challenge slot thumbnail square as a dim button)."""
    if not box or len(box) != 4:
        return None
    bx = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    if kind == "button":
        if state != "dim" or not any(_box_iou(bx, tb) >= 0.5 for tb in item_tiles):
            return None
    elif kind not in ("text", "icon"):
        return None
    if any(ch in raw_text for ch in (",", ".", "円")):
        return None
    m = _CHALLENGE_BADGE_CURRENCY_MISREAD_RE.match(re.sub(r"\s+", "", raw_text))
    if m is None:
        return None
    bx0, by0, bx1, by1 = band
    x0, y0, w, h = bx
    x1, y1 = x0 + w, y0 + h
    if not (bx0 <= x0 and x1 <= bx1 and by0 <= y0 and y1 <= by1):
        return None
    return f"↑{m.group(1)}"


def sanitize_challenge_badge_view(view: View) -> View:
    """Pure, fail-closed copy of `view` rewriting verified Challenge P-item slot-badge `$30`/`¥30`
    OCR misreads to `↑30` so `ProduceGuard` does not false-positive on `price_jpy`."""
    if view.dialog is not None:
        return view
    if not any(
        e.kind in ("text", "icon", "button")
        and _CHALLENGE_BADGE_CURRENCY_MISREAD_RE.match(re.sub(r"\s+", "", e.text or ""))
        for e in view.elements
    ):
        return view
    scene = {
        "ts": view.ts,
        "elements": [
            {
                "kind": e.kind,
                "box": list(e.box),
                "text": e.text,
                "state": e.state,
                **({"class": e.tile_class} if e.tile_class else {}),
            }
            for e in view.elements
        ],
    }
    band = _challenge_badge_misread_band(scene)
    if band is None:
        return view
    item_tiles = [
        (float(e.box[0]), float(e.box[1]), float(e.box[2]), float(e.box[3]))
        for e in view.elements
        if e.kind == "tile" and e.tile_class == "item" and len(e.box) == 4
    ]
    changed = False
    new_els: list[El] = []
    for e in view.elements:
        repl = _challenge_badge_currency_replacement(
            e.text or "", e.kind, e.box, band, state=e.state, item_tiles=item_tiles
        )
        if repl is not None:
            changed = True
            new_els.append(El(e.kind, e.box, repl, e.state, e.badge, e.tile_class, e.score, e.ref))
        else:
            new_els.append(e)
    return View(elements=new_els, ts=view.ts, size=view.size) if changed else view


def sanitize_challenge_badge_scene(scene: Any) -> Any:
    """Pure, fail-closed copy of a raw scene dict (or `View`) rewriting verified Challenge P-item
    slot-badge `$30`/`¥30` OCR misreads to `↑30`."""
    if isinstance(scene, View):
        return sanitize_challenge_badge_view(scene)
    if not isinstance(scene, dict):
        return scene
    raw_els = scene.get("elements")
    if not raw_els:
        return scene
    if not any(
        isinstance(e, dict)
        and e.get("kind") in ("text", "icon", "button")
        and _CHALLENGE_BADGE_CURRENCY_MISREAD_RE.match(re.sub(r"\s+", "", str(e.get("text") or "")))
        for e in raw_els
    ):
        return scene
    band = _challenge_badge_misread_band(scene)
    if band is None:
        return scene
    item_tiles = _item_tile_boxes_from_raw(raw_els)
    changed = False
    new_els = []
    for e in raw_els:
        if isinstance(e, dict):
            repl = _challenge_badge_currency_replacement(
                str(e.get("text") or ""),
                str(e.get("kind") or ""),
                e.get("box"),
                band,
                state=str(e.get("state") or ""),
                item_tiles=item_tiles,
            )
            if repl is not None:
                changed = True
                new_els.append({**e, "text": repl})
                continue
        new_els.append(e)
    return {**scene, "elements": new_els} if changed else scene


def _extract_slot_squares(mask: np.ndarray, side: float) -> list[tuple[float, float]]:
    """Extract candidate slot squares `(centre_px, width_px)` from a 1D boolean column mask."""
    runs: list[tuple[int, int]] = []
    start = None
    for x, d in enumerate(np.append(mask, False)):
        if d and start is None:
            start = x
        elif not d and start is not None:
            runs.append((start, x - 1))
            start = None
    # merge breaks of a few px (the + and highlights), then split runs that span several slots
    merged: list[list[int]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= 0.1 * side:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    squares: list[tuple[float, float]] = []  # (centre px, width px)
    for a, b in merged:
        n = round((b - a + 1) / (side * 1.16))
        if n < 1 or n > 3:
            continue
        wd = (b - a + 1) / n
        squares += [(a + wd * (k + 0.5), wd) for k in range(n)]
    return [q for q in squares if 0.6 * side < q[1] < 1.5 * side]


def _centres_from_squares(
    squares: list[tuple[float, float]], x_from: int, w: int, cy: float, *, anchor_right: bool
) -> tuple[tuple[float, float], ...] | None:
    if not squares or len(squares) > 3:
        return None
    pitch = (float(np.median(np.diff([q[0] for q in squares]))) if len(squares) > 1
             else squares[0][1] * 1.16)
    if anchor_right:
        # Empty slots sit on the right (slots fill from the left: the last empty square is slot 3).
        last = squares[-1][0]
        xs = [last - pitch * (len(squares) - 1 - k) for k in range(len(squares))]
        if any(abs(a - b[0]) > 0.25 * pitch for a, b in zip(xs, squares)):
            return None
        centres = [last - pitch * (2 - k) for k in range(3)]
    else:
        # Equipped slots sit on the left (slots fill from the left: the first equipped square is slot 1).
        first_c = squares[0][0]
        xs = [first_c + pitch * k for k in range(len(squares))]
        if any(abs(a - b[0]) > 0.25 * pitch for a, b in zip(xs, squares)):
            return None
        centres = [first_c + pitch * k for k in range(3)]
    if centres[0] < 0 or (x_from + centres[2]) / w > 1.0:
        return None
    return tuple(((x_from + c) / w, cy) for c in centres)


def challenge_slots_from_frame(
    frame: np.ndarray, anchor: E, *, allow_empty: bool = True
) -> tuple[tuple[float, float], ...] | None:
    """The three Challenge slot centres from the frame, when OCR found no slot numbers or equipped badges.
    An empty slot is a dark square right of the panel (median luminance < 80 across the panel's rows; slots
    fill from the left, so empty squares are the rightmost ones). An equipped slot is a bright-framed item
    tile (90th-percentile luminance > 170 across the panel's rows; equipped squares are the leftmost ones)."""
    h, w = frame.shape[:2]
    y0, y1 = int(anchor.y0 * h), int(anchor.y1 * h)
    x_from = int((anchor.x1 - 0.005) * w)
    if y1 - y0 < 5 or x_from >= w:
        return None
    roi = frame[y0:y1, x_from:].astype(np.float32).mean(axis=2)
    side = (anchor.y1 - anchor.y0) * h * 0.75  # a slot is about ¾ of the panel's height, in px
    if allow_empty:
        dark = _extract_slot_squares(np.median(roi, axis=0) < 80, side)
        if (centres := _centres_from_squares(dark, x_from, w, anchor.cy, anchor_right=True)) is not None:
            return centres
    bright = _extract_slot_squares(np.percentile(roi, 90, axis=0) > 170, side)
    return _centres_from_squares(bright, x_from, w, anchor.cy, anchor_right=False)


def _equipped_challenge_slots(scene: dict, anchor: E) -> tuple[tuple[float, float], ...] | None:
    """Detect all 3 equipped Challenge P-item slot centres right of `anchor` from scene elements:
    bonus badges (`↑20`/`④20`/`↑30`/`+20`/`+30`, matched before NFKC so `④` is not folded to `4`)
    and detected `tile` items (`class == 'item'`)."""
    scene = sanitize_challenge_badge_scene(scene)
    cands: list[tuple[float, int]] = []  # (cx, priority: 1 for tile/icon/button, 0 for text)
    for raw in scene.get("elements", []):
        box = raw.get("box")
        if not box or len(box) != 4:
            continue
        x0, y0, bw, bh = box
        x1, y1 = x0 + bw, y0 + bh
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if x0 < anchor.x1 - 0.01 or abs(cy - anchor.cy) >= 0.045:
            continue
        if y0 < anchor.y0 - 0.015 or y1 > anchor.y1 + 0.015:
            continue
        kind = raw.get("kind")
        if kind == "tile" and raw.get("class") == "item":
            cands.append((cx, 1))
            continue
        if kind in ("text", "icon", "button"):
            txt = re.sub(r"\s+", "", str(raw.get("text") or ""))
            if _CHALLENGE_BADGE_RE.match(txt):
                cands.append((cx, 1 if kind != "text" else 0))
    if not cands:
        return None
    cands.sort(key=lambda c: c[0])
    clusters: list[list[tuple[float, int]]] = []
    for c in cands:
        if clusters and c[0] - clusters[-1][-1][0] <= 0.05:
            clusters[-1].append(c)
        else:
            clusters.append([c])
    if len(clusters) != 3:
        return None
    xs: list[float] = []
    for grp in clusters:
        hi = [cx for cx, prio in grp if prio > 0]
        xs.append(float(np.mean(hi or [cx for cx, _ in grp])))
    d1, d2 = xs[1] - xs[0], xs[2] - xs[1]
    if not (0.08 <= d1 <= 0.20 and 0.08 <= d2 <= 0.20):
        return None
    if abs(d1 - d2) > 0.25 * max(d1, d2):
        return None
    if xs[0] <= anchor.x1 or xs[2] >= 1.0:
        return None
    return tuple((x, anchor.cy) for x in xs)


def _step4_unset_count(scene: dict, anchor: E) -> int:
    unset = [e for e in els(scene, ("button", "text")) if _n(e.text).startswith("未") and "定" in _n(e.text)
             and abs(e.cy - anchor.cy) < 0.05 and e.x0 > anchor.x1 - 0.01]
    # the button and its caption can both be read: count distinct slots by x
    xs: list[float] = []
    for e in sorted(unset, key=lambda e: e.cx):
        if not xs or e.cx - xs[-1] > 0.05:
            xs.append(e.cx)
    return len(xs)


def challenge_panel(scene: dict, frame: np.ndarray | None = None) -> ChallengePanel | None:
    """The Challenge P-item panel of setup steps 1–3 (empty or equipped) and `4.開始確認` (verified equipped
    `+N > 0` with 3 slots). Slot centres come from:
    1) numbered empty slot buttons that OCR found (「2」「3」; 「1」 is often missed) and the panel's right edge,
    2) equipped slot bonus badges (`↑20`/`④20`/`↑30`/`+20`/`+30`) and `tile` items right of the panel, or
    3) the frame (`challenge_slots_from_frame`: dark empty squares on steps 1–3, or bright-framed equipped
       item tiles)."""
    anchor = challenge_anchor(scene)
    if anchor is None:
        return None
    total = _parse_challenge_total(anchor.text)
    if not _is_cap_panel(_n(anchor.text)):
        if total is None or total <= 0 or _step4_unset_count(scene, anchor) > 0:
            return None
        slots = _equipped_challenge_slots(scene, anchor)
        if slots is None and frame is not None:
            slots = challenge_slots_from_frame(frame, anchor, allow_empty=False)
        return ChallengePanel(anchor, total, slots) if slots else None
    found: dict[int, E] = {}
    for e in els(scene, ("button",)):
        t = _n(e.text)
        if t in ("1", "2", "3") and abs(e.cy - anchor.cy) < 0.04 and e.x0 > anchor.x1 - 0.01:
            found.setdefault(int(t), e)
    if not found:
        slots = _equipped_challenge_slots(scene, anchor)
        if slots is None and frame is not None:
            slots = challenge_slots_from_frame(frame, anchor)
        return ChallengePanel(anchor, total, slots) if slots else None
    gaps, widths = [], []
    for k, e in found.items():
        widths.append(e.w)
        gaps.append((e.x0 - anchor.x1 - (k - 1) * e.w) / k)
    w, g = float(np.median(widths)), float(np.median(gaps))
    if g <= 0 or w <= 0.03:
        return None
    cy = float(np.median([e.cy for e in found.values()]))
    slots = tuple((found[k].cx, found[k].cy) if k in found else (anchor.x1 + k * g + (k - 1) * w + w / 2, cy)
                  for k in (1, 2, 3))
    if slots[2][0] > 1.0:
        return None
    return ChallengePanel(anchor, total, slots)


def step4_empty_challenge_slots(scene: dict) -> int | None:
    """「4. 開始確認」 shows the Challenge slots read-only: how many read 「未設定」 (OCR 「未股定」), next to the
    「合計」 panel. None when the panel is not found."""
    anchor = first([
        e for e in els(scene, ("button", "text"))
        if 0.25 < e.cy < 0.6 and _parse_challenge_total(e.text) is not None
    ])
    if anchor is None:
        return None
    unset = _step4_unset_count(scene, anchor)
    if unset == 0 and (_parse_challenge_total(anchor.text) or 0) <= 0:
        return 3
    return unset


# Challenge picker
CHALLENGE_ITEMS: dict[str, tuple[str, int]] = {  # name → (stat or family, 通常・SPレッスン上限 +N)
    "メイクアップミラー": ("vi", 30), "ポータブルスピーカー": ("da", 30), "ボイスレコーダー": ("vo", 30),
    "はつぼし手鏡（紫）": ("parameter_buff", 30), "プロデュース本（紫）": ("lesson_buff", 30),
    "初星チャーム（黄）": ("review", 30), "アイドルレポ（赤）": ("card_play_aggressive", 30),
    "イヤリング（水色）": ("concentration", 30), "業界レポ（水色）": ("full_power", 30),
    "初星名刺ケース（橙）": ("every3", 30), "初星名刺ケース（白）": ("every3", 30), "初星名刺ケース（黒）": ("every3", 30),
    "ビジュアルの教科書": ("vi", 20), "ダンスの教科書": ("da", 20), "ボーカルの教科書": ("vo", 20),
}


def challenge_lesson_limit(items: Iterable[str]) -> int:
    """Total lesson cap from distinct equipped Challenge items with known effects."""
    bonuses = [CHALLENGE_ITEMS[name][1] for name in dict.fromkeys(items) if name in CHALLENGE_ITEMS]
    return sum(bonuses[:3])


_MASTER_CHALLENGE: list[str] | None = None


def challenge_names() -> list[str]:
    """Every Challenge P-item name in the master (`<data>/master/items.json`, ids with 「challenge」, without the
    generic 名刺ケース rows), plus CHALLENGE_ITEMS. The account owns more than CHALLENGE_ITEMS lists (e.g.
    プロデュース本（緑）), and snapping to that short list misread them."""
    global _MASTER_CHALLENGE
    if _MASTER_CHALLENGE is None:
        names: list[str] = []
        try:
            from gk.config import Config
            items = json.loads((Config().data / "master" / "items.json").read_text())
            names = [it["name"] for it in items if "challenge" in str(it.get("id", "")) and it.get("name") != "名刺ケース"]
        except (OSError, ValueError, KeyError) as e:
            log.warning("master Challenge items unreadable: %s", e)
        _MASTER_CHALLENGE = list(dict.fromkeys([*CHALLENGE_ITEMS, *names]))
    return _MASTER_CHALLENGE


def snap_challenge_name(text: str | None) -> str | None:
    t = _n(text).replace("(", "（").replace(")", "）")
    if not t:
        return None
    best = max(challenge_names(), key=lambda n: difflib.SequenceMatcher(None, t, _n(n).replace("(", "（").replace(")", "）")).ratio())
    r = difflib.SequenceMatcher(None, t, _n(best).replace("(", "（").replace(")", "）")).ratio()
    return best if r >= 0.6 else None


def _is_cancel_text(t: str) -> bool:
    return "キャンセル" in t and "確認" not in t


def _is_confirm_text(t: str) -> bool:
    return t in ("決定", "→決定") or ("決定" in t and len(t) <= 6)


def picker_footer_buttons(scene: dict) -> tuple[E | None, E | None]:
    """Return `(cancel, confirm)` for a 2-button setup picker footer (`× キャンセル` left, `→ 決定` right).

    Prefers standalone non-merged button elements (`w < 0.55`, short label, not containing both buttons), then
    standalone text elements. When perception merges the bottom row and/or both footer buttons into one wide box
    (e.g. `ボーカル上昇 通常・SPレッスン上限 X キャンセル 決定`), derives the left/right pill sub-boxes from that
    detected anchor box instead of returning the wide merged box whose centre sits between the two pills.
    """
    standalone_cancel = first([
        e for e in els(scene, ("button",))
        if _is_cancel_text(_n(e.text)) and "決定" not in _n(e.text) and e.w < 0.55 and len(_n(e.text)) <= 10
    ]) or first([
        e for e in els(scene, ("text",))
        if _is_cancel_text(_n(e.text)) and "決定" not in _n(e.text) and e.w < 0.55 and len(_n(e.text)) <= 7
    ])
    standalone_confirm = first([
        e for e in els(scene, ("button",))
        if _is_confirm_text(_n(e.text)) and "キャンセル" not in _n(e.text) and e.w < 0.55
    ]) or first([
        e for e in els(scene, ("text",))
        if _is_confirm_text(_n(e.text)) and "キャンセル" not in _n(e.text) and e.w < 0.55
    ])

    cancel = standalone_cancel
    confirm = standalone_confirm
    if cancel is not None and confirm is not None:
        return cancel, confirm

    merged = first([
        e for e in els(scene, ("button", "text"))
        if "確認" not in _n(e.text)
        and e.cy >= 0.75
        and e.w >= 0.55
        and ("キャンセル" in _n(e.text) or "決定" in _n(e.text))
    ])
    if merged is not None:
        mt = _n(merged.text)
        mh = merged.y1 - merged.y0
        # When the merged box also swallowed the partially-occluded list row above the footer pills,
        # the pills sit along the bottom of the box (`y1`), occupying ~58% of its height.
        pill_h = mh * 0.58 if (mh > 0.075 or len(mt) > 12) else mh
        py0 = merged.y1 - pill_h
        py1 = merged.y1
        inset = 0.08 * merged.w if merged.w > 0.75 else 0.0
        gap = 0.02 * merged.w
        if cancel is None and "キャンセル" in mt:
            cancel = El.from_xyxy("button", merged.x0 + inset, py0, merged.cx - gap, py1, "キャンセル", merged.state)
        if confirm is None and "決定" in mt:
            confirm = El.from_xyxy("button", merged.cx + gap, py0, merged.x1 - inset, py1, "決定", merged.state)

    return cancel, confirm


def _challenge_picker_rows(scene: dict, heading: E, cancel: E) -> list[E]:
    """List rows between `heading` and `cancel` on the Challenge P-item picker.

    Combines `button` rows (excluding any merged footer button) with any non-overlapping `text` rows:
    on DMM / x11 reads perception often emits only the currently-selected highlighted row as a `button`
    while emitting the remaining visible rows as `text` elements. Left-column `text` effect lines that
    do not vertically overlap a `button` row are clustered by vertical proximity into one row per card,
    keeping a margin above `cancel.y0` so a partially-occluded row behind the floating footer buttons
    is not included.
    """
    def _is_row_text(t: str) -> bool:
        return ("ライバル" in t or "上昇" in t) and "キャンセル" not in t and "決定" not in t

    btn_rows = sorted(
        [
            e for e in els(scene, ("button",))
            if _is_row_text(_n(e.text))
            and e.y0 >= heading.y1 - 0.005
            and e.y1 <= cancel.y0 + 0.005
            and e.cx < 0.6
        ],
        key=lambda e: e.cy,
    )

    text_els = sorted(
        [
            e for e in els(scene, ("text",))
            if _is_row_text(_n(e.text))
            and e.y0 >= heading.y1 - 0.005
            and e.y1 <= cancel.y0 - 0.02
            and e.cx < 0.6
            and not any(b.y0 - 0.015 <= e.cy <= b.y1 + 0.015 for b in btn_rows)
        ],
        key=lambda e: e.cy,
    )
    clusters: list[list[E]] = []
    for e in text_els:
        if clusters and abs(e.cy - clusters[-1][-1].cy) <= 0.055:
            clusters[-1].append(e)
        else:
            clusters.append([e])
    text_rows = [
        El.from_xyxy(
            "text",
            min(x.x0 for x in grp),
            min(x.y0 for x in grp),
            max(x.x1 for x in grp),
            max(x.y1 for x in grp),
            " ".join(x.text for x in grp),
        )
        for grp in clusters
    ]
    return sorted(btn_rows + text_rows, key=lambda e: e.cy)


def challenge_picker(scene: dict) -> dict | None:
    """The Challenge P-item picker: `{heading, cancel, confirm, rows, selected}`. Rows are the list items with
    an effect line (each row reads 「… ライバルのスコア」) between the heading 「チャレンジPアイテム選択」 and the
    キャンセル / 決定 bar; `selected` is the item named in the detail panel (above the heading), snapped to the
    known Challenge items, or None (「…選択されていません」)."""
    heading = first(find(scene, lambda t: "アイテム選択" in t or ("チャレンジ" in t and "選択" in t and "されて" not in t)))
    cancel, confirm = picker_footer_buttons(scene)
    if heading is None or cancel is None:
        return None
    rows = _challenge_picker_rows(scene, heading, cancel)

    def _in_detail_panel(e: E) -> bool:
        return (
            e.y1 <= heading.y0
            and e.y0 > 0.13
            and e.cx > 0.3
            and e.w < 0.8
            and "上限" not in e.text
            and "+" not in e.text
            and "【" not in e.text
        )

    panel = [e for e in els(scene, ("text", "icon")) if _in_detail_panel(e)]
    snapped = [
        e for e in sorted(panel, key=lambda e: (e.cy, e.cx))
        if snap_challenge_name(e.text) is not None
    ]
    if not snapped:
        snapped = sorted(
            [
                e for e in els(scene, ("button",))
                if _in_detail_panel(e) and snap_challenge_name(e.text) is not None
            ],
            key=lambda e: (e.cy, e.cx),
        )
    name = snapped[0] if snapped else first(panel)
    return {"heading": heading, "cancel": cancel, "confirm": confirm, "rows": rows,
            "selected": snap_challenge_name(name.text) if name else None,
            "selected_text": name.text if name else None}


def _top_challenge_target(recommended: list[str], stat_order: list[str], exclude: list[str]) -> str | None:
    """Highest-priority Challenge P-item in `choose_challenge_items` order not in `exclude`.
    If this item is present in the current slot, it is guaranteed to be chosen regardless of any other rows."""
    order = list(recommended)
    order += [n for s in stat_order for n, (k, c) in CHALLENGE_ITEMS.items() if k == s and c == 30]
    order += [n for n, (_, c) in CHALLENGE_ITEMS.items() if c == 30]
    order += [n for s in stat_order for n, (k, c) in CHALLENGE_ITEMS.items() if k == s and c == 20]
    for name in order:
        if name not in exclude:
            return name
    return None


def choose_challenge_items(owned: list[str], recommended: list[str], stat_order: list[str],
                           exclude: list[str] = (), n: int = 3) -> list[str]:
    """`n` distinct owned items not in `exclude`: the master recommendation first (`recommend_challenge_p_items`,
    in order), then +30 stat items in the idol's stat order, other +30 items, the textbooks (+20) in stat order,
    then any other owned item in list order."""
    # POLICY[LOADOUT-01] Prefer recommendations, then cap and stat order among owned items.
    order = list(recommended)
    order += [n for s in stat_order for n, (k, c) in CHALLENGE_ITEMS.items() if k == s and c == 30]
    order += [n for n, (_, c) in CHALLENGE_ITEMS.items() if c == 30]
    order += [n for s in stat_order for n, (k, c) in CHALLENGE_ITEMS.items() if k == s and c == 20]
    order += list(owned)
    out: list[str] = []
    for name in order:
        if name in owned and name not in out and name not in exclude:
            out.append(name)
    return out[:n]


# Support / memory pickers
PAGE_RE = re.compile(r"^([12])[/／1l|I]([12])$")
PAGE_STRICT_RE = re.compile(r"^([12])[/／]([12])$")


def page_indicator(scene: dict) -> E | None:
    """The header's page indicator (「1/2」, OCR 「212」), centred under the header: anchors the list band and
    the page arrows. Prefers a `text` element; falls back to an `icon`/`button` wrapper (whose box can extend
    upward over empty header space while its bottom edge `y1` still hugs the `1/2` label). Restricted below the
    top stat bar (`y > 0.25`) and prefers an explicit `/` over OCR-confused digits so a Dance stat like `212`
    cannot masquerade as `2/2`."""
    found = [e for e in els(scene, ("text",))
             if PAGE_RE.match(_n(e.text)) and 0.4 < e.cx < 0.6 and 0.25 < e.cy < 0.6]
    if found:
        strict = [e for e in found if PAGE_STRICT_RE.match(_n(e.text))]
        return first(strict or found)
    fallback = [e for e in els(scene, ("icon", "button"))
                if PAGE_RE.match(_n(e.text)) and 0.4 < e.cx < 0.6 and 0.25 < e.y1 < 0.6]
    strict_fb = [e for e in fallback if PAGE_STRICT_RE.match(_n(e.text))]
    pi = first(strict_fb or fallback)
    if pi is None:
        return None
    x0, y0, x1, y1 = pi.x0, pi.y0, pi.x1, pi.y1
    if y1 - y0 > 0.05:
        y0 = y1 - 0.03
    if x1 - x0 > 0.11:
        cx = (x0 + x1) / 2
        x0, x1 = cx - 0.052, cx + 0.052
    return El.from_xyxy(pi.kind, x0, y0, x1, y1, pi.text, pi.state)


def support_header_name(scene: dict) -> str | None:
    """The selected support card's name: the line right above the 「獲得」 tag in the header."""
    tag = first([e for e in find(scene, lambda t: t == "獲得") if e.cy < 0.35 and e.cx < 0.3])
    if tag is None:
        return None
    cands = [e for e in els(scene, ("text",)) if e.y1 <= tag.y0 + 0.006 and e.cy > tag.cy - 0.07 and e.cx < 0.6]
    name = max(cands, key=lambda e: len(e.text), default=None)
    return fix_ocr(name.text).strip() if name else None


def memory_header(scene: dict) -> dict | None:
    """The selected memory's produce card (header page 1): `{card, upgraded, phase, plan}`."""
    tag = first(find(scene, lambda t: "獲得可能" in t))
    if tag is None:
        return None
    cands = [e for e in els(scene, ("text", "button")) if e.y0 >= tag.y1 - 0.006 and e.cy < tag.cy + 0.065
             and "のみ" not in e.text and "制限" not in e.text]
    card = first(cands)
    phase_el = first([e for e in els(scene) if abs(e.cy - tag.cy) < 0.03 and e.x0 > tag.x1 - 0.02])
    ptxt = _n(phase_el.text) if phase_el else ""
    plan_el = first([e for e in els(scene) if ("のみ" in e.text or "制限" in e.text) and e.cy < tag.cy + 0.12])
    plan = None
    if plan_el is not None:
        p = _n(plan_el.text)
        plan = next((x for x in PLANS if x in p), FREE if "制限" in p else None)
    name = fix_ocr(card.text).strip() if card else None
    return {"card": name, "upgraded": bool(name and name.rstrip().endswith(("+", "＋"))),
            "phase": "ProduceStart" if "開始" in ptxt else ("EndAuditionMid" if ptxt else None), "plan": plan}


def memory_header_abilities(scene: dict) -> list[str]:
    """Header page 2 of a memory: its ability lines (between the stat row and the page indicator)."""
    pi = page_indicator(scene)
    bottom = pi.y0 if pi else 0.42
    return [fix_ocr(e.text) for e in sorted(els(scene, ("text", "button")), key=lambda e: (e.cy, e.cx))
            if 0.13 < e.cy < bottom and len(_n(e.text)) >= 5]


def is_header_page_1(scene: dict) -> bool:
    """True when the memory picker header is on page 1 (produce card view): either `memory_header(scene)`
    found 「獲得可能…」 or the header page indicator reads `1/…` (so a transient OCR miss on the heading
    still recognises the settled page 1)."""
    if memory_header(scene) is not None:
        return True
    pi = page_indicator(scene)
    return pi is not None and _n(pi.text).startswith("1")


def is_header_page_2(scene: dict) -> bool:
    """True when the memory picker header is on page 2 (ability lines): page indicator reads `2/…`."""
    pi = page_indicator(scene)
    return pi is not None and _n(pi.text).startswith("2")


def list_band(scene: dict) -> tuple[float, float] | None:
    """The picker's tile list (normalised y range): under the page indicator, above the first of the overlays
    (プラン適正 / 編成詳細 / the Lv sort pill / 所持メモリー)."""
    pi = page_indicator(scene)
    if pi is None:
        return None
    lows = [e.y0 for e in els(scene, ("button", "text")) if e.cy > pi.y1 + 0.1 and (
        "適正" in e.text or "編成詳細" in _n(e.text) or "所持メモリ" in _n(e.text) or _n(e.text).startswith("Lv"))]
    if not lows:
        return None
    top, bottom = pi.y1, min(lows)
    return (top, bottom) if bottom - top > 0.15 else None


def tile_badges(scene: dict, tile: tuple[float, float, float, float]) -> set[str]:
    """Badges read inside a tile (normalised x0, y0, x1, y1): 編成中 (in this formation) and プラン不一致.

    Only inspects `text` and `button` elements vertically contained within the tile (`±0.015`): perception's
    round-`icon` detector can merge a tile's corner icon with the `プラン不一致` ribbon of the row below,
    producing a tall box whose centre falls inside the upper tile and falsely skipping a valid target card.
    """
    x0, y0, x1, y1 = tile
    out = set()
    for e in els(scene, ("text", "button")):
        if x0 <= e.cx <= x1 and y0 - 0.015 <= e.y0 and e.y1 <= y1 + 0.015:
            t = _n(e.text)
            if "編成中" in t or "成中" in t:
                out.add("編成中")
            if "不一致" in t or "不ー致" in t:
                out.add("プラン不一致")
            if "レンタル中" in t:
                out.add("レンタル中")
    return out


def grid_tiles(frame: np.ndarray, band: tuple[float, float]) -> list[tuple[float, float, float, float]]:
    """Whole tiles of a picker grid inside the band, normalised (x0, y0, x1, y1). The frame is scaled to 540 px
    wide (the inventory scrape's tile finder works at that scale); the columns are the runs of non-white x in
    the band (the white gutters between them), the rows `inv.full_tiles`."""
    h, w = frame.shape[:2]
    s = 540 / w
    f = cv2.resize(frame, (540, round(h * s))) if w != 540 else frame
    fh = f.shape[0]
    y0, y1 = round(band[0] * fh), round(band[1] * fh)
    nw = 1 - inv._white(f[y0:y1]).mean(axis=0)
    cols, x = [], 0
    while x < 540:
        if nw[x] > 0.3:
            st = x
            while x < 540 and nw[x] > 0.3:
                x += 1
            if x - st > 100:
                cols.append((st, x))
        x += 1
    if len(cols) < 2:
        return []
    geom = inv.ListGeom(band=(y0, y1), drag_at=(270, (y0 + y1) // 2), cols=tuple(cols))
    return [(tx / 540, ty / fh, (tx + tw) / 540, (ty + th) / fh) for tx, ty, tw, th in inv.full_tiles(f, geom)]


def list_shift(before: np.ndarray, after: np.ndarray, band: tuple[float, float]) -> int | None:
    """How far the list moved up (px at 540 wide), `inv.measure_shift` on the scaled frames."""
    def scale(f):
        h, w = f.shape[:2]
        return cv2.resize(f, (540, round(h * 540 / w))) if w != 540 else f
    a, b = scale(before), scale(after)
    fh = a.shape[0]
    geom = inv.ListGeom(band=(round(band[0] * fh), round(band[1] * fh)), drag_at=(270, 0))
    return inv.measure_shift(a, b, geom)


def _band_changed(before: np.ndarray, after: np.ndarray, band: tuple[float, float]) -> bool:
    """True when pixels inside `band` changed meaningfully between `before` and `after`."""
    if before.shape != after.shape or not before.size:
        return True
    h = before.shape[0]
    y0, y1 = max(0, int(band[0] * h)), min(h, int(band[1] * h))
    if y1 <= y0:
        return True
    return float(np.abs(before[y0:y1].astype(np.int16) - after[y0:y1].astype(np.int16)).mean()) > 1.5


def _grid_scroll_metrics(
    band: tuple[float, float],
    frame: np.ndarray,
    tiles: list[tuple[float, float, float, float]],
) -> tuple[float, float, int, int, float]:
    """Compute `(fh, band_h_px, max_safe_shift, target_shift, row_pitch_norm)` from anchor-derived `band` and
    detected `tiles` (all pixel values at 540 px canonical width, matching `grid_tiles` / `list_shift`).

    `max_safe_shift = band_h_px - tile_h_px - 8` guarantees every row appears wholly inside `band` on at least
    one frame regardless of scroll phase (zero skipped rows).
    """
    fh = frame.shape[0] * 540.0 / frame.shape[1]
    band_h_px = max(1.0, (band[1] - band[0]) * fh)
    if tiles:
        tile_h_norm = float(np.median([t[3] - t[1] for t in tiles]))
        tile_h_px = tile_h_norm * fh
    else:
        tile_h_px = 0.36 * band_h_px
        tile_h_norm = tile_h_px / fh
    max_safe_shift = max(60, int(band_h_px - tile_h_px - 8))
    target_shift = max(60, int(max_safe_shift * 0.88))
    # Distinct row tops (separated by > 0.5 * tile_h_norm) yield the exact row pitch.
    row_tops: list[float] = []
    for y in sorted(t[1] for t in tiles):
        if not row_tops or y - row_tops[-1] > 0.5 * tile_h_norm:
            row_tops.append(y)
    if len(row_tops) >= 2:
        row_pitch_norm = float(np.median(np.diff(row_tops)))
    else:
        row_pitch_norm = (tile_h_px * 1.15) / fh
    return fh, band_h_px, max_safe_shift, target_shift, row_pitch_norm


# ───────────────────────────── live flow ─────────────────────────────

class Stop(Exception):
    """Setting slot 20 cannot go on safely; the message says why (the produce run stops with it)."""


class _ChallengeBadgeGuardProxy:
    """Thin `ProduceGuard` proxy for `slot20.Writer` / `inv.Scraper` that normalizes verified
    Challenge P-item slot-badge currency OCR misreads (`$30` -> `↑30`) before guardrail checks."""

    def __init__(self, guard: ProduceGuard) -> None:
        self._guard = guard

    def classify(self, scene: Any):
        return self._guard.classify(sanitize_challenge_badge_scene(scene))

    def check_tap(self, scene: Any, label: str, reason: str = "", **kwargs: Any):
        return self._guard.check_tap(sanitize_challenge_badge_scene(scene), label, reason, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._guard, name)


@dataclass
class Writer:
    r: Run
    guard: ProduceGuard
    idol_plan: str
    log_step: Callable[[str], Any] | None = None
    master_dir: Path | None = None
    taps: int = 0
    _wheel_px_per_notch: float | None = field(default=None, init=False, repr=False)
    _wheel_disabled: bool = field(default=False, init=False, repr=False)
    _guard: _ChallengeBadgeGuardProxy = field(init=False)
    scraper: inv.Scraper = field(init=False)

    def __post_init__(self):
        self._guard = _ChallengeBadgeGuardProxy(self.guard)
        self.scraper = inv.Scraper(self.r, self._guard)

    async def say(self, text: str) -> None:
        log.info(text)
        if self.log_step is not None:
            await self.log_step(text)

    async def read(self, want: Callable[[dict], bool] = lambda s: True, what: str = "the screen",
                   allow_dialog: bool = False, timeout: float = 12.0) -> dict:
        from gk.agent.actions import Failed
        try:
            return await self.scraper.read(want, what, timeout=timeout, allow_dialog=allow_dialog)
        except Failed as e:
            raise Stop(str(e)) from e

    async def tap(self, scene: dict, x: float, y: float, label: str, why: str) -> None:
        """A guarded tap at normalised (x, y): the never-tap words, then ProduceGuard on `scene`."""
        if (w := forbidden_label(label)):
            raise Stop(f"refused to tap 「{label}」 ({w})")
        self._guard.check_tap(scene, label, why)
        self.taps += 1
        await self.r.tap(El("icon", (x - 0.01, y - 0.01, 0.02, 0.02), label), why, point=(x, y))

    async def tap_el(self, scene: dict, e: E, why: str) -> None:
        await self.tap(scene, e.cx, e.cy, e.text, why)

    async def drag(self, x: float, y0: float, y1: float, why: str) -> None:
        await self.r.drag((x, y0), (x, y1), why, steps=20, duration=0.6, hold=0.4)

    async def _settle_read(self, s: dict, ready: Callable[[dict], bool], what: str, *,
                           allow_dialog: bool = False, timeout: float | None = None,
                           poll_s: float | None = None) -> dict:
        """Return `s` once `ready(s)` holds, retrying fresh reads on transient transition frames up to `timeout`."""
        if ready(s):
            return s
        wait = PRESET_SETTLE_TIMEOUT_S if timeout is None else timeout
        step = PRESET_SETTLE_POLL_S if poll_s is None else poll_s
        deadline = time.monotonic() + wait
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return s
            if step > 0:
                await asyncio.sleep(min(step, remaining))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return s
            self.r.tapped_at = time.time() - 0.4
            s = await self.read(lambda _: True, what, allow_dialog=allow_dialog, timeout=max(1.0, remaining))
            if ready(s):
                return s

    async def _cancel_picker(self, scene: dict, what: str,
                             returned: Callable[[dict], bool] | None = None) -> dict:
        """Leave a picker without saving: キャンセル, and on 「キャンセル確認 … 保存せずに戻ります」 its OK."""
        cancel, _ = picker_footer_buttons(scene)
        if cancel is None:
            raise Stop(f"no キャンセル on the {what}")
        await self.tap_el(scene, cancel, f"leave the {what} unchanged")
        is_dialog = lambda sc: (View.parse(sc).dialog is not None  # noqa: E731
                                or bool(find(sc, lambda t: "キャンセル確認" in t)))
        s = await self.read(lambda s: True, f"the screen after leaving the {what}", allow_dialog=True)
        if returned is not None:
            s = await self._settle_read(s, lambda sc: is_dialog(sc) or returned(sc),
                                        f"the screen after leaving the {what}", allow_dialog=True)
        if is_dialog(s):
            if not find(s, lambda t: "保存せず" in t):
                raise Stop(f"unexpected dialog after leaving the {what}: {View.parse(s).name}")
            ok = first(find(s, lambda t: t.upper() == "OK", ("button",)))
            if ok is None:
                raise Stop("no OK on キャンセル確認")
            self._guard.check_tap(s, "OK", "discard the picker's unsaved selection")
            self.taps += 1
            await self.r.tap(El("icon", (ok.cx - 0.01, ok.cy - 0.01, 0.02, 0.02), "OK"),
                             "discard the picker's unsaved selection (キャンセル確認)", point=(ok.cx, ok.cy))
            s = await self.read(lambda s: True, "the setup step")
            if returned is not None:
                s = await self._settle_read(s, returned, "the setup step")
        return s

    # ── Challenge P-items ──

    async def _settle_challenge_step(self, s: dict, *, require_preset: bool) -> dict:
        """Wait for the setup step to settle with the Challenge panel (and preset counter 20/20 on
        step 2/3 preset screens) before tapping a Challenge slot. Fails closed immediately if a
        wrong preset (e.g. 19/20) is read or if 20/20 cannot be verified within the settle timeout."""
        s = await self._settle_read(
            s,
            lambda sc: _challenge_step_ready(sc, require_preset=require_preset),
            "the setup step",
        )
        if challenge_anchor(s) is None:
            raise Stop("lost the Challenge P-item panel")
        if require_preset or _is_setup_preset_screen(s):
            pc = preset_counter(s)
            if pc is None or pc[1] != TARGET_PRESET or pc[2] != TARGET_PRESET:
                seen = f"{pc[1]}/{pc[2]}" if pc else "nothing"
                raise Stop(f"not on preset {TARGET_PRESET}/{TARGET_PRESET} (read {seen}): slot 20 only")
        return s

    async def equip_challenge(self, step_scene: dict, recommended: list[str], stat_order: list[str]) -> list[str]:
        """Equip three Challenge P-items from a setup step that shows the panel. Returns their names.
        Each slot has its own list (live, 2026-12-12: slot 1 the stat items — textbooks, ボイスレコーダー,
        ポータブルスピーカー, メイクアップミラー; slot 2 the plan items — 初星ハット / ボールペン, はつぼし手鏡,
        プロデュース本; slot 3 a third group), so each slot is catalogued and chosen on its own."""
        panel = challenge_panel(step_scene) or challenge_panel(step_scene, await self.r.frame())
        if panel is None:
            raise Stop("no Challenge P-item panel (通常・SPレッスン上限 / slots) on this setup step")
        slots = panel.slots  # an equipped slot shows item art, so its centre is kept from the empty panel
        require_preset = preset_counter(step_scene) is not None or _is_setup_preset_screen(step_scene)
        returned = lambda sc: _challenge_step_ready(sc, require_preset=require_preset)  # noqa: E731
        equipped: list[str] = []
        s = step_scene
        for k in range(3):
            s = await self._settle_challenge_step(s, require_preset=require_preset)
            x, y = slots[k]
            await self.tap(s, x, y, f"チャレンジPアイテム{k + 1}", f"open Challenge P-item slot {k + 1}")
            p = await self.read(lambda s: challenge_picker(s) is not None, "the Challenge P-item picker")
            top = _top_challenge_target(recommended, stat_order, equipped)
            cp0 = challenge_picker(p)
            if top is not None and cp0 is not None and cp0["selected"] == top and cp0["confirm"] is not None:
                if cp0["confirm"].state == "dim":
                    await self.say(
                        f"Challenge item {top} already equipped in slot {k + 1} (決定 dim); cancelling picker"
                    )
                    s = await self._cancel_picker(p, "Challenge P-item picker", returned=returned)
                    equipped.append(top)
                    continue
                await self.say(f"Challenge slot {k + 1} already selects {top}; equipping")
                await self.tap_el(p, cp0["confirm"], f"equip {top} in Challenge slot {k + 1}")
                equipped.append(top)
                s = await self.read(returned, "the setup step")
                continue
            owned, p = await self._challenge_catalog(p, stop_on=top)
            chosen = choose_challenge_items(owned, recommended, stat_order, exclude=equipped, n=1)
            await self.say(f"Challenge slot {k + 1} lists: {', '.join(owned) or 'none'}; equipping "
                           f"{', '.join(chosen) or 'none'}")
            if challenge_picker(p) is None:
                p = await self.read(lambda s: challenge_picker(s) is not None, "the Challenge P-item picker")
            if not chosen:
                s = await self._cancel_picker(p, "Challenge P-item picker", returned=returned)
                continue
            target = chosen[0]
            p = await self._select_challenge(p, target)
            cp = challenge_picker(p)
            if cp is None or cp["selected"] != target or cp["confirm"] is None:
                raise Stop(f"could not select {target} in the Challenge P-item picker")
            if cp["confirm"].state == "dim":
                await self.say(f"Challenge item {target} already equipped in slot {k + 1} (決定 dim); cancelling picker")
                s = await self._cancel_picker(p, "Challenge P-item picker", returned=returned)
                equipped.append(target)
                continue
            await self.tap_el(p, cp["confirm"], f"equip {target} in Challenge slot {k + 1}")
            equipped.append(target)
            s = await self.read(returned, "the setup step")
        a = challenge_anchor(s)
        total = _parse_challenge_total(a.text) if a else None
        await self.say(f"Challenge P-items equipped: {', '.join(equipped)} (合計 +{total if total is not None else '?'})")
        return equipped

    async def _visible_rows(self, p: dict) -> list[E]:
        cp = challenge_picker(p)
        return cp["rows"] if cp else []

    async def _challenge_catalog(self, p: dict, *, stop_on: str | None = None) -> tuple[list[str], dict]:
        """Tap rows of the picker, top to bottom, and read each item's name from the detail panel.
        Stops early and returns `(names, p)` once `stop_on` is selected in the detail panel."""
        names: list[str] = []
        cur = (challenge_picker(p) or {}).get("selected")
        if cur:
            names.append(cur)
            if stop_on is not None and cur == stop_on:
                return names, p
        p, _ = await self._scroll_rows(p, down=False, to_end=True)
        for _ in range(20):
            rows = await self._visible_rows(p)
            for row in rows:
                p = await self._tap_row(p, row)
                name = (challenge_picker(p) or {}).get("selected")
                if name and name not in names:
                    names.append(name)
                if stop_on is not None and name == stop_on:
                    return names, p
            if not rows or challenge_picker(p) is None:
                break
            p, moved = await self._scroll_rows(p, down=True)
            if not moved:
                break  # the end of the list
        return names, p

    async def _tap_row(self, p: dict, row: E) -> dict:
        await self.tap(p, row.cx, row.cy, "チャレンジPアイテム行", "select a Challenge P-item row to read its name")
        await asyncio.sleep(0.4)
        return await self.read(lambda s: challenge_picker(s) is not None, "the Challenge P-item picker")

    def _is_adb(self) -> bool:
        from gk.agent.road import _is_adb
        return _is_adb(self.r)

    async def _scroll_rows(self, p: dict, down: bool, to_end: bool = False) -> tuple[dict, bool]:
        """Scroll the list about two rows (or `to_end`, to its top / bottom). Returns the picker and whether the
        list moved (the frame's list band changed). On the DMM / x11 backend a drag moves the list about one row
        for three, so the mouse wheel is used there (3 notches ≈ one row); on ADB, a slow drag."""
        cp = challenge_picker(p)
        rows = cp["rows"] if cp else []
        if cp is None or not rows:
            return p, False
        f0 = await self.r.frame()
        h, w = f0.shape[:2]
        band = (int(cp["heading"].y1 * h), int(cp["cancel"].y0 * h))
        x = rows[0].cx
        if not self._is_adb():
            n = 60 if to_end else 6
            await self.r.wheel(x * (w - 1), (rows[0].cy + rows[-1].cy) / 2 * (h - 1), n if down else -n)
        else:
            if len(rows) < 2:
                return p, False
            a, b = rows[-1].cy, rows[0].cy
            for _ in range(8 if to_end else 1):
                await self.drag(x, a if down else b, b if down else a, "scroll the Challenge P-item list")
        await asyncio.sleep(0.8)
        f1 = await self.r.frame()
        moved = float(np.abs(f0[band[0]:band[1]].astype(np.int16) - f1[band[0]:band[1]].astype(np.int16)).mean()) > 2.0
        self.r.tapped_at = time.time() - 0.4
        return await self.read(lambda s: challenge_picker(s) is not None, "the Challenge P-item picker"), moved

    async def _select_challenge(self, p: dict, target: str) -> dict:
        cp = challenge_picker(p)
        if cp and cp["selected"] == target:
            return p
        p, _ = await self._scroll_rows(p, down=False, to_end=True)
        for _ in range(20):
            rows = await self._visible_rows(p)
            for row in rows:
                p = await self._tap_row(p, row)
                if (challenge_picker(p) or {}).get("selected") == target:
                    return p
            if not rows:
                break
            p, moved = await self._scroll_rows(p, down=True)
            if not moved:
                break
        return p

    # ── supports and memories ──

    async def _picker_grid(self, scene: dict) -> tuple[tuple[float, float], list[tuple[float, float, float, float]]]:
        band = list_band(scene)
        if band is None:
            raise Stop("no list band in the picker (page indicator / overlays not found)")
        tiles = grid_tiles(await self.r.frame(), band)
        if not tiles:
            raise Stop("no tiles found in the picker list")
        return band, tiles

    def _can_wheel(self) -> bool:
        return not self._is_adb() and callable(getattr(self.r, "wheel", None))

    async def _wait_band_still(
        self,
        band: tuple[float, float],
        before: np.ndarray,
        *,
        hold: float = 0.12,
        timeout: float = 0.6,
        fallback_sleep: float = 0.25,
    ) -> None:
        if callable(getattr(self.r, "still", None)):
            h, w = before.shape[:2]
            y0, y1 = max(0, int(band[0] * h)), min(h, int(band[1] * h))
            if y1 > y0:
                await self.r.still((0, y0, w, y1 - y0), hold=hold, timeout=timeout, moved_from=before[y0:y1])
                return
        await asyncio.sleep(fallback_sleep)

    async def _drag_grid(
        self,
        band: tuple[float, float],
        down: bool,
        *,
        target_shift: int | None = None,
    ) -> int | None:
        before = await self.r.frame()
        if target_shift is not None and before.size:
            fh = before.shape[0] * 540.0 / before.shape[1]
            band_h_px = max(1.0, (band[1] - band[0]) * fh)
            drag_frac = min(0.62, max(0.50, (target_shift + 8.0) / band_h_px))
        else:
            drag_frac = 0.50
        mid = (band[0] + band[1]) / 2
        half = 0.5 * drag_frac * (band[1] - band[0])
        y0, y1 = mid + half, mid - half
        await self.drag(0.5, y0 if down else y1, y1 if down else y0, "scroll the picker list")
        await self._wait_band_still(band, before, hold=0.15, timeout=0.9, fallback_sleep=0.35)
        after = await self.r.frame()
        return list_shift(before, after, band) if down else list_shift(after, before, band)

    async def _scroll_grid(
        self,
        band: tuple[float, float],
        down: bool,
        *,
        target_shift: int | None = None,
        max_safe_shift: int | None = None,
    ) -> int | None:
        """Scroll the picker grid by one verified non-skipping stride.

        On DMM / x11, uses self-calibrating mouse wheel bursts (zero fling) and verifies the picker grid is
        still present and `list_shift` stays within `max_safe_shift`. If the grid disappears or scroll tracking
        is lost (`shift is None`), returns `None` immediately with zero undo/drag input so `_search_grid` runs
        a guarded `self.read()`. Only when `grid_tiles` confirms the grid is still present and `shift` exceeds
        `max_safe_shift` does it undo the burst, disable wheel, and fall back to calibrated drag.
        """
        if self._can_wheel() and not self._wheel_disabled:
            before = await self.r.frame()
            h, w = before.shape[:2]
            if self._wheel_px_per_notch is None:
                # Probe with 1 notch first to calibrate scrollSensitivity safely without row aliasing.
                notches = 1
            else:
                want_px = target_shift if target_shift is not None else 120
                limit_px = min(want_px, max_safe_shift) if max_safe_shift is not None else want_px
                notches = max(1, min(8, int(limit_px // self._wheel_px_per_notch)))
            cx, cy = 0.5 * (w - 1), (band[0] + band[1]) / 2 * (h - 1)
            await self.r.wheel(cx, cy, notches if down else -notches)
            await self._wait_band_still(band, before, hold=0.12, timeout=0.6, fallback_sleep=0.18)
            after = await self.r.frame()
            if down and not grid_tiles(after, band):
                # Picker grid vanished (e.g. modal/dialog appeared): stop with zero extra input.
                return None
            shift = list_shift(before, after, band) if down else list_shift(after, before, band)
            if down and shift is None:
                # Lost tracking: fail closed without sending an unguarded undo wheel or drag.
                return None
            if down and max_safe_shift is not None and shift > max_safe_shift:
                await self.r.wheel(cx, cy, -notches)
                await self._wait_band_still(band, after, hold=0.12, timeout=0.6, fallback_sleep=0.18)
                self._wheel_disabled = True
                return await self._drag_grid(band, down=down, target_shift=target_shift)
            if down and shift == 0 and self._wheel_px_per_notch is None:
                # Wheel has not been verified to move this list yet: confirm with one drag before assuming end.
                drag_shift = await self._drag_grid(band, down=True, target_shift=target_shift)
                if drag_shift is not None and drag_shift > 0:
                    self._wheel_disabled = True
                return drag_shift
            if shift is not None and shift > 0:
                observed_px_per_notch = shift / notches
                if self._wheel_px_per_notch is None:
                    self._wheel_px_per_notch = observed_px_per_notch
                elif observed_px_per_notch > self._wheel_px_per_notch:
                    # Never lower calibration from a potentially bottom-clamped multi-notch scroll.
                    self._wheel_px_per_notch = observed_px_per_notch
            return shift
        return await self._drag_grid(band, down=down, target_shift=target_shift)

    async def _scroll_to_top(self, band: tuple[float, float], *, expect_moved: bool = False) -> bool:
        """Scroll the picker grid to the very top. Returns True iff the list actually moved upward."""
        if self._can_wheel() and not self._wheel_disabled:
            before = await self.r.frame()
            h, w = before.shape[:2]
            cx, cy = 0.5 * (w - 1), (band[0] + band[1]) / 2 * (h - 1)
            first_n = WHEEL_TOP_BURST_NOTCHES if expect_moved else WHEEL_TOP_PROBE_NOTCHES
            await self.r.wheel(cx, cy, -first_n)
            await self._wait_band_still(band, before, hold=0.10, timeout=0.25 if not expect_moved else 0.55,
                                        fallback_sleep=0.15)
            after = await self.r.frame()
            if not _band_changed(before, after, band):
                if expect_moved:
                    # We know the list was scrolled down, yet wheel had no effect: fall back to drag.
                    self._wheel_disabled = True
                else:
                    return False
            else:
                prev = after
                for _ in range(8):
                    await self.r.wheel(cx, cy, -WHEEL_TOP_BURST_NOTCHES)
                    await self._wait_band_still(band, prev, hold=0.10, timeout=0.35, fallback_sleep=0.18)
                    cur = await self.r.frame()
                    if not _band_changed(prev, cur, band):
                        break
                    prev = cur
                return True
        moved = False
        for _ in range(MAX_TOP_SCROLLS):
            if (await self._drag_grid(band, down=False)) in (0, None):
                break
            moved = True
        return moved

    async def _fast_forward_grid(
        self,
        band: tuple[float, float],
        target_offset: float,
        fh: float,
        max_safe_shift: int,
    ) -> float:
        """Advance downward from top toward `target_offset` (normalised content y) without inspecting tiles or
        running OCR. Returns the estimated normalised offset advanced."""
        if target_offset <= 0.0:
            return 0.0
        # On DMM / x11 with calibrated wheel, jump in a single burst for long skips.
        if self._can_wheel() and not self._wheel_disabled and self._wheel_px_per_notch:
            notches = int((target_offset * fh) / self._wheel_px_per_notch)
            if notches >= 4:
                before = await self.r.frame()
                h, w = before.shape[:2]
                cx, cy = 0.5 * (w - 1), (band[0] + band[1]) / 2 * (h - 1)
                await self.r.wheel(cx, cy, notches)
                await self._wait_band_still(band, before, hold=0.12, timeout=0.7, fallback_sleep=0.22)
                after = await self.r.frame()
                if _band_changed(before, after, band):
                    if grid_tiles(after, band):
                        return (notches * self._wheel_px_per_notch) / fh
                    # Band changed but picker grid vanished (e.g. modal/dialog appeared):
                    # stop immediately with zero extra wheels/drags so `_search_grid` calls guarded `self.read()`.
                    return 0.0
                self._wheel_disabled = True
        jumped = 0.0
        for _ in range(MAX_GRID_SCROLLS):
            rem_px = (target_offset - jumped) * fh
            if rem_px < 40.0:
                break
            step_px = min(max_safe_shift, int(rem_px))
            shift = await self._scroll_grid(band, down=True, target_shift=step_px, max_safe_shift=max_safe_shift)
            if shift is None or shift <= 0:
                break
            jumped += shift / fh
        return jumped

    async def _search_grid(
        self,
        scene: dict,
        matches,
        what: str,
        *,
        thumbnail=None,
        thumbnails: list[np.ndarray] | tuple[np.ndarray, ...] | None = None,
        skip_to_offset: float = 0.0,
        expect_scrolled: bool = False,
        progress: dict[str, float] | None = None,
    ) -> dict | None:
        """Tap the picker's tiles from the top of the list until `await matches(scene)` is true for the header;
        that scene, or None when the list ended without a match. Skips tiles badged 編成中 / プラン不一致 /
        レンタル中. Tiles are keyed by (column, content y): the content offset grows by each scroll's measured
        shift, so no tile is tapped twice.

        When `thumbnail` / `thumbnails` are supplied, non-matching scroll pages skip perception OCR round-trips
        and only refresh the guarded scene immediately before checking badges / tapping a shortlisted tile (or
        failing closed on empty tiles / lost scroll tracking)."""
        icons = (
            [ic for ic in thumbnails if ic is not None]
            if thumbnails is not None
            else ([thumbnail] if thumbnail is not None else [])
        )
        if await matches(scene):
            if progress is not None:
                progress["offset"] = 0.0
            return scene
        band, initial_tiles = await self._picker_grid(scene)
        moved_up = await self._scroll_to_top(band, expect_moved=expect_scrolled)
        if moved_up:
            self.r.tapped_at = time.time() - 0.4
            s = await self.read(lambda active: list_band(active) is not None, what=f"the {what} picker")
            band, initial_tiles = await self._picker_grid(s)
        else:
            s = scene
        frame0 = await self.r.frame()
        fh, _, max_safe_shift, target_shift, row_pitch_norm = _grid_scroll_metrics(band, frame0, initial_tiles)
        base_offset = 0.0
        scene_stale = False
        if skip_to_offset > 0.0:
            base_offset = await self._fast_forward_grid(band, skip_to_offset, fh, max_safe_shift)
            if base_offset > 0.0:
                scene_stale = True
        seen: list[tuple[float, float]] = []
        offset, still = 0.0, 0
        for _ in range(MAX_GRID_SCROLLS):
            frame = await self.r.frame()
            tiles = grid_tiles(frame, band)
            if not tiles:
                # Fail closed through `self.read` so any dialog or danger screen is caught by ProduceGuard.
                self.r.tapped_at = time.time() - 0.4
                s = await self.read(what=f"the {what} picker")
                band, tiles = await self._picker_grid(s)
                scene_stale = False
                frame = await self.r.frame()
            fh, _, max_safe_shift, target_shift, row_pitch_norm = _grid_scroll_metrics(band, frame, tiles)
            unseen: list[tuple[float, float, float, float]] = []
            for t in tiles:
                key = (t[0], t[1] + offset)
                if any(abs(key[0] - a) < 0.03 and abs(key[1] - b) < 0.03 for a, b in seen):
                    continue
                seen.append(key)
                unseen.append(t)
            to_inspect = memory_thumbnail.shortlist_any(frame, unseen, icons) if icons else unseen
            if to_inspect:
                if scene_stale:
                    self.r.tapped_at = time.time() - 0.4
                    s = await self.read(lambda active: list_band(active) is not None, what=f"the {what} picker")
                    band = list_band(s) or band
                    scene_stale = False
                for t in to_inspect:
                    if tile_badges(s, t):
                        continue
                    if what == "memory":
                        # Tapping the orange selection again can immediately write it.
                        frame = await self.r.frame()
                        near = [box for box in grid_tiles(frame, band)
                                if max(abs(a - b) for a, b in zip(box, t)) < (t[3] - t[1]) * 0.09]
                        if len(near) != 1 or memory_thumbnail.selected(frame, near[0]):
                            continue
                    await self.tap(s, (t[0] + t[2]) / 2, (t[1] + t[3]) / 2, f"{what}タイル",
                                   f"select a {what} tile to read it")
                    await asyncio.sleep(0.3)
                    # A selected tile can close or replace the picker while the
                    # former geometry still exists. Never send the next stale tap.
                    s = await self.read(lambda active: list_band(active) is not None,
                                        what=f"the {what} picker after selection")
                    if await matches(s):
                        if progress is not None:
                            progress["offset"] = base_offset + offset
                            progress["row_pitch"] = row_pitch_norm
                        return s
            shift = await self._scroll_grid(band, down=True, target_shift=target_shift, max_safe_shift=max_safe_shift)
            if shift is None:
                self.r.tapped_at = time.time() - 0.4
                await self.read(what=f"the {what} picker")
                raise Stop(f"lost track of the {what} list while scrolling")
            if shift == 0:
                still += 1
                if still >= 2:
                    return None
                continue
            still = 0
            offset += shift / fh
            scene_stale = True
        return None

    async def _open_slot(self, s: dict, grid: SlotGrid, i: int, what: str, ready: Callable[[dict], bool]) -> dict:
        s = await self._settle_read(s, lambda sc: preset_counter(sc) is not None, "the setup step")
        pc = preset_counter(s)
        if pc is None or pc[1] != TARGET_PRESET:
            raise Stop(f"not on preset {TARGET_PRESET} (read {pc[1] if pc else 'nothing'}): slot 20 only")
        x, y = grid.centre(i)
        await self.tap(s, x, y, f"{what}{i + 1}", f"open {what} slot {i + 1} of preset {TARGET_PRESET}")
        return await self.read(ready, f"the {what} picker")

    def _fast_forward_backoff(self, row_pitch: float) -> float:
        rows = 2.0 if (self._can_wheel() and not self._wheel_disabled and self._wheel_px_per_notch) else 1.0
        return rows * row_pitch

    async def _search_grid_with_skip(
        self,
        picker_scene: dict,
        matches,
        what: str,
        ready: Callable[[dict], bool],
        *,
        thumbnails: list[np.ndarray] | tuple[np.ndarray, ...] | None = None,
        skip_to_offset: float = 0.0,
    ) -> tuple[dict | None, dict[str, float]]:
        """Run `_search_grid` with an optional monotonic `skip_to_offset` hint; if a skipped pass reaches
        the end without a match, fail closed by retrying cleanly from offset 0."""
        prog: dict[str, float] = {}
        hit = await self._search_grid(
            picker_scene, matches, what, thumbnails=thumbnails, skip_to_offset=skip_to_offset, progress=prog
        )
        if hit is None and skip_to_offset > 0.0:
            self.r.tapped_at = time.time() - 0.4
            fresh = await self.read(ready, f"{what} picker before retry from top")
            prog = {}
            hit = await self._search_grid(
                fresh, matches, what, thumbnails=thumbnails, skip_to_offset=0.0, expect_scrolled=True, progress=prog
            )
        return hit, prog

    async def write_supports(self, step_scene: dict, targets: list[dict], resolve_name: Callable[[str], dict | None]) -> None:
        """Make the five own support slots of preset 20 exactly `targets` (supports.json records)."""
        if len({t["id"] for t in targets}) != len(targets):
            raise Stop("duplicate target support in loadout")
        grid = setup_slot_grid(step_scene, memory=False)
        if grid is None:
            raise Stop("support slots not found (preset counter / リセット / おまかせ)")
        want = {t["id"]: t for t in targets}
        ready = lambda s: support_header_name(s) is not None and list_band(s) is not None  # noqa: E731
        s = step_scene
        current: list[str | None] = []
        for i in range(5):
            if slot_is_empty(s, grid, i):
                current.append(None)
                continue
            p = await self._open_slot(s, grid, i, "support", ready)
            name = support_header_name(p)
            res = resolve_name(name or "")
            current.append(res["id"] if res else None)
            await self.say(f"support slot {i + 1}: {name} → {res['id'] if res else 'unresolved'}")
            s = await self._cancel_picker(p, "support picker",
                                          returned=lambda sc: is_setup_step_screen(sc, memory=False))
        keep: dict[int, str] = {}
        for i, cid in enumerate(current):
            if cid in want and cid not in keep.values():
                keep[i] = cid
        remaining = [t for tid, t in want.items() if tid not in keep.values()]
        todo = [i for i in range(5) if i not in keep]
        await self.say(f"supports: keep slots {sorted(k + 1 for k in keep)}, write "
                       f"{', '.join(t.get('name') or t['id'] for t in remaining) or 'nothing'}")
        cleared_offset = 0.0
        cleared_row_pitch = 0.11
        for i in todo:
            if not remaining:
                break
            grid = setup_slot_grid(s, memory=False) or grid
            p = await self._open_slot(s, grid, i, "support", ready)
            remaining_by_id = {t["id"]: t for t in remaining}
            matched: dict[str, dict | None] = {"rec": None}

            async def is_any_target(scene: dict, rem=remaining_by_id, box=matched) -> bool:
                res = resolve_name(support_header_name(scene) or "")
                if res and res.get("id") in rem:
                    box["rec"] = rem[res["id"]]
                    return True
                return False

            skip = max(0.0, cleared_offset - self._fast_forward_backoff(cleared_row_pitch)) if cleared_offset > 0 else 0.0
            hit, prog = await self._search_grid_with_skip(p, is_any_target, "support", ready, skip_to_offset=skip)
            t = matched["rec"]
            if hit is None or t is None:
                await self._cancel_picker(await self.read(what="the support picker"), "support picker")
                names = ", ".join(f"{x.get('name')} ({x['id']})" for x in remaining)
                raise Stop(f"support {names} not found in the picker")
            if prog.get("offset", 0.0) > 0.0:
                cleared_offset = max(cleared_offset, prog["offset"])
                cleared_row_pitch = prog.get("row_pitch", cleared_row_pitch)
            if not plan_allows(self.idol_plan, t.get("plan")):
                raise Stop(f"plan guard: support {t.get('name')} is {t.get('plan')}, the idol is {self.idol_plan}")
            _, confirm = picker_footer_buttons(hit)
            if confirm is None:
                raise Stop("no 決定 on the support picker")
            if confirm.state == "dim":
                await self.say(f"support {t.get('name')} ({t['id']}) already equipped in slot {i + 1} (決定 dim); cancelling picker")
                s = await self._cancel_picker(hit, "support picker",
                                              returned=lambda sc: is_setup_step_screen(sc, memory=False))
                remaining = [x for x in remaining if x["id"] != t["id"]]
                continue
            await self.tap_el(hit, confirm, f"put {t.get('name')} in support slot {i + 1} of preset 20")
            remaining = [x for x in remaining if x["id"] != t["id"]]
            s = await self.read(lambda s: setup_slot_grid(s, False) is not None, "step 2 after the pick", allow_dialog=True)
            if View.parse(s).dialog is not None:
                raise Stop(f"unexpected dialog after picking {t.get('name')}: {View.parse(s).name}")

    async def write_memories(self, step_scene: dict, targets: list[dict], inventory: list[dict],
                             resolve_card: Callable[[str], dict | None]) -> None:
        """Make the four memory slots of preset 20 exactly `targets` (memories.json records)."""
        if len({m["idx"] for m in targets}) != len(targets):
            raise Stop("duplicate target memory in loadout")
        grid = setup_slot_grid(step_scene, memory=True)
        if grid is None:
            raise Stop("memory slots not found (preset counter / リセット / おまかせ)")
        ready = lambda s: memory_header(s) is not None and list_band(s) is not None  # noqa: E731
        want_idxs = {m["idx"] for m in targets}
        s = step_scene
        current: list[int | None] = []
        for i in range(4):
            if slot_is_empty(s, grid, i):
                current.append(None)
                continue
            p = await self._open_slot(s, grid, i, "memory", ready)
            idx, p_cur = await self._identify_memory_with_scene(p, inventory, resolve_card, target_idxs=want_idxs)
            current.append(idx)
            await self.say(f"memory slot {i + 1}: {(memory_header(p) or {}).get('card')} → #{idx}")
            s = await self._cancel_picker(p_cur, "memory picker",
                                          returned=lambda sc: is_setup_step_screen(sc, memory=True))
        want = [m["idx"] for m in targets]
        keep: dict[int, int] = {}
        for i, idx in enumerate(current):
            if idx in want and idx not in keep.values():
                keep[i] = idx
        remaining = [m for m in targets if m["idx"] not in keep.values()]
        todo = [i for i in range(4) if i not in keep]
        await self.say(f"memories: keep slots {sorted(k + 1 for k in keep)}, write "
                       f"{', '.join('#%s %s' % (m['idx'], memory_card(m).get('name')) for m in remaining) or 'nothing'}")
        arts = {m["idx"]: memory_thumbnail.reference(self.r, memory_card(m).get("name")) for m in remaining}
        cleared_offset = 0.0
        cleared_row_pitch = 0.11
        cleared_mode: str | None = None
        for i in todo:
            if not remaining:
                break
            grid = setup_slot_grid(s, memory=True) or grid
            p = await self._open_slot(s, grid, i, "memory", ready)
            own = first(find(p, lambda t: "所持メモリ" in t, ("button", "text")))
            if own is None:
                raise Stop("no 所持メモリー tab on the memory picker")
            remaining_by_idx = {m["idx"]: m for m in remaining}
            remaining_idxs = set(remaining_by_idx)
            matched: dict[str, dict | None] = {"rec": None}

            async def check_any(scene: dict, rem=remaining_by_idx, rem_idxs=remaining_idxs, box=matched) -> bool:
                found = await self._identify_memory(scene, inventory, resolve_card, target_idxs=rem_idxs)
                if found in rem:
                    box["rec"] = rem[found]
                    return True
                return False

            thumb_icons = [arts[m["idx"]] for m in remaining if arts.get(m["idx"]) is not None]
            if thumb_icons:
                can_skip = cleared_offset > 0.0 and cleared_mode in ("thumb", "full")
                skip = max(0.0, cleared_offset - self._fast_forward_backoff(cleared_row_pitch)) if can_skip else 0.0
                hit, prog = await self._search_grid_with_skip(
                    p, check_any, "memory", ready, thumbnails=thumb_icons, skip_to_offset=skip
                )
                if hit is None:
                    # Art is a shortcut only. Always retain exact header verification.
                    cleared_offset = 0.0
                    self.r.tapped_at = time.time() - 0.4
                    p = await self.read(ready, "memory picker before full scan")
                    prog = {}
                    hit = await self._search_grid(
                        p, check_any, "memory", skip_to_offset=0.0, expect_scrolled=True, progress=prog
                    )
                    if hit is not None and prog.get("offset", 0.0) > 0.0:
                        cleared_offset = prog["offset"]
                        cleared_row_pitch = prog.get("row_pitch", cleared_row_pitch)
                        cleared_mode = "full"
                elif prog.get("offset", 0.0) > 0.0:
                    cleared_offset = max(cleared_offset, prog["offset"])
                    cleared_row_pitch = prog.get("row_pitch", cleared_row_pitch)
                    cleared_mode = "thumb"
            else:
                can_skip = cleared_offset > 0.0 and cleared_mode == "full"
                skip = max(0.0, cleared_offset - self._fast_forward_backoff(cleared_row_pitch)) if can_skip else 0.0
                hit, prog = await self._search_grid_with_skip(p, check_any, "memory", ready, skip_to_offset=skip)
                if hit is not None and prog.get("offset", 0.0) > 0.0:
                    cleared_offset = max(cleared_offset, prog["offset"])
                    cleared_row_pitch = prog.get("row_pitch", cleared_row_pitch)
                    cleared_mode = "full"
            m = matched["rec"]
            if hit is None or m is None:
                await self._cancel_picker(await self.read(what="the memory picker"), "memory picker")
                names = ", ".join(f"#{x['idx']} ({memory_card(x).get('name')})" for x in remaining)
                raise Stop(f"memory {names} not found in the picker")
            hdr = memory_header(hit) or {}
            if hdr.get("plan") and not plan_allows(self.idol_plan, hdr["plan"]):
                raise Stop(f"plan guard: memory #{m['idx']} reads {hdr['plan']}のみ, the idol is {self.idol_plan}")
            m_plan = infer_memory_plan(m, master_dir=self.master_dir)
            if not plan_allows(self.idol_plan, m_plan):
                raise Stop(f"plan guard: memory #{m['idx']} is {m_plan}, the idol is {self.idol_plan}")
            pc_plan = memory_produce_card_plan(m, master_dir=self.master_dir)
            if pc_plan and not plan_allows(self.idol_plan, pc_plan):
                raise Stop(f"plan guard: memory #{m['idx']} produce card {memory_card(m).get('name')} is {pc_plan}, "
                           f"the idol is {self.idol_plan}")
            _, confirm = picker_footer_buttons(hit)
            if confirm is None:
                raise Stop("no 決定 on the memory picker")
            if confirm.state == "dim":
                await self.say(f"memory #{m['idx']} ({memory_card(m).get('name')}) already equipped in slot {i + 1} (決定 dim); cancelling picker")
                s = await self._cancel_picker(hit, "memory picker",
                                              returned=lambda sc: is_setup_step_screen(sc, memory=True))
                remaining = [x for x in remaining if x["idx"] != m["idx"]]
                continue
            await self.tap_el(hit, confirm, f"put memory #{m['idx']} in slot {i + 1} of preset 20")
            remaining = [x for x in remaining if x["idx"] != m["idx"]]
            s = await self.read(lambda s: setup_slot_grid(s, True) is not None, "step 3 after the pick", allow_dialog=True)
            if View.parse(s).dialog is not None:
                raise Stop(f"unexpected dialog after picking memory #{m['idx']}: {View.parse(s).name}")

    async def _identify_memory_with_scene(
        self,
        scene: dict,
        inventory: list[dict],
        resolve_card: Callable[[str], dict | None],
        target_idx: int | None = None,
        target_idxs: set[int] | frozenset[int] | None = None,
    ) -> tuple[int | None, dict]:
        """Return `(matched_idx, settled_page1_scene)` for the memory selected in the picker.

        When `target_idx` / `target_idxs` is given and none of those indices appear in `cands`, returns
        `(None, scene)` immediately without flipping to header page 2."""
        hdr = memory_header(scene)
        if not hdr or not hdr.get("card"):
            return None, scene
        res = resolve_card(hdr["card"])
        base = res["name"].rstrip("+＋") if res else hdr["card"].rstrip("+＋")
        cands = []
        for m in inventory:
            c = memory_card(m)
            if not c.get("name"):
                continue
            if _card_key(c) == (norm(base), hdr["upgraded"]):
                if hdr.get("phase") and m.get("phase") and hdr["phase"] != m["phase"]:
                    continue
                m_plan = infer_memory_plan(m, master_dir=self.master_dir)
                if hdr.get("plan") and hdr["plan"] != FREE and m_plan and hdr["plan"] != m_plan:
                    continue
                cands.append(m)
        allowed = target_idxs if target_idxs is not None else ({target_idx} if target_idx is not None else None)
        if allowed is not None and all(m["idx"] not in allowed for m in cands):
            return None, scene
        if len(cands) <= 1:
            return (cands[0]["idx"] if cands else None), scene
        pi = page_indicator(scene)
        if pi is None:
            return None, scene
        # the header's › arrow sits right of the page indicator, about 1.6 of its widths from its centre
        await self.tap(scene, pi.cx + 1.6 * pi.w, pi.cy, "›", "show the memory's abilities (header page 2)")
        await asyncio.sleep(0.4)
        s2 = await self.read(is_header_page_2, "header page 2", timeout=HEADER_PAGE_TIMEOUT_S)
        lines = memory_header_abilities(s2)
        pi2 = page_indicator(s2) or pi
        await self.tap(s2, pi2.cx - 1.6 * pi2.w, pi2.cy, "‹", "back to the memory's header page 1")
        await asyncio.sleep(0.4)
        s1 = await self.read(is_header_page_1, "header page 1", timeout=HEADER_PAGE_TIMEOUT_S)

        def score(m: dict) -> float:
            texts = [_n(a.get("text")) for a in m.get("abilities") or []]
            return sum(max((difflib.SequenceMatcher(None, _n(l), t).ratio() for t in texts), default=0) for l in lines)

        ranked = sorted(cands, key=score, reverse=True)
        if len(ranked) > 1 and score(ranked[0]) - score(ranked[1]) < 0.3:
            return None, s1
        return ranked[0]["idx"], s1

    async def _identify_memory(
        self,
        scene: dict,
        inventory: list[dict],
        resolve_card: Callable[[str], dict | None],
        target_idx: int | None = None,
        target_idxs: set[int] | frozenset[int] | None = None,
    ) -> int | None:
        """The inventory idx of the memory selected in the picker: its produce card (name, upgrade, phase); when
        several owned memories share it, header page 2's ability lines decide (best text match). When `target_idx`
        or `target_idxs` is given and absent from `cands`, returns None immediately without flipping to header page 2."""
        idx, _ = await self._identify_memory_with_scene(
            scene, inventory, resolve_card, target_idx=target_idx, target_idxs=target_idxs
        )
        return idx


