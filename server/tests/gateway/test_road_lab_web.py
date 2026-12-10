"""Gateway tests for GET /api/road/overview (gk.gateway.roadweb) and GET /api/lab/summary (gk.gateway.labweb)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from gk.exam import master
from gk.gateway import labweb, roadweb


def _write_json(p: Path, data: object) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False))
    return p


@pytest.fixture
def sample_data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    road = data / "road"

    # Scout list + per-idol scout
    _write_json(road / "scout" / "list.json", {
        "read": 1796747800.0,
        "idols": {
            "葛城リーリヤ": {"cleared": 18, "stars": 54, "locked": False},
            "雨夜燕": {"cleared": None, "stars": 0, "locked": True},
        },
    })
    _write_json(road / "scout" / "葛城リーリヤ.json", {
        "idol": "葛城リーリヤ",
        "stage": 19,
        "progress": {"cleared": 18, "stars": 54, "locked": False},
        "setup": {"recommended": "好印象"},
        "reference": {"schedule": "exam_review-0002"},
    })

    # Memories catalogue + memsets cache
    mem_file = _write_json(road / "memories" / "葛城リーリヤ.json", {
        "idol": "葛城リーリヤ",
        "scraped": 1796780000.0,
        "stage": 24,
        "groups": [{"p_idol": "白線", "plan": "好印象"}],
        "memories": [{"key": "白線#0"}, {"key": "白線#1"}, {"key": "白線#2"}],
    })
    os.utime(mem_file, (1796780000, 1796780000))
    _write_json(road / "memsets" / "葛城リーリヤ-24-1796780000.json", {"sets": []})

    # Stage config
    _write_json(road / "stages" / "葛城リーリヤ-24.json", {
        "idol": "葛城リーリヤ",
        "stage": 24,
        "pass_rank": 3,
        "target": 216073,
        "turns": ["vo", "da", "vi"] * 6,
        "mults": {"vo": 10.0, "da": 18.0, "vi": 25.0},
        "reference": {"schedule": "exam_review-0001"},
    })
    # Malformed stage file should be ignored cleanly
    (road / "stages" / "花海咲季-1.json").write_text("{broken json")

    # Deals file with two tries (one matching trace1, one extra try without trace file)
    _write_json(road / "deals" / "葛城リーリヤ-24.json", {
        "idol": "葛城リーリヤ",
        "stage": 24,
        "deals": {
            "set:白線#0 + 白線#1": {
                "memset": "白線#0 + 白線#1",
                "deck": ["c1", "c2", "c3"],
                "order": ["c1", "c2", None],
                "tries": [
                    {"trace": "葛城リーリヤ-24-1796800100.jsonl", "t": 1796800100, "score": 319639, "rank": 1, "result": "合格"},
                    {"trace": "葛城リーリヤ-24-1796800050.jsonl", "t": 1796800050, "score": 147951, "rank": 2, "result": "合格"},
                ],
            }
        },
    })

    # Traces: one passing rank-1 trace on stage 24, one failing trace on stage 25, one OCR-typo idol trace
    traces_dir = road / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    t1 = traces_dir / "葛城リーリヤ-24-1796800100.jsonl"
    t1.write_text("\n".join([
        json.dumps({"turn": 1, "turns_left": 18, "hud": {"score": 0}, "sim_after": {"score": 500}}),
        json.dumps({"turn": 18, "turns_left": 1, "hud": {"score": 299286}, "sim_after": {"score": 299286}}),
        json.dumps({"kind": "final", "result": "合格", "score": 319639, "rank": 1, "rivals": [215979, 127644, 39272], "mirror": 299286}),
    ]) + "\n")
    t2 = traces_dir / "葛城リーリヤ-25-1796800200.jsonl"
    t2.write_text("\n".join([
        json.dumps({"turn": 1, "turns_left": 10, "hud": {"score": 0}, "sim_after": {"score": 100}}),
        json.dumps({"turn": 10, "turns_left": 1, "hud": {"score": 100000}, "sim_after": {"score": 98000}}),
        json.dumps({"kind": "final", "result": "不合格", "score": 105000, "rank": 4, "rivals": [490000, 350000, 210000], "mirror": 98000}),
    ]) + "\n")
    t3 = traces_dir / "永渡香名江-3-1796800300.jsonl"
    t3.write_text("\n".join([
        json.dumps({"turn": 1, "turns_left": 8, "hud": {"score": 5000}, "sim_after": {"score": 5000}}),
        json.dumps({"kind": "final", "result": "合格", "score": 25000, "rank": 2, "rivals": [30000, 20000, 10000], "mirror": 24000}),
    ]) + "\n")

    # Current run marker
    _write_json(road / "current.json", {
        "idol": "葛城リーリヤ",
        "stage": 24,
        "trace": t1.name,
        "t": 1796800100.0,
    })

    # Master road.json (with pin commit + rivals for stage 24 & constants)
    pin = master.pin()
    _write_json(data / "master" / "road.json", {
        "commit": pin["commit"],
        "towers": {"kllj": "葛城リーリヤ", "hkne": "氷渡香名江"},
        "schedules": {
            "exam_review-0001": {"24": []},
            "exam_review-0002": {"24": []},
            "exam_lesson_buff-0001": {},
            "exam_parameter_buff-0001": {},
            "exam_concentration-0001": {},
            "exam_full_power-0001": {},
            "exam_card_play_aggressive-0001": {},
        },
        "rivals": {
            "kllj": {
                "exam_review": {
                    "24": [
                        {"place": 1, "min": 215031, "max": 217031},
                        {"place": 2, "min": 126655, "max": 128655},
                        {"place": 3, "min": 38278, "max": 40278},
                    ],
                },
            },
        },
        "constants": {
            "handLimit": 5,
            "turnStartDistribute": 3,
            "examTurnEndRecoveryStamina": 2,
            "examParameterBuffPermil": 1500,
        },
    })

    return data


def test_road_overview_empty(tmp_path: Path):
    res = roadweb.overview(tmp_path / "road", None)
    assert res["stages"] == 27
    assert res["max_score_stages"] == [24]
    assert len(res["idols"]) == len(roadweb.IDOLS)
    assert res["totals"]["traces"] == 0
    for idol in res["idols"]:
        assert len(idol["stages"]) == 27
        assert idol["stages"][23]["max_score"] is True
        assert idol["stages"][22]["max_score"] is False
        assert idol["stages"][0]["pass_status"] == "unplayed"


def test_road_overview_aggregation(sample_data: Path):
    mroad = master.load_road(sample_data / "master" / "road.json")
    res = roadweb.overview(sample_data / "road", mroad)

    assert res["current"]["idol"] == "葛城リーリヤ"
    assert res["totals"]["traces"] == 3
    assert res["totals"]["deals"] == 1

    kllj = next(x for x in res["idols"] if x["idol"] == "葛城リーリヤ")
    assert kllj["locked"] is False
    assert kllj["scout_cleared"] == 18
    assert kllj["cleared"] == 24
    assert kllj["best_stage"] == 24
    assert kllj["stars"] == 54
    assert kllj["memory_count"] == 3
    assert kllj["ranked_stages"] == [24]
    assert kllj["latest_trace"] == "葛城リーリヤ-25-1796800200.jsonl"

    # Stage 10 cleared from scout list (no trace)
    s10 = kllj["stages"][9]
    assert s10["pass_status"] == "cleared"
    assert s10["cleared"] is True
    assert s10["tries"] == 0

    # Stage 24: rank 1 clear, deduplicated tries (1 trace + 1 extra deal try = 2), master rivals targets
    s24 = kllj["stages"][23]
    assert s24["max_score"] is True
    assert s24["pass_status"] == "rank1"
    assert s24["best_score"] == 319639
    assert s24["best_rank"] == 1
    assert s24["target_rank1"] == 217032
    assert s24["target_rank3"] == 40279
    assert s24["tries"] == 2
    assert s24["has_stage_config"] is True
    assert s24["has_ranking"] is True
    assert s24["turns"] == 18
    assert s24["latest_trace"] == "葛城リーリヤ-24-1796800100.jsonl"
    assert s24["deals"]["count"] == 1
    assert s24["deals"]["tries"] == 2
    assert s24["deals"]["records"][0]["order_known"] == 2
    assert s24["deals"]["records"][0]["deck_size"] == 3

    # Stage 25: attempted and failed, rivals target pulled from trace final mark
    s25 = kllj["stages"][24]
    assert s25["pass_status"] == "fail"
    assert s25["best_score"] == 105000
    assert s25["best_rank"] == 4
    assert s25["target_rank1"] == 490001
    assert s25["target_rank3"] == 210001
    assert s25["tries"] == 1

    # OCR-typo idol (永渡香名江) folded into 氷渡香名江
    hkne = next(x for x in res["idols"] if x["idol"] == "氷渡香名江")
    assert hkne["cleared"] == 3
    assert hkne["stages"][2]["pass_status"] == "pass"
    assert hkne["stages"][2]["best_rank"] == 2
    assert hkne["stages"][2]["best_score"] == 25000

    # Locked idol
    atbm = next(x for x in res["idols"] if x["idol"] == "雨夜燕")
    assert atbm["locked"] is True


def test_lab_summary_structure(sample_data: Path, tmp_path: Path):
    # Custom rule DB with ok, partial, and override entries
    rdir = tmp_path / "rules"
    _write_json(rdir / "cards.json", {
        "カードA": {"status": "ok", "type": "active", "rules": [{"do": "score", "value": 5}], "source_text": ["スコア+5"]},
        "カードB": {"status": "partial", "type": "mental", "plan": "センス", "rarity": "SSR", "rules": [], "source_text": ["未対応テキスト"]},
        "カードC": {"status": "ok", "type": "active", "rules": [{"do": "score", "value": 1}], "source_text": ["スコア+1"]},
    })
    _write_json(rdir / "overrides.json", {
        "_about": "test",
        "カードC": [{"do": "score", "value": 9}],
    })
    _write_json(rdir / "items.json", {
        "アイテムA": {"status": "ok", "rules": [], "source_text": ["好調+1"]},
        "アイテムB": {"status": "partial", "rules": [], "source_text": ["相談選択時"]},
    })

    res = labweb.summary(sample_data, rules_dir=rdir)

    # Master pin & 35 constants
    m = res["master"]
    assert m["loaded"] is True
    assert m["stale"] is None
    assert m["pin"]["commit"] == master.pin()["commit"]
    assert m["counts"]["total"] == 35
    assert m["counts"]["ok"] >= 4
    assert m["counts"]["ok"] + m["counts"]["known"] + m["counts"]["diff"] == 35

    # Rule DB coverage
    cards = res["rules"]["cards"]
    assert cards["total"] == 3
    assert cards["ok"] == 1
    assert cards["partial"] == 1
    assert cards["override"] == 1
    assert cards["overrides"] == ["カードC"]
    assert [p["name"] for p in cards["partials"]] == ["カードB"]

    items = res["rules"]["items"]
    assert items["total"] == 2
    assert items["ok"] == 1
    assert items["partial"] == 1
    assert [p["name"] for p in items["partials"]] == ["アイテムB"]

    # Gbench sets (none cached in sample_data)
    assert res["gbench"]["has_results"] is False
    assert [s["set"] for s in res["gbench"]["sets"]] == ["idolroad", "hif", "nia", "hajime"]
    assert all(s["cached"] is False for s in res["gbench"]["sets"])

    # Traces & lightweight fidelity stats
    tr = res["traces"]
    assert tr["total"] == 3
    assert tr["with_final"] == 3
    assert tr["passed"] == 2
    assert tr["fidelity"]["compared"] == 3
    assert tr["fidelity"]["exact"] == 2  # t1 (299286==299286) and t3 (5000==5000)
    assert tr["fidelity"]["within_5pct"] == 3  # t2 is 2% off
    assert len(tr["recent"]) == 3


def test_starlette_routes(sample_data: Path, monkeypatch):
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    monkeypatch.setattr(gw, "DATA", sample_data)
    monkeypatch.setattr(gw, "ROAD", sample_data / "road")

    client = tc.TestClient(gw.app)

    r_road = client.get("/api/road/overview")
    assert r_road.status_code == 200
    assert r_road.headers.get("cache-control") == "no-cache"
    road_body = r_road.json()
    assert road_body["stages"] == 27
    assert road_body["totals"]["traces"] == 3
    kllj = next(x for x in road_body["idols"] if x["idol"] == "葛城リーリヤ")
    assert kllj["stages"][23]["best_score"] == 319639

    r_lab = client.get("/api/lab/summary")
    assert r_lab.status_code == 200
    assert r_lab.headers.get("cache-control") == "no-cache"
    lab_body = r_lab.json()
    assert lab_body["master"]["counts"]["total"] == 35
    assert lab_body["rules"]["cards"]["total"] > 0
    assert lab_body["traces"]["total"] == 3
    assert len(lab_body["gbench"]["sets"]) == 4


def test_lab_stale_master_and_gbench_results(sample_data: Path, monkeypatch):
    # Mark master road.json with an outdated commit
    p = sample_data / "master" / "road.json"
    rj = json.loads(p.read_text())
    rj["commit"] = "00000000deadbeef"
    p.write_text(json.dumps(rj, ensure_ascii=False))

    # Minimal cached gbench set + results.json (no master/cards.json -> conversion returns "no", figures still compute)
    _write_json(sample_data / "gbench" / "idolroad.json", {
        "set": "idolroad",
        "title": "アイドルへの道",
        "fetched": 1796800000.0,
        "problems": [{"id": "p1", "name": "Test", "meta": {"turns": 10}, "loadout": {"score_bonus_permils": [1000, 1000, 1000]}}],
        "best_known": {"run": "bk1", "episodes": {"p1": {"0": [100000, [1] * 10]}}},
        "hiro": {"run": "h1", "step_seconds": 1.0, "episodes": {"p1": {"0": [60000, [1] * 10]}}},
    })
    _write_json(sample_data / "gbench" / "results.json", {
        "idolroad/p1": {"race": {"budget": 1.0, "scores": {"0": 50000}}},
    })

    monkeypatch.setenv("GK_DATA", str(sample_data))
    res = labweb.summary(sample_data)
    assert res["master"]["stale"] is not None
    assert "00000000" in res["master"]["stale"]
    assert res["gbench"]["has_results"] is True
    ir = next(s for s in res["gbench"]["sets"] if s["set"] == "idolroad")
    assert ir["cached"] is True
    assert ir["problems"] == 1
    assert pytest.approx(ir["hiro"]["ratio"], rel=1e-4) == 0.6
    assert pytest.approx(ir["solvers"]["race"]["ratio"], rel=1e-4) == 0.5
    assert pytest.approx(ir["solvers"]["race"]["hiro_shared"], rel=1e-4) == 0.6
