"""The Memories view's read-only routes (gk.gateway.memweb): catalogues, thumbs, cached rankings."""
import json
import os

import pytest

from gk.gateway import memweb

IDOL = "テスト"
MTIME = 1796790000


def row(key, deck, mean, src="read"):
    main, *subs = key.split(" + ")
    return {"key": key, "main": main, "subs": subs, "plan": "好印象", "deck": deck, "stamina": 50,
            "pct_source": {"vo": src, "da": src, "vi": src}, "greedy": {"mean": mean, "p10": mean - 1, "p90": mean + 1},
            "race": None, "pct_unresolved": src != "read", "deck_vs_power_top": {"in": ["wrong"], "out": []}}


@pytest.fixture
def road(tmp_path):
    road = tmp_path / "road"
    mem = road / "memories"
    (mem / IDOL / "preview").mkdir(parents=True)
    cat = {"idol": IDOL, "scraped": 1.0, "stage": 26, "groups": [{"p_idol": "G", "plan": "好印象"}],
           "memories": [{"key": "G#0", "group": "G", "power": 10, "thumb": f"memories/{IDOL}/G#0.png", "cards": []},
                        {"key": "G#1", "group": "G", "power": 9, "thumb": f"memories/{IDOL}/G#1.png", "cards": []}]}
    (mem / f"{IDOL}.json").write_text(json.dumps(cat, ensure_ascii=False))
    os.utime(mem / f"{IDOL}.json", (MTIME, MTIME))
    (mem / IDOL / "G#0.png").write_bytes(b"\x89PNG")
    (mem / IDOL / "preview" / "G#0.png").write_bytes(b"\x89PNG")
    (road / "secret.png").write_bytes(b"\x89PNG")
    ms = road / "memsets"
    ms.mkdir()
    base = row("G#0 + G#1", ["a", "b", "b"], 100, "fit@stage 26")
    top = row("G#1 + G#0", ["a", "b", "c"], 120, "fit@stage 26")
    ranked = {"idol": IDOL, "stage": 24, "max_score": True, "target": 200, "baseline": base,
              "finalists": [top["key"], base["key"]], "sets": [top, base], "stability": {"top_resolved": False}}
    (ms / f"{IDOL}-24-{MTIME}.json").write_text(json.dumps(ranked, ensure_ascii=False))
    (ms / f"{IDOL}-24-{MTIME - 50}.json").write_text("{}")  # an older catalogue's ranking
    rer = dict(ranked, baseline=None, sets=[row(top["key"], top["deck"], 130), row(base["key"], base["deck"], 90)])
    (ms / f"{IDOL}-24-{MTIME}-rerank.json").write_text(json.dumps(rer, ensure_ascii=False))
    (ms / f"{IDOL}-24-{MTIME}-reads.json").write_text(json.dumps({top["key"]: {"vo_pct": 1}}, ensure_ascii=False))
    chosen = {"order": rer["sets"], "baseline": base["key"], "measured": {}, "result": rer}
    (ms / f"{IDOL}-24-{MTIME}-chosen.json").write_text(json.dumps(chosen, ensure_ascii=False))
    (ms / f"{IDOL}-25-{MTIME}.json").write_text("{not json")  # being written
    (ms / "stray.json").write_text("{}")
    return road


def test_idols(road):
    (x,) = memweb.idols(road)
    assert x["idol"] == IDOL and x["memories"] == 2 and x["stage"] == 26 and x["ranked_stages"] == [24, 25]
    assert x["groups"] == [{"p_idol": "G", "plan": "好印象"}]
    assert memweb.idols(road.parent / "none") == []


def test_catalogue_adds_preview_and_drops_missing_thumbs(road):
    c = memweb.catalogue(road, IDOL)
    a, b = c["memories"]
    assert a["preview"] == f"memories/{IDOL}/preview/G#0.png" and a["thumb"] == f"memories/{IDOL}/G#0.png"
    assert b["preview"] is None and b["thumb"] is None
    assert c["mtime"] == MTIME
    assert "preview" not in memweb._load(road / "memories" / f"{IDOL}.json")["memories"][0]
    assert memweb.catalogue(road, "nobody") is None
    assert memweb.catalogue(road, "../memsets/x") is None


def test_rankings(road):
    r = memweb.rankings(road, IDOL)
    s24, s25 = r["stages"]
    assert s24["stage"] == 24 and s24["current"] and s24["older"] == [MTIME - 50]
    assert [x["rank"] for x in s24["sets"]] == [0, 1]
    assert s24["sets"][0]["deck_vs_baseline"] == {"in": ["c"], "out": ["b"]}
    assert s24["sets"][0]["pct_other_stage"] and s24["baseline"]["key"] == "G#0 + G#1"
    # the rerank file has no baseline of its own; its rows diff against the ranking's
    assert s24["rerank"]["sets"][0]["deck_vs_baseline"] == {"in": ["c"], "out": ["b"]}
    assert not s24["rerank"]["sets"][0]["pct_other_stage"]
    assert s24["chosen"]["order"][0] == "G#1 + G#0" and s24["chosen"]["baseline"] == "G#0 + G#1"
    assert s24["measured"] == {"G#1 + G#0": {"vo_pct": 1}}
    assert s24["meta"]["target"] == 200 and s24["meta"]["total_sets"] == 2
    assert "error" in s25
    assert memweb.rankings(road, "nobody") is None


def test_rankings_top_keeps_finalists(road):
    s = memweb.rankings(road, IDOL, top=1)["stages"][0]
    assert [x["key"] for x in s["sets"]] == ["G#1 + G#0", "G#0 + G#1"]  # the second is a finalist


def test_image_paths_stay_inside_memories(road):
    assert memweb.image(road, f"{IDOL}/G#0.png") is not None
    assert memweb.image(road, f"{IDOL}/preview/G#0.png") is not None
    assert memweb.image(road, f"{IDOL}/G#1.png") is None
    assert memweb.image(road, f"{IDOL}.json") is None
    assert memweb.image(road, "../secret.png") is None
    assert memweb.image(road, f"{IDOL}/../../secret.png") is None
    assert memweb.image(road, str(road / "secret.png")) is None


def test_routes(road, monkeypatch):
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    monkeypatch.setattr(gw, "ROAD", road)
    c = tc.TestClient(gw.app)
    assert c.get("/api/memories").json()[0]["idol"] == IDOL
    assert c.get(f"/api/memories/{IDOL}").json()["mtime"] == MTIME
    assert c.get("/api/memories/nobody").status_code == 404
    assert c.get("/api/memories/nobody/rankings").status_code == 404
    assert c.get(f"/api/memories/{IDOL}/rankings?top=x").status_code == 400
    assert len(c.get(f"/api/memories/{IDOL}/rankings?top=1").json()["stages"][0]["sets"]) == 2
    assert c.get(f"/road/memories/{IDOL}/G%230.png").status_code == 200
    assert c.get(f"/road/memories/{IDOL}/preview/G%230.png").status_code == 200
    # encoded, so the client does not normalise it away (a plain ../ reaches the SPA fallback as /secret.png)
    assert c.get("/road/memories/%2e%2e/secret.png").status_code == 404
    assert c.get("/road/memories/..%2f..%2fsecret.png").status_code == 404
    assert c.get("/road/memories/%2e%2e/secret.png").status_code != 200
    assert c.get(f"/road/memories/{IDOL}.json").status_code == 404


def test_catalogue_sends_customisation_records_as_lines(road):
    p = road / "memories" / f"{IDOL}.json"
    cat = json.loads(p.read_text())
    rec = {"effects": [{"kind": "value", "line": "好印象+4", "to": "好印象+9"}], "source": "read"}
    cat["memories"][0]["cards"] = [{"name": "成長痛", "upgraded": False, "custom": rec}, {"name": "仕切り直し"}]
    p.write_text(json.dumps(cat, ensure_ascii=False))
    c = memweb.catalogue(road, IDOL)["memories"][0]["cards"]
    assert c[0]["custom_effects"] == rec and "好印象+9" in c[0]["custom"]
    assert "custom" not in c[1]
