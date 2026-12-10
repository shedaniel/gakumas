"""The gakumasu-diff pin, the hand-copied value registry and masterdata.py --update's diff (made-up data only)."""
import importlib.util
import re
from pathlib import Path

from gk.exam import master, master_values, memsets, sim

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("masterdata", ROOT / "tools" / "exam" / "masterdata.py")
masterdata = importlib.util.module_from_spec(spec)
spec.loader.exec_module(masterdata)


def test_pin_is_the_one_place():
    p = master.pin()
    assert re.fullmatch(r"[0-9a-f]{40}", p["commit"]) and p["repo"] == "vertesan/gakumasu-diff"
    assert masterdata.COMMIT == p["commit"] and masterdata.PIN_FILE == master.PIN_FILE
    sha = re.compile(r"\b[0-9a-f]{40}\b")
    hits = []
    for d in ("server/gk", "server/tests", "tools", "web/src"):
        for f in (ROOT / d).rglob("*"):
            if f.suffix in (".py", ".ts", ".tsx", ".sh") and "node_modules" not in f.parts:
                if p["commit"] in f.read_text(errors="ignore"):
                    hits.append(str(f.relative_to(ROOT)))
    assert not hits, f"the pinned SHA is hard-coded in {hits}: read gk.exam.master.pin() / master_pin.json"
    assert sha.search(master.PIN_FILE.read_text())


def test_stale():
    want = master.pin()["commit"]
    assert master.stale({"commit": want}) is None
    assert "rerun" in master.stale({"commit": "0" * 40})
    assert "no master extract" in master.stale(None)


def _constants() -> dict:
    """ExamSetting fields that give exactly the engine's values (made up from the code, not copied data)."""
    c = {}
    for v in master_values.REGISTRY:
        code = v.code()
        if len(v.fields) > 1:
            c.update(dict(zip(v.fields, code)))
        elif isinstance(code, tuple):
            c[v.fields[0]] = list(code)
        elif v.name.startswith("sim.META_SCORE[支度]"):
            c[v.fields[0]] = round((1 - code) * 1000)
        elif v.name.startswith("sim.META_SCORE[披露]") or v.name == "sim.DOUBLE_COST_MULT":
            c[v.fields[0]] = round((code - 1) * 1000)
        elif v.name == "sim.META_GAIN[披露]":
            c[v.fields[0]] = -code
        elif isinstance(code, float):
            c[v.fields[0]] = round(code * 1000)
        else:
            c[v.fields[0]] = code
    return c


def _road(**const) -> dict:
    return {"constants": {**_constants(), **const},
            "schedules": {f"{f}-0001": {} for f in memsets.PLAN_FAMILY.values()}}


def test_registry_matches_code_built_constants():
    rows = master_values.check(_road())
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]
    assert master_values.problems(_road()) == []


def test_registry_flags_a_moved_value():
    bad = master_values.problems(_road(examGimmickParameterDebuffPermil=700))
    assert [r["name"] for r in bad] == ["sim.BAD_MULT"] and bad[0]["master"] == 0.7
    assert master_values.problems(_road(handLimit=6))[0]["name"] == "sim.HAND_MAX"
    road = _road()
    del road["schedules"][f"{memsets.PLAN_FAMILY['全力']}-0001"]
    assert [r["name"] for r in master_values.problems(road)] == ["memsets.PLAN_FAMILY[全力]"]
    road = _road()
    del road["constants"]["turnStartDistribute"]
    assert [r["name"] for r in master_values.problems(road)] == ["sim.DRAW_PER_TURN"]


def test_registry_known_difference_holds_only_at_its_value(monkeypatch):
    sample = master_values.Value(
        "sim.ANXIETY_MULT", lambda: 0.67, ("examBlockAddDownPermil",), lambda x: x / 1000,
        known="test known diff", accepted=0.667,
    )
    monkeypatch.setattr(master_values, "REGISTRY", (sample,))
    rows = {r["name"]: r for r in master_values.check(_road(examBlockAddDownPermil=667))}
    assert not rows[sample.name]["ok"] and rows[sample.name]["known"]
    assert sample.name not in [r["name"] for r in master_values.problems(_road(examBlockAddDownPermil=667))]
    assert sample.name in [r["name"] for r in master_values.problems(_road(examBlockAddDownPermil=717))]


def test_registry_reads_code_live(monkeypatch):
    road = _road()
    monkeypatch.setattr(sim, "REST_HEAL", sim.REST_HEAL + 1)
    assert [r["name"] for r in master_values.problems(road)] == ["sim.REST_HEAL"]


def test_summarise():
    card = lambda i, name, lines: {"id": i, "upgrade": 0, "name": name, "lines": lines}  # noqa: E731
    old = {"road": {"commit": "a", "towers": {"xx": "架空A"},
                    "schedules": {"exam_review-0001": {"1": [{"turn": 2, "text": "甲"}], "2": []}},
                    "rivals": {"xx": {"exam_review": {"1": [{"place": 1, "min": 1, "max": 2}]}}},
                    "constants": {"handLimit": 5}, "exam_configs": {"k1": {"criteria": [1, 2, 3]}}},
           "cards": [card("c1", "架空カード", ["パラメータ+1"]), card("c2", "消える札", [])],
           "items": [], "customs": {"架空カード": {"options": []}}}
    new = {"road": {"commit": "b", "towers": {"xx": "架空A", "yy": "架空B"},
                    "schedules": {"exam_review-0001": {"1": [{"turn": 2, "text": "乙"}], "2": []}},
                    "rivals": {"xx": {"exam_review": {"1": [{"place": 1, "min": 1, "max": 3}]}}},
                    "constants": {"handLimit": 6}, "exam_configs": {"k1": {"criteria": [1, 2, 3]}}},
           "cards": [card("c1", "架空カード", ["パラメータ+2"]), card("c3", "新しい札", [])],
           "items": [], "customs": {"架空カード": {"options": []}}}
    text = "\n".join(masterdata.summarise(old, new))
    assert "towers (idols): +1 −0 ~0" in text and "added yy" in text
    assert "road schedules: stage: +0 −0 ~1" in text and "exam_review-0001/1" in text
    assert "rivals: idol/family/stage: +0 −0 ~1" in text and "xx/exam_review/1" in text
    assert "handLimit 5 → 6" in text
    assert "cards: +1 −1 ~1" in text and "新しい札" in text and "消える札" in text and "changed 架空カード" in text
    assert "exam configs" not in text and "card customisations" not in text
    assert masterdata.summarise(old, old) == ["no change in the extract"]


def test_check_view(tmp_path):
    data = tmp_path / "data"
    (data / "master").mkdir(parents=True)
    (data / "road").mkdir()
    (data / "road" / "x.json").write_text("{}")
    staged = data / "master" / ".next"
    staged.mkdir()
    (staged / "road.json").write_text('{"commit": "new"}')
    view = masterdata.check_view(data, staged)
    assert (view / "road" / "x.json").read_text() == "{}"
    assert (view / "master" / "road.json").read_text() == '{"commit": "new"}'
    assert not (view / view.name).exists()


def test_unmatched():
    text = "a-1.json: exam_review-0001 stage 1 (fit 1.0), target 9\n    T2 only\nb-x.json: no master match\n"
    assert masterdata.unmatched(text) == {"b-x.json"}
