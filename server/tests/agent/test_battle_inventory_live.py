"""A drink remains held until the transaction completes. A partial frame cannot clear the UI."""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import pytest

from gk.agent import produce, road
from gk.agent.scene import View

DATA = Path(__file__).resolve().parents[3] / "data"
ALIAS = "アイスコーヒ一"
COFFEE = "アイスコーヒー"


def saved(name):
    path = DATA / f"produce/reviews/20261212-{name}.json"
    if not path.is_file():
        pytest.skip("local W18 receipt")
    scene = json.loads(path.read_text())
    return produce._as_view(scene["payload"]), cv2.imread(str(path.with_suffix(".jpg")))


def test_display_tracks_fresh_row_and_confirmed_spend():
    send = AsyncMock()
    run = SimpleNamespace(service=SimpleNamespace(send=send))
    st = produce.ProduceState("verified")
    st.drinks = []
    st._weekly_payload = produce.build_live_payload(st, active=True, in_battle=True, step=9)
    run.road_inventory = lambda names, source: produce._publish_battle_inventory(run, st, names, source)
    asyncio.run(road._notify_inventory(run, [ALIAS], "toolbar"))
    assert st._weekly_payload["drinks"] == [COFFEE] and st._weekly_payload["step"] == 9
    assert not st.drinks and st._weekly_payload["in_battle"]
    asyncio.run(road._notify_inventory(run, [], "partial"))
    assert st._weekly_payload["drinks"] == [COFFEE] and send.await_count == 1
    asyncio.run(road._notify_inventory(run, [], "confirmed_use"))
    assert st._weekly_payload["drinks"] == [] and send.await_count == 2
    assert json.loads(send.await_args.args[0])["payload"]["drink_observation"] == "confirmed_use"


def test_annotated_drink_slot_compaction_and_status_overlay():
    for name, count in (("w18drink",2), ("w18drink3",1), ("w18drink3new",0)):
        _, frame = saved(name)
        icons = road.read_battle_drinks(frame, zukan_root=DATA/"zukan", held_row=True)
        assert len(icons) == count
        if not count:
            assert not road.complete_drink_bar(frame, icons)
            continue
        mirror = ["厳選初星マキアート" if count == 2 else None, COFFEE]
        assert road.complete_drink_bar(frame, icons)
        assert road.name_key(icons[-1][1]) == COFFEE
        assert road.drink_screen_coord(mirror, 1, live_drinks=icons) == (count-1,icons[-1][2])


@pytest.mark.parametrize("kind", ["missing_title","missing_use","different","duplicate","stale","dim"])
def test_retry_only_reads_an_incomplete_modal_once(monkeypatch,kind):
    modal, _ = saved("drinkobs-10554")
    assert road._drink_modal_matches(modal, ALIAS)
    early = deepcopy(modal)
    early.ts -= 1
    title = next(e for e in early.elements if e.kind == "text" and e.text == COFFEE)
    use = road._drink_button(early,"使う")
    if kind in ("missing_title", "stale"):
        early.elements.remove(title)
    elif kind == "missing_use":
        early.elements.remove(use)
    elif kind == "duplicate":
        early.elements.append(replace(title))
    elif kind == "different":
        title.text = "厳選初星マキアート"
    elif kind == "dim":
        use.state = "dim"
    if kind=="stale":
        modal.ts = early.ts
    r = SimpleNamespace(poke=AsyncMock(),tap=AsyncMock(),road_produce=True,
        _scene=AsyncMock(side_effect=[early,modal,View([],modal.ts+1)]))
    monkeypatch.setattr(road,"nap",AsyncMock())
    ok = asyncio.run(road.use_drink(r,1,ALIAS,coord=title.centre,cur_view=View([],early.ts-1)))
    assert ok == (kind in ("missing_title","missing_use"))
    assert r.poke.await_count == 1
    assert [a.args[0].text for a in r.tap.await_args_list if a.args[0].text == "使う"] == (["使う"] if ok else [])
    assert r._scene.await_count == (3 if ok else (2 if kind=="stale" else 1))


def test_resume_preserves_verified_duplicate_preview_checks(tmp_path):
    from gk.exam import traces
    files = list((DATA/"road/traces").glob("*-produce-final-1797101489.jsonl"))
    if not files:
        pytest.skip("local W18 trace")
    cfg = traces.compiled(json.loads(traces.snapshot_path(files[0]).read_text()))
    rows, _ = traces.read_file(files[0])
    assert len(rows) >= 4 and cfg["deck"].count("楽観的+") == 2
    root = tmp_path/"road/traces"
    root.mkdir(parents=True)
    fn = root / files[0].name
    fn.write_text("".join(json.dumps(row)+"\n" for row in rows[:4]))
    traces.snapshot_path(fn).write_text(json.dumps(cfg))
    r = SimpleNamespace(road_trace=fn.name, service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                        step=AsyncMock())
    partial = dict(cfg, deck=[n for n in cfg["deck"] if n!="楽観的+"]+["楽観的+"], custom_instances={})
    m = road.Mirror(partial["deck"], [1.0]*12, 32, road.load_cards())
    asyncio.run(road.resume_from_trace(r, m, partial, 3, {"turns_left":10, "held_drinks":[ALIAS]}))
    assert m.replayed_training["楽観的+"]["pick_counts"] == [0,2,1]
    assert m.remaining_drinks() == [COFFEE]
