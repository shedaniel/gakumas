#!/usr/bin/env python3
"""Where the exam engine's battles diverge from the real game, over every usable road trace.

    server/.venv/bin/python tools/exam/divergence.py [--data DIR] [--trace GLOB] [--custom FILE] [--md OUT.md] [--min 3]

The checks are fidelity.py's one-step checks (the mirror re-synced to each HUD read, the card that really left
the hand applied, the next row compared), with each check carrying what fired besides the card (P item and
stage-event triggers, a card's 以降… triggers, delayed effects, 好印象's turn-end hit; fidelity.Fired). They are
grouped by card, by what fired, by stage and by idol, and the groups whose errors share a sign are ranked
first: a systematic error, not a misread.

Usable rows: the stage config is `traces.config_for`'s (the trace's snapshot, else its stage file, else for an
-x- trace the stage file that fits its turns and multipliers; a trace that fits none is left out). A trace that
starts mid-battle (a resume filed as its own trace) is left out, and so are the rows from a resume gap on
(`traces.resumes`): the road agent's mirror was rebuilt from the screen there, and the battle's 「以降…」
triggers installed before the cut are not on screen, so the engine (one-step or not) cannot know them. A trace
whose stage file's deck lacks some of its hand cards (another memory set's file: the P items may differ too) is
kept but marked, and the tables say how much of each group comes from such traces.

`--custom` (JSON {idol: {card: record}}, tools/exam/customs_from_reads.py; the older {idol: {card: [lines]}} of
customs_from_log.py works too) adds customised cards the configs lost (a stage file keeps only its last battle's). `--md` writes the report as Markdown. GK_DATA picks the data
directory when --data is not given. Findings: docs/architecture.md, Fidelity against real battles.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import math
import os
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fidelity import Check, Fired, Report, replay_rows  # noqa: E402
from gk.exam.traces import NAME, compiled, config_for, deck_missing, read_rows, resumes, run, total_turns  # noqa: E402


def _fold(name: str) -> str:
    """A card name with the OCR variants of a long vowel folded (虹色ドリーマ一 / 虹色ドリーマー)."""
    return name.replace("一", "ー").replace(" ", "")


def _master_stage_items(data: Path, schedule: str, stage: int) -> list[list[str]]:
    """Every P item master data gives a stage of a schedule (`exam_lesson_buff-0001`), the 2nd and 3rd
    (`…-stage_024-1`) too: road.json kept only the first before masterdata.py's PITEM fix."""
    fam, _, var = schedule.rpartition("-")
    pre = f"pitem_tower_001-{fam}-{int(var)}-stage_{stage:03d}"
    try:
        items = json.loads((data / "master" / "items.json").read_text())
    except (OSError, ValueError):
        return []
    return [list(i["lines"]) for i in items if i["id"] == pre or i["id"].startswith(pre + "-")]


def _generates_upgraded(name: str) -> bool:
    from gk.exam.effects import Zone
    from gk.exam.rulelang import load_cards

    c = load_cards().get(name)
    return bool(c) and any(isinstance(e, Zone) and e.op == "gen_upgraded_to_hand" for e in c.effects)


def memset_config(path: Path, rows: list[dict], data: Path) -> tuple[dict | None, str | None]:
    """The trace's battle config rebuilt from the memory-set ranker's results (data/road/memsets/<idol>-<stage>-*.json):
    the one set whose type multipliers are the HUD's and whose deck holds every hand card, with that stage's saved
    stage file's events and the trace's own turn types. Its deck, 体力, multipliers, the Main's P
    items + the stage's master P items, and the customised cards from the catalogue. (None, why) otherwise."""
    from gk.exam import memsets as ms

    m = NAME.match(path.name)
    idol = m["idol"]
    mults: dict[str, collections.Counter] = {}
    for r in rows:
        if r.get("type") in ("vo", "da", "vi") and r.get("mult"):
            mults.setdefault(r["type"], collections.Counter())[r["mult"]] += 1
    seen = {k: c.most_common(1)[0][0] / 100 for k, c in mults.items()}
    hand = {_fold(n) for r in rows for n in r.get("hand") or [] if n != "眠気"}
    found = []
    for f in sorted((data / "road" / "memsets").glob(f"{idol}-*.json")):
        try:
            res = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        stage = res.get("stage")
        if m["stage"] != "x" and str(stage) != m["stage"]:
            continue
        for s in res.get("sets") or []:
            if any(abs((s.get("mults") or {}).get(k, 0) - v) > 0.006 for k, v in seen.items()):
                continue
            deck = [_fold(n) for n in s["deck"]]
            # a 「ランダムな強化済みスキルカードを、手札に生成」 card (花萌ゆ季節) makes upgraded cards the deck lacks
            makes = any(_generates_upgraded(n) for n in s["deck"])
            if all(any(d == n or d.startswith(n) or d.rstrip("+") == n.rstrip("+") for d in deck)
                   or (makes and n.endswith("+")) for n in hand):
                found.append((res, s))
    decks = {json.dumps([sorted(s["deck"]), s["items"], s["stamina"]], ensure_ascii=False) for _, s in found}
    if not found:
        return None, "no memory set fits"
    if len(decks) > 1:
        return None, f"{len(found)} memory sets fit"
    res, s = found[0]
    stage_file = data / "road" / "stages" / f"{idol}-{res['stage']}.json"
    try:
        base = json.loads(stage_file.read_text())
    except (OSError, ValueError):
        return None, f"no stage file {stage_file.name}"
    # each battle of a stage draws its own turn-type order: the trace's types, "?" for a turn it never showed
    total = total_turns(rows) or len(base.get("turns") or [])
    turns = ["?"] * total
    for r in rows:
        if r.get("type") in ("vo", "da", "vi") and 0 < r["turn"] <= total:
            turns[r["turn"] - 1] = r["type"]
    schedule = next((b.get("schedule") for b in (res.get("bases") or {}).values() if b.get("schedule")), None)
    stage_items = _master_stage_items(data, schedule, int(res["stage"])) if schedule else []
    cat = ms.load_catalogue(data / "road" / "memories" / f"{idol}.json")
    mems = ms.memories(cat)
    custom, _ = ms._custom(mems, ms.parse_set_key(s["key"]))
    cfg = {k: v for k, v in base.items() if k not in ("rules", "custom", "items", "deck")}
    cfg.update(deck=list(s["deck"]), items=[list(x) for x in s["items"]] + stage_items, custom=custom,
               mults=dict(s["mults"]), stamina=int(s["stamina"]), max_stamina=int(s["stamina"]), turns=turns)
    return cfg, s["key"]


def with_custom(cfg: dict, idol: str, customs: dict, members: list[str] | None = None) -> tuple[dict, list[str]]:
    """The config with the customised cards `customs` ({idol: {card: record or [lines]}}, `--custom`) names for
    this idol added, for each deck card the config has no customisation for; and the names added. A record
    naming its `memories` is skipped when the battle's set (`members`) is known and holds none of them."""
    have = cfg.get("custom") or {}
    deck = {_fold(n) for n in cfg.get("deck") or []}
    add = {}
    for n, v in (customs.get(idol) or {}).items():
        if n in have or _fold(n) not in deck:
            continue
        if isinstance(v, dict) and v.get("memories") and members and not set(v["memories"]) & set(members):
            continue
        add[n] = list(v) if isinstance(v, list) else v
    return ({**cfg, "custom": {**have, **add}} if add else cfg), sorted(add)


def master_records(cfg: dict, data: Path) -> tuple[dict, list[str]]:
    """The config with each older `custom` entry (P図鑑 lines with the battle's numbers, OCR noise and all) that a
    master pick renders replaced by that pick's record (gk.exam.customs.detect), and one that renders the plain
    card or belongs to a card master lists without options dropped (an OCR slip); and the names changed. Lines
    that are the other upgrade state's text (a misnamed card) stand. Without <data>/master/customs.json nothing
    changes."""
    from gk.exam import customs

    master = customs.master_customs(data)
    have = cfg.get("custom") or {}
    if not master or not any(isinstance(v, list) for v in have.values()):
        return cfg, []
    try:
        cards = json.loads((data / "zukan" / "zukan.json").read_text())["kinds"]["card"]
    except (OSError, ValueError, KeyError):
        return cfg, []
    by_fold = {customs.fold(e["name"]): e for e in reversed(cards)}
    new, done = dict(have), []
    for n, v in have.items():
        e = by_fold.get(customs.fold(n))
        if not isinstance(v, list) or e is None:
            continue
        plain = [list(c.get("effects") or []) for c in cards
                 if c is not e and customs.fold(c["name"]).rstrip("+") == customs.fold(e["name"]).rstrip("+")]
        m = master.get(customs.fold(e["name"]))
        if m is None or any(customs.key("".join(p)) == customs.key("".join(v)) for p in plain):
            continue   # unknown to master, or the other upgrade state's text (a misnamed card): the lines stand
        rec = customs.detect(e["name"], list(e.get("effects") or []), "".join(v), m, plain)
        if rec is None:
            new.pop(n)
            done.append(f"{n} (none)")
        elif rec["source"] == "master":
            new[n] = rec
            done.append(n)
    return ({**cfg, "custom": new} if done else cfg), done


def set_members(path: Path, rows: list[dict], info: dict) -> list[str] | None:
    """The memory keys of the trace's set: the ranker set it was matched to, else the set road-clear formed."""
    from gk.exam.memsets import parse_set_key

    key = info.get("key") if info.get("source") == "memset" else (rows[0].get("memset") or {}).get("key") if rows else None
    return list(parse_set_key(key).members()) if key else None


def usable(path: Path, stages: Path, customs: dict | None = None) -> tuple[list[dict], dict | None, dict]:
    """(rows to check, compiled config or None, info) for one trace: rows cut at the first resume. The config is
    the trace's snapshot, else a memory set that fits it exactly (memset_config), else config_for's stage file or
    guess."""
    rows = read_rows(path)
    info: dict = {"rows": len(rows)}
    if not rows:
        info["skip"] = "empty"
        return rows, None, info
    cfg, ci = config_for(path, rows, stages)
    info.update(source=ci["source"], key=ci["key"], deck_missing=ci["deck_missing"])
    if ci["source"] != "snapshot" and (cfg is None or ci["deck_missing"]):
        # the stage file is another memory set's (its in-battle item reads win when its deck is this battle's)
        mcfg, why = memset_config(path, rows, stages.parent.parent)
        if mcfg is not None:
            cfg = mcfg
            info.update(source="memset", key=why, deck_missing=deck_missing(rows, mcfg))
            info["deck_missing"] = [n for n in info["deck_missing"]
                                    if not any(_fold(d).rstrip("+") == _fold(n).rstrip("+") for d in mcfg["deck"])]
    if cfg is None:
        info["skip"] = "no stage config fits"
        return rows, None, info
    if rows[0]["turn"] > 1:
        info["skip"] = f"starts mid-battle (T{rows[0]['turn']})"
        return rows, None, info
    cut = resumes(rows)
    if cut:
        info["cut"] = cut[0]
        rows = rows[:cut[0]]
    info["kept"] = len(rows)
    cfg, upgraded = master_records(cfg, stages.parent.parent)
    if upgraded:
        info["custom_master"] = upgraded
    if customs:
        cfg, added = with_custom(cfg, NAME.match(path.name)["idol"], customs, set_members(path, rows, info))
        if added:
            info["custom_added"] = added
    return rows, compiled(cfg), info


def results(stages: Path) -> list[dict]:
    """Every result screen the road agent saved (`rivals_seen` of each stage file): {t, ours}."""
    out = []
    for f in sorted(stages.glob("*.json")):
        try:
            out += json.loads(f.read_text()).get("rivals_seen") or []
        except (OSError, ValueError):
            continue
    return out


def free_finals(files: list[Path], stages: Path, infos: dict, customs: dict | None = None) -> list[tuple[str, int, int | None]]:
    """(trace, engine final, result screen or None) for each complete battle: the engine free-running from turn
    1 on the trace's hands and plays (`traces.run`), and the first result screen within 15 min of its last row."""
    seen = results(stages)
    out = []
    for p in files:
        i = infos.get(p.name) or {}
        if "skip" in i or "cut" in i:
            continue
        rows = read_rows(p)
        if not rows or rows[0]["turn"] != 1 or (rows[-1].get("turns_left") or 99) > 1:
            continue
        _, cfg, _ = usable(p, stages, customs)
        ev = run(read_rows(p), cfg)
        after = [x for x in seen if 0 < x["t"] - rows[-1]["t"] < 900]
        got = min(after, key=lambda x: x["t"])["ours"] if after else None
        out.append((p.name, int(ev[-1]["engine"]), got))
    return out


def lratio(c: Check) -> float | None:
    """log(engine / game) of a score delta; None when either is 0 or negative."""
    if c.pred <= 0 or c.obs <= 0:
        return None
    return math.log(c.pred / c.obs)


class Group:
    def __init__(self):
        self.checks: list[Check] = []

    def add(self, c: Check) -> None:
        self.checks.append(c)

    @property
    def n(self) -> int:
        return len(self.checks)

    def bad(self) -> list[Check]:
        return [c for c in self.checks if not c.exact]

    def row(self, marked: set[str]) -> dict:
        bad = self.bad()
        over = sum(c.pred > c.obs for c in bad)
        under = len(bad) - over
        lr = [x for x in (lratio(c) for c in bad) if x is not None]
        med = math.exp(statistics.median(lr)) if lr else None
        signed = sum(c.pred - c.obs for c in bad)
        return dict(n=self.n, bad=len(bad), over=over, under=under, median_ratio=med,
                    abs_err=sum(abs(c.pred - c.obs) for c in bad), signed=signed,
                    consistency=max(over, under) / len(bad) if bad else 0.0,
                    marked=sum(c.trace in marked for c in bad))


def rank(groups: dict[str, Group], marked: set[str], min_bad: int) -> list[tuple[str, dict]]:
    """Groups with at least `min_bad` mismatches, the most systematic first: share of mismatches × sign
    consistency × number of mismatches, ties by the error's size."""
    out = []
    for k, g in groups.items():
        r = g.row(marked)
        if r["bad"] < min_bad:
            continue
        r["score"] = (r["bad"] / r["n"]) * r["consistency"] * math.log1p(r["bad"])
        out.append((k, r))
    out.sort(key=lambda kv: (-kv[1]["score"], -kv[1]["abs_err"]))
    return out


def fmt_ratio(x: float | None) -> str:
    return "–" if x is None else f"{x:.3f}"


def table(title: str, rows: list[tuple[str, dict]], top: int) -> list[str]:
    out = [f"### {title}", "", "| Group | Checks | Off | Engine high / low | Median engine/game (off) | Σ engine − game | Off in marked traces |",
           "|---|---|---|---|---|---|---|"]
    for k, r in rows[:top]:
        out.append(f"| {k.replace('|', '/')} | {r['n']} | {r['bad']} | {r['over']} / {r['under']} | {fmt_ratio(r['median_ratio'])} "
                   f"| {r['signed']:+,.0f} | {r['marked']} |")
    return out + [""]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--trace", default="*", help="glob over trace file names")
    ap.add_argument("--md", help="write the report here as Markdown")
    ap.add_argument("--min", type=int, default=3, help="mismatches a group needs to be ranked")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--worst", type=int, default=30, help="single checks listed")
    ap.add_argument("--custom", type=Path, help="JSON {idol: {card: record or [lines]}}: customised cards to add to every "
                    "config of that idol whose deck holds the card and has no customisation for it")
    a = ap.parse_args()
    data = Path(a.data)
    customs = json.loads(a.custom.read_text()) if a.custom else None
    os.environ.setdefault("GK_DATA", str(data))
    stages = data / "road" / "stages"
    files = sorted(p for p in (data / "road" / "traces").glob("*.jsonl") if fnmatch.fnmatch(p.name, a.trace))

    rep = Report()
    infos: dict[str, dict] = {}
    with Fired() as fired:
        for p in files:
            rows, cfg, info = usable(p, stages, customs)
            infos[p.name] = info
            if cfg is None or not rows:
                continue
            replay_rows(p.name, rows, cfg, rep, fired)
    marked = {n for n, i in infos.items() if i.get("deck_missing") and "skip" not in i}
    finals = free_finals(files, stages, infos, customs)

    out: list[str] = []
    used = [n for n, i in infos.items() if "skip" not in i]
    skipped = collections.Counter(i["skip"].split(" (")[0] for i in infos.values() if "skip" in i)
    cut = sum(1 for i in infos.values() if "cut" in i and "skip" not in i)
    src = collections.Counter(infos[n]["source"] for n in used)
    out += [f"Traces: {len(files)}; used {len(used)} ({', '.join(f'{k} {v}' for k, v in src.items())}); left out: "
            + (", ".join(f"{k} {v}" for k, v in skipped.items()) or "none")
            + f". Cut at a resume gap: {cut}. Marked (stage file's deck lacks hand cards): {len(marked)}.", ""]

    by = collections.defaultdict(list)
    for c in rep.checks:
        by[(c.kind, "status" if c.metric.startswith("status:") else c.metric)].append(c)
    out += ["| Check | Metric | Exact | Within 5% |", "|---|---|---|---|"]
    for (kind, metric), cs in sorted(by.items()):
        ex = sum(c.exact for c in cs)
        cl = sum(c.close for c in cs)
        out.append(f"| {kind} | {metric} | {ex}/{len(cs)} = {100 * ex / len(cs):.0f}% | {cl}/{len(cs)} = {100 * cl / len(cs):.0f}% |")
    st = collections.defaultdict(list)
    for c in rep.checks:
        if c.metric.startswith("status:"):
            st[c.metric[7:]].append(c)
    out += ["", "Statuses at turn start (exact / checked, engine high / low): " + ", ".join(
        f"{k} {sum(c.exact for c in v)}/{len(v)} ({sum(c.pred > c.obs for c in v if not c.exact)}/"
        f"{sum(c.pred < c.obs for c in v if not c.exact)})" for k, v in sorted(st.items(), key=lambda kv: -len(kv[1]))), ""]

    score = [c for c in rep.checks if c.metric == "score" and (c.pred or c.obs)]
    groups: dict[str, dict[str, Group]] = {k: collections.defaultdict(Group) for k in
                                            ("card", "fired", "stage", "idol", "zero")}
    for c in score:
        m = NAME.match(c.trace)
        groups["card"][f"{c.kind}: {c.card}"].add(c)
        for f in c.fired:
            groups["fired"][f"{c.kind}: {f}"].add(c)
        groups["stage"][f"{m['idol']}-{m['stage']}"].add(c)
        groups["idol"][m["idol"]].add(c)
        if c.obs == 0 and c.pred > 0:
            groups["zero"][f"{c.kind}: {c.card}"].add(c)
    titles = {"card": "Score by card (play: the card's own delta; turn: the card that ended the turn, plus turn end)",
              "fired": "Score by what fired besides the card", "stage": "Score by stage", "idol": "Score by idol"}
    for k, t in titles.items():
        out += table(t, rank(groups[k], marked, a.min if k in ("card", "fired") else 1), a.top)

    status = collections.defaultdict(Group)
    for c in rep.checks:
        if c.metric.startswith("status:"):
            status[f"{c.metric[7:]} after {c.card}"].add(c)
    out += table("Statuses at the next turn start, by the card that ended the turn", rank(status, marked, a.min), a.top)
    hg = collections.defaultdict(Group)
    for c in rep.checks:
        if c.metric in ("hp", "genki"):
            hg[f"{c.kind} {c.metric}: {c.card}"].add(c)
    out += table("体力 / 元気 by card", rank(hg, marked, a.min), a.top)

    out += [f"### Worst {a.worst} score checks (relative error)", "",
            "| Check | Trace | Turn | Card | Engine | Game | Fired |", "|---|---|---|---|---|---|---|"]
    for c in sorted((c for c in score if not c.exact), key=lambda c: -c.err)[:a.worst]:
        out.append(f"| {c.kind} | {c.trace}{' *' if c.trace in marked else ''} | {c.turn} | {c.card} | {c.pred:,.0f} "
                   f"| {c.obs:,.0f} | {'; '.join(c.fired)[:200].replace('|', '/')} |")
    out.append("")
    if rep.unparsed:
        out += ["### Unparsed text (played cards, items, events)", ""]
        out += [f"- {n}× {k}" for k, n in rep.unparsed.most_common()] + [""]
    out += ["### Whole battles, free-running", "",
            "Each complete battle (turn 1 to the last turn, no resume) replayed free from turn 1 (`traces.run`: only the "
            "hands, the plays and the popup answers come from the trace), against the result screen's score.", "",
            "| Trace | Config | Engine | Result screen | Engine − game |", "|---|---|---|---|---|"]
    for n, eng, got in finals:
        diff = f"{eng - got:+,} ({100 * (eng - got) / got:+.1f}%)" if got else "–"
        out.append(f"| {n}{' *' if n in marked else ''} | {infos[n]['source']} | {eng:,} | "
                   f"{f'{got:,}' if got else '–'} | {diff} |")
    out.append("")
    out += ["### Traces", "", "| Trace | Config | Rows used | Note |", "|---|---|---|---|"]
    for n, i in infos.items():
        note = i.get("skip") or (f"cut at row {i['cut']} (resume)" if "cut" in i else "")
        if i.get("deck_missing"):
            note += (", " if note else "") + "deck lacks " + ", ".join(i["deck_missing"][:4])
        if i.get("custom_master"):
            note += (", " if note else "") + "custom from master: " + ", ".join(i["custom_master"])
        if i.get("custom_added"):
            note += (", " if note else "") + "custom added: " + ", ".join(i["custom_added"])
        out.append(f"| {n} | {i.get('source', '')} {i.get('key') or ''} | {i.get('kept', 0)}/{i['rows']} | {note} |")
    text = "\n".join(out) + "\n"
    if a.md:
        Path(a.md).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
