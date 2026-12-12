"""Archived interrupted-exam checks. The only filesystem writes use a temporary data root."""
import asyncio
import json
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import exam_checkpoint as cache, pile_scan, road
from gk.config import CONFIG
from gk.exam import traces


def archived(root, turn=4):
    source = next((CONFIG.data / "road/traces").glob("*1797087333.jsonl"), None)
    if not source:
        pytest.skip("requires December 12 W10 trace")
    cfg = json.loads(traces.snapshot_path(source).read_text())
    lines = source.read_text().splitlines()
    end = next(i for i, line in enumerate(lines)
               if json.loads(line).get("kind") == "resume" and json.loads(line)["turn"] == turn)
    # Never let the verifier see the next play. Only its pre-play HUD serves
    # as a controlled observation where two separate OCR passes weren't saved.
    row = json.loads(lines[end+1])
    path = root / "road/traces" / source.name
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(lines[:end])+"\n")
    traces.snapshot_path(path).write_text(json.dumps(cfg))
    saved_runs = CONFIG.data / "produce/runs"
    last, frame = {2: ("145411", "t2"), 4: ("145954", "t4dial"), 7: ("151342", "t7")}[turn]
    ids = sorted(f.stem for f in saved_runs.glob("20261212-*Agitato*.json") if "145411" <= f.stem[9:15] <= last)
    (root / "produce").mkdir()
    (root / "produce/runs").symlink_to(saved_runs.resolve())
    for name in ("zukan", "master"):
        (root / name).symlink_to((CONFIG.data / name).resolve())
    previous = json.loads((saved_runs / (ids[-1] + ".json")).read_text())
    spec = previous["last_battle_spec"]
    current = dict(idol=previous["idol"], stage_key=cfg["stage_key"], trace=path.name,
                   t=json.loads(lines[end-1])["t"])
    (root / "road/current.json").write_text(json.dumps(current))
    shot = cv2.imread(str(CONFIG.data / "produce/reviews" / ("20261212-reopen-w10"+frame+".jpg")))
    hud = dict(**row["hud"], frame=shot, turns_left=row["turns_left"], type=row["type"], mult=row["mult"],
               skip=True, select=False, hand=list(zip(row["hand"], range(len(row["hand"])))), exact_slots=True)
    schedule = dict(current=turn, later={k-turn+1:t for k,t in enumerate(cfg["turns"]) if k>=turn},
                    pct={k:round(v*100) for k,v in cfg["mults"].items()}, pass_rank=cfg["pass_rank"],
                    events={int(i)-turn: t for i,t in cfg["events"].items() if int(i) > turn})
    run = SimpleNamespace(args={"resume_exam":ids[-1], "idol":previous["idol"]},
                          service=SimpleNamespace(cfg=SimpleNamespace(data=root)),
                          exam_resume_scope=(previous["campaign_origin"], ids),
                          verified_exam=("midterm", schedule, hud["turns_left"]),
                          verified_exam_hud=dict(hud), step=lambda *a: asyncio.sleep(0))
    return run, hud, spec, path


def test_real_t4_proves_generated_inventory_without_promoting_a_scan(tmp_path):
    run, hud, spec, path = archived(tmp_path)
    original = traces.snapshot_path(path).read_bytes()
    cfg, icons = road.verified_exam_opening(run, hud, spec)
    assert [n for _, n, _ in icons] == ["初星水", "初星ホエイプロテイン"]
    assert cfg["deck_read"]["resume"]["replayed_counts"] == {"手札": 3, "山札": 6, "捨札": 7, "除外": 4}
    assert len(cfg["deck"]) == 17 and cfg["deck_read"]["complete"] is False
    assert pile_scan.permanent_inventory(cfg["deck"], cfg["deck_read"], spec["deck"])[0] is None
    assert traces.snapshot_path(path).read_bytes() == original


@pytest.mark.parametrize("turn", [2, 4, 7])
def test_real_resume_scan_branch(tmp_path, turn, monkeypatch):
    run, hud, spec, path = archived(tmp_path, turn)

    class EndOfCheck(Exception):
        pass

    async def scan(*args, **kwargs):
        raise EndOfCheck("fresh scan")

    async def statuses(*args):
        raise EndOfCheck("verified replay")

    monkeypatch.setattr(road, "wait_ready", lambda *args: asyncio.sleep(0, result=hud))
    monkeypatch.setattr(road, "read_piles", scan)
    monkeypatch.setattr(road, "read_statuses", statuses)
    monkeypatch.setattr(road, "CATALOGUE", [])
    with pytest.raises(EndOfCheck, match="verified replay" if turn == 4 else "fresh scan"):
        asyncio.run(road.play_battle(run, drinks=[], battle_spec=spec))


def test_cache_rejects_corrupted_identity_hand_and_ledger(tmp_path, monkeypatch):
    run, hud, spec, path = archived(tmp_path)
    names = ["初星水", "初星ホエイプロテイン"]
    monkeypatch.setattr(road, "battle_drink_read", lambda *_: ([(i, n, None) for i, n in enumerate(names)], True))
    assert road.verified_exam_opening(run, hud, spec)[0]
    for delta in ({"score": 0}, {"turns_left": 6}, {"genki": None}, {"hp": 1}, {"hand_partial": True},
                  {"select": True}, {"exact_slots": False}, {"hand": hud["hand"][::-1]}):
        assert road.verified_exam_opening(run, hud | delta, spec) == (None, None)
    for delta in ({"deck": spec["deck"][:-1]}, {"plan": "ロジック"}, {"kind": "final"},
                  {"challenge_triggers": {}}, {"items": []}):
        assert road.verified_exam_opening(run, hud, spec | delta) == (None, None)
    names.reverse()
    assert road.verified_exam_opening(run, hud, spec) == (None, None)
    names.reverse()
    snap = traces.snapshot_path(path)
    cfg = json.loads(snap.read_text())
    for delta in ({"complete": False}, {"tab_count": 16}, {"opening": False}, {"source": "tracked"},
                  {"zones": cfg["deck_read"]["zones"] | {"除外": ["眠気"]}}):
        snap.write_text(json.dumps(cfg | {"deck_read": cfg["deck_read"] | delta}))
        assert road.verified_exam_opening(run, hud, spec) == (None, None)
    snap.write_text(json.dumps(cfg))
    with path.open("a") as file:
        file.write('{"partial":')
    assert road.verified_exam_opening(run, hud, spec) == (None, None)


def test_drink_spend_must_match_original_slots_and_current_toolbar():
    cfg = {"drinks": ["A", "B"], "deck_read": {"zones": {"手札": ["眠気"]}}, "turns": ["vi"]}
    row = dict(turn=1, turns_left=1, hand=["眠気"], hand_count=1, hand_partial=False, play="drink:B",
               drink_slot=1, drink_slots=["A", "B"])
    for change in ({"drink_slots": ["A", "C"]}, {"drink_slot": 0}):
        with pytest.raises(ValueError, match="drink spend"):
            cache.verify_history(cfg, [row | change], [], 1, {}, ["A"])
    with pytest.raises(ValueError, match="drink inventory"):
        cache.verify_history(cfg, [row], [], 1, {}, ["A", "B"])


def test_bad_eligibility_refreshes_without_fabricating_cards(tmp_path, monkeypatch):
    run, hud, spec, path = archived(tmp_path)
    names = ["初星水", "初星ホエイプロテイン"]
    icons = [(i, n, None) for i, n in enumerate(names)]
    monkeypatch.setattr(road, "battle_drink_read", lambda *_: (icons, False))
    assert road.verified_exam_opening(run, hud, spec) == (None, None)
    monkeypatch.setattr(road, "battle_drink_read", lambda *_: (icons, True))
    # A matching pair of readings still cannot take a copy out of exclusion.
    illegal = hud | {"hand": [("大声援+", x) for _, x in hud["hand"]]}
    run.verified_exam_hud = illegal
    assert road.verified_exam_opening(run, illegal, spec) == (None, None)
    run.verified_exam_hud = hud
    lines = path.read_text().splitlines()
    first = json.loads(lines[1])
    first["hand"][0] = "存在しないカード"
    lines[1] = json.dumps(first)
    path.write_text("\n".join(lines))
    assert road.verified_exam_opening(run, hud, spec) == (None, None)
