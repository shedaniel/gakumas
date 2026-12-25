"""Card customisations (カスタマイズ): a card plus a list of customisation effects.

A customised memory card is its P図鑑 card with some edits. The edits are the model:

    {"kind": "value",  "line": <base line>, "to": <line>}   a number changed (好印象の80%分 → 195%分, やる気消費4 → 3)
    {"kind": "change", "line": <base line>, "to": <line>}   a clause changed or extended (持続効果+: 「…上昇・好印象+1」)
    {"kind": "add",    "to": <line>, "after": <base line> | None}   a clause added (好印象追加: 「好印象+2」)
    {"kind": "drop",   "line": <base line>}                 a clause removed
    {"kind": "cost",   "stamina": N} / {"kind": "cost", "force_stamina": N}   the 体力 cost (an icon, not text)
    {"kind": "flag",   "drop": "once"} / {"kind": "flag", "add": "start_in_hand"}

A record (what stage configs' `custom`, the memory catalogue's `cards[].custom` and divergence.py's `--custom`
hold per card) is {"effects": [...], "source": "master" | "read", "picks": [...], "options": [...],
"unresolved": [...]}. "master" means the battle text matched a pick of the card's options in the master data
(tools/exam/masterdata.py → <data dir>/master/customs.json) and the effects are master text; "read" means they
come from the battle text alone. An older record is a plain list of the card's lines, which still works.

`compiler.compile_stage` turns a record into the card's lines (`lines_of`) and compiles them, so the engine runs
customised cards from rules like any other card. Master data is optional everywhere: without it `detect` works
from the battle text alone.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from .effects import normalise

NUM = r"\d+(?:\.\d+)?"
_PUNCT = re.compile(r"[、,・()（）\s「」]")
_HEAD = re.compile(r"^(?:レッスン中\d回|重複不可)+")
_TAIL = re.compile(r"(?:レッスン中\d回|重複不可)+$")


def clean(text: str) -> str:
    """One wording for P図鑑, master and battle text: normalised, レッスン for 試験・ステージ, the leading
    and trailing レッスン中1回 / 重複不可 tags (flags, not effects) dropped."""
    s = normalise(text).replace("試験・ステージ", "レッスン").replace("スコア", "パラメータ")
    s = _HEAD.sub("", s)
    return _TAIL.sub("", s)


def key(text: str) -> str:
    """The comparison key: `clean` without punctuation."""
    return _PUNCT.sub("", clean(text))


def skeleton(text: str) -> str:
    return re.sub(NUM, "#", key(text))


def _numbers(text: str) -> list[float]:
    return [float(x) for x in re.findall(NUM, key(text))]


# ───────────────────────────── effects ⇄ lines ─────────────────────────────

def diff(base: list[str], lines: list[str]) -> list[dict]:
    """The effects that turn the card's lines `base` into `lines`."""
    a, b = [key(x) for x in base], [key(x) for x in lines]
    out: list[dict] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        olds, news = list(range(i1, i2)), list(range(j1, j2))
        for i, j in zip(olds, news):
            kind = "value" if skeleton(base[i]) == skeleton(lines[j]) else "change"
            out.append({"kind": kind, "line": base[i], "to": lines[j]})
        for i in olds[len(news):]:
            out.append({"kind": "drop", "line": base[i]})
        for j in news[len(olds):]:
            out.append({"kind": "add", "to": lines[j], "after": lines[j - 1] if j else None})
    return out


def _find(base: list[str], line: str, numbers_free: bool) -> int | None:
    k = key(line)
    for i, x in enumerate(base):
        if key(x) == k:
            return i
    if numbers_free:
        sk = skeleton(line)
        hits = [i for i, x in enumerate(base) if skeleton(x) == sk]
        if len(hits) == 1:
            return hits[0]
    best = max(range(len(base)), key=lambda i: SequenceMatcher(None, key(base[i]), k).ratio(), default=None)
    if best is not None and SequenceMatcher(None, key(base[best]), k).ratio() >= 0.75:
        return best
    return None


def apply(base: list[str], effects: list[dict]) -> tuple[list[str], list[str]]:
    """(the lines with the effects applied, the effects no line of `base` could take). A value or change edit
    finds its line by key, then (a value edit) by its words alone, then by the closest line (ratio ≥ 0.75), so
    P図鑑's OCR wording and master wording both work."""
    lines, missing = list(base), []
    for e in effects:
        kind = e.get("kind")
        if kind in ("value", "change", "drop"):
            i = _find(lines, e["line"], kind == "value")
            if i is None:
                missing.append(f"{kind}: {e['line']}")
            elif kind == "drop":
                lines.pop(i)
            else:
                lines[i] = e["to"]
        elif kind == "add":
            if not e.get("after"):
                lines.insert(0, e["to"])
            elif (i := _find(lines, e["after"], False)) is None:
                lines.append(e["to"])
            else:
                lines.insert(i + 1, e["to"])
    return lines, missing


def meta(effects: list[dict]) -> dict:
    """The card-level part of the effects: {stamina, force_stamina, drop: [flag], add: [flag]}."""
    out: dict = {"drop": [], "add": []}
    for e in effects:
        if e.get("kind") == "cost":
            out.update({k: v for k, v in e.items() if k in ("stamina", "force_stamina")})
        elif e.get("kind") == "flag":
            for k in ("drop", "add"):
                if e.get(k):
                    out[k].append(e[k])
    return out


def lines_of(value, base: list[str]) -> tuple[list[str], dict, list[str]]:
    """A config's `custom` value (a record, or the older list of lines) → (lines, meta, missing)."""
    if isinstance(value, list):
        return list(value), meta([]), []
    effects = list((value or {}).get("effects") or [])
    lines, missing = apply(base, effects)
    return lines, meta(effects), missing


def describe(value) -> str:
    """One line for logs: 「好印象の80%分パラメータ上昇 → 好印象の195%分パラメータ上昇; + 好印象+2」."""
    if isinstance(value, list):
        return " / ".join(value)
    parts = []
    for e in (value or {}).get("effects") or []:
        k = e.get("kind")
        if k in ("value", "change"):
            parts.append(f"{e['line']} → {e['to']}")
        elif k == "add":
            parts.append(f"+ {e['to']}")
        elif k == "drop":
            parts.append(f"− {e['line']}")
        elif k == "cost":
            parts.append("体力 " + ", ".join(f"{a} {b}" for a, b in e.items() if a != "kind"))
        elif k == "flag":
            parts.append(f"{'−' if e.get('drop') else '+'} {e.get('drop') or e.get('add')}")
    if (value or {}).get("unresolved"):
        parts.append("unresolved: " + ", ".join(value["unresolved"]))
    return "; ".join(parts)


# ───────────────────────────── master data ─────────────────────────────

def fold(name: str) -> str:
    """A card name with OCR's look-alikes folded (輝くキ三へ+ / 輝くキミへ+, 虹色ドリーマ一 / ドリーマー)."""
    s = re.sub(r"\s", "", unicodedata.normalize("NFKC", name))
    for a, b in (("一", "ー"), ("三", "ミ"), ("八", "ハ"), ("二", "ニ"), ("』", "♪")):
        s = s.replace(a, b)
    return s


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict[str, dict]:
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return {fold(k): v for k, v in raw.items()}


def master_customs(data: Path | str | None = None) -> dict[str, dict]:
    """folded card name → the card's entry in <data dir>/master/customs.json, or {} without it."""
    d = Path(data) if data else Path(os.environ.get("GK_DATA") or Path(__file__).resolve().parents[3] / "data")
    p = d / "master" / "customs.json"
    try:
        return _load(str(p), p.stat().st_mtime)
    except OSError:
        return {}


def master_variant(entry: dict, variant: dict) -> dict:
    """A record from one rendered pick of a master entry: its edits against the plain card."""
    effects = diff(entry["lines"], variant["lines"])
    for k in ("stamina", "force_stamina"):
        if k in variant and variant[k] != entry.get(k):
            effects.append({"kind": "cost", k: variant.get(k)})
    pf, vf = set(entry.get("flags") or ()), set(variant.get("flags") or ())
    effects += [{"kind": "flag", "drop": f} for f in sorted(pf - vf)] + [{"kind": "flag", "add": f} for f in sorted(vf - pf)
                                                                         if f != "start_in_hand" or not any(
                                                                             "開始時手札" in x for x in variant["lines"])]
    return {"effects": effects, "source": "master", "picks": [_pick_label(entry, variant["picks"])]}


def _pick_label(entry: dict, picks: list[int]) -> str:
    return " + ".join(f"{o['label']}{'' if len(o['points']) == 1 else f' Lv{k}'}"
                      for o, k in zip(entry.get("options") or [], picks) if k) or "none"


# ───────────────────────────── detection ─────────────────────────────

def _keyed(text: str) -> tuple[str, list[int]]:
    """`text`'s key and, for each key character, its index in `text`."""
    k, idx = [], []
    for i, ch in enumerate(text):
        if not _PUNCT.match(ch):
            k.append(ch)
            idx.append(i)
    return "".join(k), idx


def split_read(base: list[str], text: str) -> list[str] | None:
    """The battle text (one run of characters) cut into lines along the card's own lines: each base line is
    found in order with any numbers; a clause the base has nowhere goes with the line before it (or is its
    own first line). None when some base line is not found at all."""
    s = clean(text)
    k, idx = _keyed(s)
    starts, pos = [], 0
    for line in base:
        pat = re.escape(key(line))
        pat = re.sub(r"\d+(?:\\\.\d+)?", lambda _m: NUM, pat)
        m = re.compile(pat).search(k, pos)
        if not m:
            return None
        starts.append(m.start())
        pos = m.end()
    cuts = ([0] if starts and starts[0] > 0 else []) + starts + [len(k)]
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if a == b:
            continue
        piece = s[idx[a]: idx[b - 1] + 1].strip("、,・ ")
        if piece:
            out.append(piece)
    return out


def _plausible(base: list[str], lines: list[str]) -> bool:
    """A customisation raises a number modestly (好印象の200% → 270%, +2 → +3); OCR gluing digits on
    (集中+2 → 集中+217061567) would wreck the mirror."""
    for e in diff(base, lines):
        if e["kind"] == "value":
            for x, y in zip(_numbers(e["line"]), _numbers(e["to"])):
                if y > max(3 * x, x + 20):
                    return False
    return True


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = curr
    return prev[-1]


_edit_distance = edit_distance


def _by_numbers(master: dict, text: str) -> list[dict] | None:
    """The picks whose numbers are the text's, in order, when OCR garbled a word ( 「回スキルカード使用数追加」):
    [] when none, None when it is the plain card's. Only texts within 0.9 of the pick's words count."""
    nums, sk = _numbers(text), skeleton(text)
    close = lambda lines: SequenceMatcher(None, skeleton("".join(lines)), sk).ratio() >= 0.9
    if _numbers("".join(master["lines"])) == nums and close(master["lines"]):
        return None
    return [v for v in master.get("variants") or [] if _numbers("".join(v["lines"])) == nums and close(v["lines"])]


def _fuzzy_master(master: dict, text: str) -> list[dict] | None:
    """Bounded fuzzy fallback against legal master renders for this card when exact match misses.

    Returns:
      - `None` when the text is clearly an OCR slip on the base uncustomised card,
      - the matching variant(s) sharing the best rendered text when similarity is high
        (>= 0.88 or edit distance <= max(2, len // 12)), all numbers match, it clearly beats
        the base uncustomised card text, and it has a clear margin (>= 0.03) over the
        second-best distinct rendered variant,
      - `[]` otherwise.
    """
    tk = key(text)
    if not tk:
        return []
    t_nums = _numbers(text)
    base_k = key("".join(master["lines"]))
    base_nums = _numbers("".join(master["lines"]))
    base_sim = SequenceMatcher(None, base_k, tk).ratio()
    base_dist = _edit_distance(base_k, tk)

    # Group variants by distinct rendered key so picks differing only in stamina/flags share one group.
    grouped: dict[str, list[dict]] = {}
    for v in master.get("variants") or []:
        if _numbers("".join(v["lines"])) != t_nums:
            continue
        vk = key("".join(v["lines"]))
        grouped.setdefault(vk, []).append(v)

    scored: list[tuple[float, int, str, list[dict]]] = []
    for vk, vs in grouped.items():
        sim = SequenceMatcher(None, vk, tk).ratio()
        dist = _edit_distance(vk, tk)
        scored.append((sim, dist, vk, vs))
    scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)

    if scored:
        best_sim, best_dist, best_vk, best_vs = scored[0]
        second_sim = scored[1][0] if len(scored) > 1 else None
        sim_ok = best_sim >= 0.88 or best_dist <= max(2, len(best_vk) // 12)
        beats_base = best_sim > base_sim and (base_nums != t_nums or best_sim - base_sim >= 0.03)
        margin_ok = second_sim is None or (best_sim - second_sim) >= 0.03
        if sim_ok and beats_base and margin_ok:
            return best_vs

    if base_nums == t_nums and (base_sim >= 0.88 or base_dist <= max(2, len(base_k) // 12)):
        return None
    return []


def detect(name: str, base: list[str], text: str, master: dict | None = None,
           plain: list[list[str]] = ()) -> dict | None:
    """The customisation a card's in-battle `text` shows against its P図鑑 lines `base`, or None when it shows
    none. With the card's master entry, a pick whose rendered text is the battle text gives master text (and
    several such picks, which differ only in what the text cannot show, list that under `unresolved`); a
    battle text equal to the plain card, or to one of `plain` (the other upgrade state: a misnamed card), is
    no customisation, and so is any text of a card master data lists without options (an OCR slip, since such
    a card cannot be customised). Otherwise the battle text is cut along the base lines and diffed."""
    if not text:
        return None
    tk = key(text)
    for p in [base, *plain]:
        if key("".join(p)) == tk:
            return None
    if master and not master.get("options"):
        return None
    if master:
        if key("".join(master["lines"])) == tk:
            return None
        hits = [v for v in master.get("variants") or [] if key("".join(v["lines"])) == tk]
        if not hits:
            hits = _by_numbers(master, text)
            if hits is None:
                return None
        if not hits:
            hits = _fuzzy_master(master, text)
            if hits is None:
                return None
        if hits:
            recs = [master_variant(master, v) for v in hits]
            text_eff = [[e for e in r["effects"] if e["kind"] not in ("cost", "flag")] for r in recs]
            rest = {json.dumps([e for e in r["effects"] if e["kind"] in ("cost", "flag")], ensure_ascii=False)
                    for r in recs}
            rec = {"effects": text_eff[0] + (json.loads(rest.pop()) if len(rest) == 1 else []),
                   "source": "master", "picks": [r["picks"][0] for r in recs]}
            if len(rest) > 1:
                rec["unresolved"] = [f"{len(recs)} picks show this text: " + " | ".join(rec["picks"])]
            if all(t == text_eff[0] for t in text_eff):
                return rec
    lines = split_read(base, text)
    if lines is None or not _plausible(base, lines):
        return None
    effects = diff(base, lines)
    if not effects:
        return None
    rec = {"effects": effects, "source": "read"}
    if master:
        rec["unresolved"] = ["no master pick renders this text"]
    return rec


def card_lines(name: str, value, db: dict | None = None) -> list[str]:
    """A `custom` value as the card's customised lines, from the rule DB's text."""
    if isinstance(value, list):
        return list(value)
    if db is None:
        from .rulelang import card_db
        db = card_db()
    return lines_of(value, list((db.get(name) or {}).get("source_text") or []))[0]


def as_lines(custom: dict, db: dict | None = None) -> tuple[dict[str, list[str]], dict[str, dict]]:
    """({name: lines}, {name: record}) for a config's `custom`: the web console reads lines."""
    lines = {n: card_lines(n, v, db) for n, v in (custom or {}).items()}
    return lines, {n: v for n, v in (custom or {}).items() if isinstance(v, dict)}


def record_in_catalogue(cat: dict, members: list[str], found: dict[str, dict], when: float | None = None) -> list[str]:
    """Write battle-read customisations into a memory catalogue (`cards[].custom`), per memory and card. A card
    goes to the one memory of the set (`members`: Main and Subs keys) that holds it; a card two members hold is
    left alone, since the battle does not say whose copy it read. Returns one note per card."""
    mems = {m["key"]: m for m in cat.get("memories") or []}
    notes = []
    for name, rec in sorted(found.items()):
        f = fold(name)
        holders = [(k, c) for k in members if k in mems for c in mems[k].get("cards") or []
                   if fold(c.get("name") or "") == f]
        if len(holders) != 1:
            notes.append(f"{name}: held by {len(holders)} memories of the set, not recorded")
            continue
        k, c = holders[0]
        c["custom"] = {**rec, **({"seen": when} if when else {})}
        notes.append(f"{name}: recorded on {k}")
    return notes
