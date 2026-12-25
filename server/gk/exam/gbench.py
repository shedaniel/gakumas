"""gakumas-bench (gakumas.wiki): its public exam problems as our stage configs, for evaluation only.

    fetch(set_name)            → download a problem set, its best-known run and hiro's run into $GK_DATA/gbench/
    load(set_name)             → the cached set, or None (never fetches)
    convert(problem, slot, …)  → {status: ok | approx | no, reasons, config}: a stage config for stage.build
    summary(set_name)          → one row per problem for the console (docs/architecture.md, gakumas-bench)

A problem names cards and P items by master id; they become our names through the master extract
(tools/exam/masterdata.py) and are then looked up in our rule DB, so the engine plays our rules, never the
bench's or the master's. Stage events and the tower's stage P items exist only as master text for stages we never
played; they are compiled with our parser, like the road agent's master back-fill. Nothing here is a runtime
dependency of the road agent: the bench is an offline yardstick.

The metric (gakumas-bench's 相对上限): the geometric mean over (problem, seed slot) of score ÷ best-known score,
the best-known being an omniscient search (GNRPA from many starts, seeing the deck order) on the same slot. The
slots' deck orders are private; each slot's turn types are public, so a converted config takes its slot's types
and our own deck shuffle.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
import unicodedata
import urllib.request
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path

from gk.config import PLANS as _PLAN_NAMES

from .master import load_road, master_dir, rivals, schedule
from .rulelang import card_db, drink_db, item_db, rules_dir

SERVER = os.environ.get("GK_GBENCH_SERVER", "https://gakumas.wiki").rstrip("/")
SETS = ("idolroad", "hif", "nia", "hajime")
TITLES = {"idolroad": "アイドルへの道", "hif": "H.I.F", "nia": "N.I.A", "hajime": "初"}
UA = "gk-exam-bench/1"   # generic: nothing about this box or its user
PLANS = {f"PLAN{i}": p for i, p in enumerate(_PLAN_NAMES, 1)}
TYPE_CODES = {1: "vo", 2: "da", 3: "vi"}
TOWER_ITEM = re.compile(r"pitem_tower_001-")
CARD_ID = re.compile(r"^(?P<id>[^/+]+)(?:\+(?P<up>\d+))?(?P<custom>/.*)?$")


def root() -> Path:
    base = Path(os.environ["GK_DATA"]) if os.environ.get("GK_DATA") else Path(__file__).resolve().parents[3] / "data"
    return base / "gbench"


# ───────────────────────────── fetch ─────────────────────────────

def _get(path: str, timeout: float = 300) -> object:
    req = urllib.request.Request(SERVER + path, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _pick(runs: list[dict], algo: str, label: str | None = None) -> dict | None:
    """The run to compare with: the most episodes on the fixed 32 seeds, then the newest."""
    pool = [r for r in runs if r.get("algo") == algo and r.get("template_seeds") == "fixed32.v1"
            and (label is None or r.get("label") == label)]
    return max(pool, key=lambda r: (r.get("episodes") or 0, r.get("finished") or ""), default=None)


def fetch(set_name: str, log=print) -> dict:
    """Download one set (3 + 1 requests: problems, the run list, the best-known run, hiro's run) and cache it as
    $GK_DATA/gbench/<set>.json. Only scores, slots and turn types of the runs are kept (no routes)."""
    if set_name not in SETS:
        raise ValueError(f"unknown set {set_name!r} (one of {', '.join(SETS)})")
    log(f"fetch {SERVER}/api/sets/{set_name}/problems")
    problems = _get(f"/api/sets/{set_name}/problems")
    runs = _get(f"/api/runs?set={set_name}")
    out = {"set": set_name, "title": TITLES[set_name], "server": SERVER, "fetched": time.time(), "problems": []}
    for p in problems:
        a = p.get("archive") or {}
        out["problems"].append({"id": p["id"], "name": p.get("name"), "family": p.get("family"), "core": p.get("core"),
                                "scene": p.get("scene") or {}, "meta": a.get("meta") or {}, "loadout": a.get("loadout") or {}})
    for key, algo, label in (("best_known", "external:best-known", None),
                             ("hiro", "external:hiro-live-chain", "baseline-livechain-b1")):
        r = _pick(runs, algo, label)
        if r is None:
            out[key] = None
            continue
        log(f"fetch {SERVER}/api/runs/{r['run']}")
        full = _get(f"/api/runs/{r['run']}")
        eps: dict[str, dict[str, list]] = {}
        for e in full.get("episodes") or []:
            eps.setdefault(e["id"], {})[str(e["seed_index"])] = [e.get("score") or 0, e.get("types") or []]
        out[key] = {"run": r["run"], "label": r.get("label"), "rules": full.get("rules"),
                    "step_seconds": full.get("step_seconds"), "finished": full.get("finished"), "episodes": eps}
    d = root()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{set_name}.json.part"
    tmp.write_text(json.dumps(out, ensure_ascii=False))
    tmp.replace(d / f"{set_name}.json")
    return out


@lru_cache(maxsize=8)
def _load(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text())


def load(set_name: str) -> dict | None:
    p = root() / f"{set_name}.json"
    return _load(str(p), p.stat().st_mtime) if p.is_file() else None


# ───────────────────────────── names ─────────────────────────────

def _norm(name: str) -> str:
    return unicodedata.normalize("NFKC", name).replace(" ", "").replace("へ", "ヘ")


@lru_cache(maxsize=4)
def _master(path: str, mtimes: tuple) -> tuple[dict, dict, dict, dict]:
    d = Path(path)
    cards = {(c["id"], c["upgrade"]): c for c in json.loads((d / "cards.json").read_text())}
    items = {i["id"]: i for i in json.loads((d / "items.json").read_text())}
    cf = d / "customs.json"
    customs = json.loads(cf.read_text()) if cf.is_file() else {}
    df = d / "drinks.json"
    drinks = {x["id"]: x for x in json.loads(df.read_text())} if df.is_file() else {}
    return cards, items, customs, drinks


def _master_mtimes(d: Path) -> tuple:
    f = d / "cards.json"
    cards_mt = f.stat().st_mtime  # raises FileNotFoundError before masterdata.py has run
    return (
        cards_mt,
        (d / "customs.json").stat().st_mtime if (d / "customs.json").is_file() else 0,
        (d / "drinks.json").stat().st_mtime if (d / "drinks.json").is_file() else 0,
    )


def master_catalogue() -> tuple[dict, dict]:
    """((card id, upgrade) → master card, item id → master item) from the master extract; FileNotFoundError
    before tools/exam/masterdata.py has run."""
    d = master_dir()
    cards, items, _, _ = _master(str(d), _master_mtimes(d))
    return cards, items


def master_customs() -> dict:
    """card name → master customs entry (options + pre-rendered variants) from $GK_DATA/master/customs.json."""
    d = master_dir()
    return _master(str(d), _master_mtimes(d))[2]


def master_drinks() -> dict:
    """drink id → master drink from $GK_DATA/master/drinks.json (empty dict when absent)."""
    d = master_dir()
    return _master(str(d), _master_mtimes(d))[3]


def _resolve_custom(mc_name: str, raw_custom: str, customs: dict) -> dict | None:
    """`/p_card_custom-...[*N]/...` → matching variant dict from master customs.json, else None."""
    cinfo = customs.get(mc_name)
    if not cinfo or not cinfo.get("options"):
        return None
    idx_by_id = {opt["id"]: i for i, opt in enumerate(cinfo["options"])}
    picks = [0] * len(cinfo["options"])
    for tok in raw_custom.lstrip("/").split("/"):
        if not tok:
            continue
        oid, _, cnt = tok.partition("*")
        if oid not in idx_by_id:
            return None
        picks[idx_by_id[oid]] += int(cnt) if cnt else 1
    for v in cinfo.get("variants") or ():
        if v.get("picks") == picks:
            return v
    return None


class Pairing:
    """master name → our rule DB's name, worked out on first ask. The same after NFKC (OCR wrote ！ as !, へ as ヘ,
    a space before +), else the closest DB name with the same upgrade mark (ratio ≥ 0.8, as
    tools/exam/mastercheck.py), kept only when that DB name has no exact master twin and this master name is in turn
    its closest (so N.I.Aパンフ（紫） does not take N.I.Aバンド(紫), whose own master entry exists)."""

    def __init__(self, master_names, db_names):
        self.by_norm = {_norm(n): n for n in db_names}
        m_norm = {_norm(n) for n in master_names}
        self.dpool = {p: [_norm(n) for n in db_names if _norm(n).endswith("+") == p and _norm(n) not in m_norm]
                      for p in (False, True)}
        self.mpool = {p: [_norm(n) for n in master_names if n.endswith("+") == p] for p in (False, True)}
        self.memo: dict[str, str | None] = {}

    def get(self, name: str) -> str | None:
        if name not in self.memo:
            k, plus = _norm(name), name.endswith("+")
            hit = None
            if k in self.by_norm:
                hit = self.by_norm[k]
            elif (near := get_close_matches(k, self.dpool[plus], n=1, cutoff=0.8)) \
                    and get_close_matches(near[0], self.mpool[plus], n=1, cutoff=0.8) == [k]:
                hit = self.by_norm[near[0]]
            self.memo[name] = hit
        return self.memo[name]


_INDEX: dict[str, tuple[tuple, Pairing, dict]] = {}


def _names(kind: str) -> tuple[Pairing, dict]:
    """(master name → DB name pairing, DB) for "card", "item", or "drink"; rebuilt when the rule DB or
    the master extract changes on disk."""
    d = rules_dir()
    md = master_dir()
    files = (d / "cards.json", d / "overrides.json", d / "items.json", d / "drinks.json",
             md / "cards.json", md / "drinks.json")
    key = tuple(f.stat().st_mtime if f.is_file() else 0 for f in files)
    got = _INDEX.get(kind)
    if got is None or got[0] != key:
        if kind == "card":
            db = card_db()
            master = sorted({m["name"] for m in master_catalogue()[0].values()})
        elif kind == "item":
            db = item_db()
            master = sorted({m["name"] for m in master_catalogue()[1].values()})
        else:
            db = drink_db()
            master = sorted({m["name"] for m in master_drinks().values()})
        got = _INDEX[kind] = (key, Pairing(master, list(db)), db)
    return got[1], got[2]


@lru_cache(maxsize=4096)
def _text_status(text: str | tuple) -> str:
    """ok / partial of a stage event or stage P item text as our parser compiles it."""
    from .compiler import compile_text
    rules, _, status = compile_text(list(text) if isinstance(text, tuple) else text)
    return "partial" if status == "partial" or _gaps(rules) else "ok"


def _gaps(rules) -> set[str]:
    """What in a rule list the engine skips: unknown text."""
    out: set[str] = set()
    if isinstance(rules, dict):
        if rules.get("do") == "unknown":
            out.add("unknown")
        for v in rules.values():
            out |= _gaps(v)
    elif isinstance(rules, list):
        for v in rules:
            out |= _gaps(v)
    return out


# ───────────────────────────── convert ─────────────────────────────

def slot_types(data: dict | None, pid: str, slot: int) -> list[str] | None:
    bk = (data or {}).get("best_known") or {}
    got = (bk.get("episodes") or {}).get(pid, {}).get(str(slot))
    if not got or not got[1]:
        return None
    return [TYPE_CODES.get(int(t), "?") for t in got[1]]


def best_known(data: dict | None, pid: str) -> dict[int, float]:
    bk = (data or {}).get("best_known") or {}
    return {int(k): v[0] for k, v in (bk.get("episodes") or {}).get(pid, {}).items()}


def convert(problem: dict, slot: int = 0, data: dict | None = None) -> dict:
    """{status, reasons, fatal, config, plan, mechanic}. `status`: "ok" (everything in the problem maps onto our rules),
    "approx" (it plays, but something the game would apply is left out or not simulated: each one is a reason),
    "no" (a deck card is not in our rule DB, or the problem cannot be built: config is None; those reasons are
    also in `fatal`)."""
    lo, meta, scene = problem.get("loadout") or {}, problem.get("meta") or {}, problem.get("scene") or {}
    reasons: list[str] = []
    fatal: list[str] = []
    try:
        mcards, mitems = master_catalogue()
        mcustoms = master_customs()
        mdrinks = master_drinks()
    except FileNotFoundError:
        return {"status": "no", "reasons": ["no master extract (tools/exam/masterdata.py)"], "config": None}
    road = load_road() or {}
    cmap, cdb = _names("card")
    imap, idb = _names("item")
    dmap, ddb = _names("drink")

    from .compiler import compile_custom, compile_item, master_item_entry

    deck, customised, gaps, partial = [], {}, {}, []
    custom_cfg: dict[str, dict] = {}
    variant_key: dict[tuple[str, str], str] = {}   # (card name, raw_custom) → deck name
    used_names: dict[str, set[str]] = {}           # base card name → raw_custom strings seen
    for raw in lo.get("produce_cards") or lo.get("deck_cards") or []:
        if not isinstance(raw, str):
            fatal.append(f"card in object form: {raw}")
            continue
        m = CARD_ID.match(raw)
        cid, up = m.group("id"), int(m.group("up") or 0)
        mc = mcards.get((cid, min(up, 1)))
        if mc is None:
            fatal.append(f"card {cid} not in master data")
            continue
        if up > 1:
            reasons.append(f"{mc['name']}: upgrade {up} played as +1")
        name = cmap.get(mc["name"])
        if name is None:
            fatal.append(f"card not in our rule DB: {mc['name']}")
            continue
        e = cdb[name]
        if (e.get("type") or "active") != (mc.get("type") or "active"):
            fatal.append(f"card {mc['name']} paired with {name}, a different type")
            continue
        deck_name = name
        raw_c = m.group("custom") or ""
        if raw_c:
            v = _resolve_custom(mc["name"], raw_c, mcustoms)
            if v is None:
                customised[name] = customised.get(name, 0) + 1
            else:
                k = (name, raw_c)
                if k not in variant_key:
                    seen_c = used_names.setdefault(name, set())
                    dname = name if not seen_c else f"{name} [c{len(seen_c) + 1}]"
                    seen_c.add(raw_c)
                    variant_key[k] = dname
                    spec = {"base": name, "variant": v}
                    custom_cfg[dname] = spec
                deck_name = variant_key[k]
                e = compile_custom(deck_name, custom_cfg[deck_name], cdb)
        else:
            used_names.setdefault(name, set()).add("")
        if e.get("status") == "partial":
            partial.append(deck_name)
        if g := _gaps(e.get("rules")) | _gaps(e.get("use_if")):
            gaps[deck_name] = sorted(g)
        deck.append(deck_name)
    if customised:
        reasons.append("customised cards played uncustomised: " + ", ".join(
            f"{n}×{k}" if k > 1 else n for n, k in customised.items()))
    for n in dict.fromkeys(partial):
        reasons.append(f"card rules partial: {n}")
    for n, g in gaps.items():
        reasons.append(f"card text not simulated ({'/'.join(g)}): {n}")

    items, item_names = [], []
    for iid in lo.get("produce_item_ids") or []:
        mi = mitems.get(iid)
        if mi is None:
            reasons.append(f"P item {iid} not in master data (left out)")
            continue
        if TOWER_ITEM.match(iid):   # a stage's own P item: only its master text exists (like the stage events)
            items.append(list(mi["lines"]))
            item_names.append(f"{mi['name']} (stage)")
            if compile_item(master_item_entry(mi))["status"] == "partial":
                reasons.append(f"stage P item rules partial: {mi['name']} 「{''.join(mi['lines'])}」")
            continue
        name = imap.get(mi["name"])
        if name is None:
            reasons.append(f"P item not in our rule DB (left out): {mi['name']}")
            continue
        e = idb[name]
        # The name DB retains one default. A known ID can identify a different
        # challenge family or stage variant with exactly the same display name.
        if mi["lines"] != e.get("source_text") and any(
                other["name"] == mi["name"] and other["id"] != iid for other in mitems.values()):
            e = compile_item(master_item_entry(mi))
        if e.get("status") == "partial" or _gaps(e.get("rules")):
            reasons.append(f"P item rules partial: {name}")
        items.append(list(e.get("source_text") or []))
        item_names.append(name)

    drinks: list[str] = []
    for did in lo.get("drink_ids") or []:
        md = mdrinks.get(did)
        if md is None:
            reasons.append(f"P drink {did} not in master data (left out)")
            continue
        name = dmap.get(md["name"])
        if name is None:
            reasons.append(f"P drink not in our rule DB (left out): {md['name']}")
            continue
        e = ddb[name]
        if e.get("status") == "partial" or _gaps(e.get("rules")):
            reasons.append(f"P drink rules partial: {name}")
        drinks.append(name)

    for key, what in (("support_cards", "support cards"),
                      ("memory_ability_ids", "memory abilities"), ("main_item_enchant_ids", "customised P item effects"),
                      ("lesson_start_enchant_ids", "lesson-start effects"), ("research_card_ids", "research cards")):
        if v := lo.get(key):
            reasons.append(f"{what} not simulated: {len(v)}")

    events: dict[str, str] = {}
    stage = rv = None
    ex = lo.get("exam") or {}
    gid = ex.get("produce_exam_gimmick_effect_group_id") or lo.get("gimmick_group_id")
    if gm := re.match(r"p_exam_gimmick-tower_001-(?P<key>[a-z_]+-\d{4})-stage_(?P<n>\d+)$", gid or ""):
        stage = int(gm.group("n"))
        events = {str(t): txt for t, txt in schedule(road, gm.group("key"), stage).items()}
        for t, txt in events.items():
            if _text_status(txt) == "partial":
                reasons.append(f"stage event rules partial: T{t} 「{txt}」")
        if not events and road:
            reasons.append(f"no master events for {gm.group('key')} stage {stage}")
        idol = (road.get("towers") or {}).get((lo.get("tower_id") or "").rsplit("-", 1)[-1])
        rv = rivals(road, idol, gm.group("key"), stage) if idol else None
    elif gid:
        reasons.append(f"exam gimmicks not simulated ({gid})")

    turns = int(meta.get("turns") or scene.get("turns") or 0)
    if turns <= 0:
        fatal.append("no turn count")
    types = slot_types(data, problem["id"], slot)
    if types is None:
        types = ["?"] * turns
        reasons.append("no turn types for this slot (all ?)")
    types = (types + ["?"] * turns)[:turns]
    is_lesson = (scene.get("kind") == "lesson") or (lo.get("round") == "lesson")
    permils = lo.get("score_bonus_permils") or []
    if len(permils) != 3:
        if is_lesson:
            permils = [1000, 1000, 1000]
        else:
            fatal.append("no score multipliers")
            permils = [1000, 1000, 1000]
    mults = {k: round(v / 1000, 4) for k, v in zip(("vo", "da", "vi"), permils)}
    if lo.get("lesson_limit_up_score"):
        reasons.append("lesson score cap not simulated")

    char = (lo.get("idol_card_id") or "").split("-")[1:2]
    idol = (road.get("towers") or {}).get(char[0]) if char else None
    plan = PLANS.get(scene.get("plan") or "", scene.get("plan") or "")
    status = "no" if fatal else ("approx" if reasons else "ok")
    config = None
    if not fatal:
        config = {
            "idol": idol or lo.get("idol_card_id"), "stage": stage, "stamina": int(lo.get("starting_stamina") or 30),
            "max_stamina": int(lo.get("max_stamina") or lo.get("starting_stamina") or 30),
            "mults": mults, "turns": types, "events": events, "items": items, "drinks": drinks,
            "extra_draw": 0, "deck": deck, "custom": custom_cfg,
            "gbench": {"set": (data or {}).get("set"), "id": problem["id"], "name": problem.get("name"), "slot": slot,
                       "item_names": item_names, "status": status, "reasons": reasons,
                       "best_known": best_known(data, problem["id"]).get(slot)},
        }
        if is_lesson:
            config["is_lesson"] = True
        if rv:
            config["rivals"] = rv
            config["target"] = rv[0]["max"] + 1
    return {"status": status, "reasons": fatal + reasons, "fatal": fatal, "config": config, "plan": plan,
            "mechanic": scene.get("mechanic") or meta.get("mechanic")}


# ───────────────────────────── results and summaries ─────────────────────────────

def results_path() -> Path:
    return root() / "results.json"


def load_results() -> dict:
    """{"<set>/<id>": {solver: {budget, scores: {slot: score}, ratio, mean}, "miss": [...]}} from tools/exam/gbench.py."""
    p = results_path()
    if not p.is_file():
        return {}
    return _load(str(p), p.stat().st_mtime)


def geo_ratio(pairs: list[tuple[float, float]]) -> float | None:
    """gakumas-bench's vs-oracle ratio: exp(mean(log(score / best-known))) over pairs with both > 0."""
    logs = [math.log(a / b) for a, b in pairs if a > 0 and b > 0]
    return math.exp(statistics.fmean(logs)) if logs else None


NOTES = Path(__file__).resolve().parent / "gbench_notes.json"


def notes() -> dict[str, str]:
    """Hand-written miss analysis, "<set>/<id>" → text (server/gk/exam/gbench_notes.json, in git)."""
    if not NOTES.is_file():
        return {}
    return {k: v for k, v in _load(str(NOTES), NOTES.stat().st_mtime).items() if not k.startswith("_")}


def _figures(data: dict, res: dict) -> dict:
    """Set-level ratios: hiro's published run, and each of our solvers over all its games, plus both on the games
    they share (hiro played slot 0 only)."""
    set_name = data["set"]
    hiro_eps = (data.get("hiro") or {}).get("episodes") or {}
    hp = []
    for pid, eps in hiro_eps.items():
        bk = best_known(data, pid)
        hp += [(v[0], bk[int(k)]) for k, v in eps.items() if int(k) in bk]
    out = {"hiro": {"games": len(hp), "ratio": geo_ratio(hp),
                    "step_seconds": (data.get("hiro") or {}).get("step_seconds")} if hp else None, "solvers": {}}
    per: dict[str, list] = {}
    for key, r in res.items():
        if not key.startswith(set_name + "/"):
            continue
        pid = key.split("/", 1)[1]
        bk = best_known(data, pid)
        h = {int(k): v[0] for k, v in hiro_eps.get(pid, {}).items()}
        for solver, x in r.items():
            if solver in ("miss",) or not isinstance(x, dict):
                continue
            for slot, sc in (x.get("scores") or {}).items():
                if int(slot) in bk:
                    per.setdefault(solver, []).append((sc, bk[int(slot)], h.get(int(slot)), x.get("budget")))
    for solver, xs in per.items():
        both = [x for x in xs if x[2]]
        out["solvers"][solver] = {"games": len(xs), "budget": xs[0][3], "ratio": geo_ratio([(a, b) for a, b, _, _ in xs]),
                                  "shared_games": len(both), "ratio_shared": geo_ratio([(a, b) for a, b, _, _ in both]),
                                  "hiro_shared": geo_ratio([(c, b) for _, b, c, _ in both])}
    return out


def sets() -> list[dict]:
    """Every known set: whether it is cached, and its figures when it is."""
    res = load_results()
    out = []
    for s in SETS:
        data = load(s)
        row = {"set": s, "title": TITLES[s], "cached": data is not None}
        if data is not None:
            counts = {"ok": 0, "approx": 0, "no": 0}
            for p in data["problems"]:
                counts[convert(p, 0, data)["status"]] += 1
            row.update({"fetched": data.get("fetched"), "problems": len(data["problems"]), "convertible": counts,
                        "best_known_run": (data.get("best_known") or {}).get("run"),
                        "hiro_run": (data.get("hiro") or {}).get("run"), **_figures(data, res)})
        out.append(row)
    return out


def summary(set_name: str) -> dict | None:
    """The console's list: the set's figures and one row per problem (docs/architecture.md, gakumas-bench)."""
    data = load(set_name)
    if data is None:
        return None
    res = load_results()
    note = notes()
    rows = []
    hiro_eps = ((data.get("hiro") or {}).get("episodes") or {})
    for p in data["problems"]:
        conv = convert(p, 0, data)
        bk = best_known(data, p["id"])
        hiro = {int(k): v[0] for k, v in hiro_eps.get(p["id"], {}).items()}
        r = res.get(f"{set_name}/{p['id']}") or {}
        scene = p.get("scene") or {}
        rows.append({
            "id": p["id"], "name": p.get("name"), "stage": (p.get("meta") or {}).get("stage") or scene.get("stage"),
            "idol": (conv.get("config") or {}).get("idol"), "idol_card": (p.get("loadout") or {}).get("idol_card_id"),
            "plan": conv.get("plan"), "mechanic": conv.get("mechanic"), "turns": (p.get("meta") or {}).get("turns"),
            "deck_size": len((p.get("loadout") or {}).get("produce_cards") or (p.get("loadout") or {}).get("deck_cards") or []),
            "core": p.get("core"), "convertible": conv["status"], "reasons": conv["reasons"],
            "best_known": {"mean": statistics.fmean(bk.values()) if bk else None, "slot0": bk.get(0), "slots": len(bk)},
            "hiro": {"slot0": hiro.get(0), "ratio": geo_ratio([(hiro[k], bk[k]) for k in hiro if k in bk])} if hiro else None,
            "deck": (conv.get("config") or {}).get("deck"),
            "items": ((conv.get("config") or {}).get("gbench") or {}).get("item_names"),
            "results": {k: v for k, v in r.items() if k != "miss"}, "miss": r.get("miss") or [],
            "note": note.get(f"{set_name}/{p['id']}"),
        })
    return {"set": set_name, "title": data.get("title"), "fetched": data.get("fetched"),
            "best_known_run": (data.get("best_known") or {}).get("run"), "hiro_run": (data.get("hiro") or {}).get("run"),
            **_figures(data, res), "problems": rows}


def problem(set_name: str, pid: str, slot: int = 0) -> dict | None:
    """convert() of one cached problem on one seed slot (its turn types), or None when the set or id is unknown."""
    data = load(set_name)
    p = next((x for x in (data or {}).get("problems", []) if x["id"] == pid), None)
    return None if p is None else convert(p, slot, data)
