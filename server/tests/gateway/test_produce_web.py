"""Gateway tests for GET /api/produce/runs and GET /api/produce/runs/{run_id} (gk.gateway.produceweb)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from gk.gateway import produceweb


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _write_jsonl(path: Path, rows: list[object]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def sample_produce_data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    rdir = data / "produce" / "runs"
    rdir.mkdir(parents=True, exist_ok=True)

    # Older completed dry_run
    _write_json(rdir / "20261210-100000-初-legend-花海咲季.json", {
        "run_id": "20261210-100000-初-legend-花海咲季",
        "scenario": "初",
        "difficulty": "legend",
        "idol": "花海咲季",
        "plan": "センス",
        "dry_run": True,
        "status": "dry_run_done",
        "started_at": 1796800000.0,
        "updated_at": 1796800120.0,
        "week": 4,
        "total_weeks": 18,
        "midterm_week": 10,
        "stamina": 28,
        "max_stamina": 40,
        "p_points": 140,
        "stats": {"vo": 420, "da": 380, "vi": 310},
        "deck": ["表情の基本", "リアクションの基本", "国民的アイドル"],
        "items": ["初星ブレス"],
        "drinks": ["初星ブレンド", "プロテイン"],
        "final_rank": None,
        "final_score": None,
        "history": [
            {
                "ts": 1796800010.0,
                "step": 1,
                "screen": "week_schedule",
                "week": 4,
                "stamina": 28,
                "max_stamina": 40,
                "p_points": 140,
                "stats": {"vo": 420, "da": 380, "vi": 310},
                "dry_run": True,
                "recommendation": {"kind": "lesson", "stat": "vo", "score": 92.5, "reason": "SP Vo lesson"},
                "planned_tap": {"label": "SPボーカルレッスン", "point": [0.25, 0.72], "reason": "SP Vo lesson"},
            },
        ],
        "guard_audit": [
            {"ts": 1796800011.0, "decision": "allow", "label": "SPボーカルレッスン", "tap_reason": "SP Vo lesson"},
        ],
        "guard_block": None,
    })
    _write_jsonl(rdir / "20261210-100000-初-legend-花海咲季.jsonl", [
        {
            "ts": 1796800010.0,
            "step": 1,
            "screen": "week_schedule",
            "week": 4,
            "recommendation": {"kind": "lesson", "stat": "vo", "score": 92.5},
            "planned_tap": {"label": "SPボーカルレッスン", "point": [0.25, 0.72]},
        },
        "{malformed json line that should be skipped",
        {
            "ts": 1796800040.0,
            "step": 2,
            "screen": "card_pick",
            "week": 4,
            "recommendation": {"pick": "国民的アイドル", "delta_vs_base": 412.5},
            "planned_tap": {"label": "国民的アイドル", "point": [0.5, 0.55]},
        },
    ])

    # Newer guard_blocked live run
    _write_json(rdir / "20261210-110000-初-legend-葛城リーリヤ.json", {
        "run_id": "20261210-110000-初-legend-葛城リーリヤ",
        "scenario": "初",
        "difficulty": "legend",
        "idol": "葛城リーリヤ",
        "plan": "ロジック",
        "dry_run": False,
        "status": "guard_blocked",
        "started_at": 1796803600.0,
        "updated_at": 1796803700.0,
        "week": 9,
        "total_weeks": 18,
        "midterm_week": 10,
        "stamina": 19,
        "max_stamina": 42,
        "p_points": 210,
        "stats": {"vo": 910, "da": 820, "vi": 760},
        "deck": ["目線の基本", "意識の基本", "アイコンタクトの基本", "世界一可愛い私"],
        "items": [],
        "drinks": ["特製ハブ茶"],
        "final_rank": None,
        "final_score": None,
        "history": [
            {"ts": 1796803610.0, "step": 1, "screen": "consult", "week": 9},
        ],
        "guard_audit": [
            {"ts": 1796803610.0, "decision": "allow", "label": "相談", "tap_reason": "enter consult"},
            {
                "ts": 1796803690.0,
                "decision": "block",
                "category": "jewel_spend",
                "matched_text": "ジュエル消費",
                "reason": "dangerous screen (jewel_spend)",
                "label": "購入する",
            },
        ],
        "guard_block": {
            "category": "jewel_spend",
            "matched_text": "ジュエル消費",
            "reason": "dangerous screen (jewel_spend)",
            "label": "購入する",
            "tap_reason": "buy item",
        },
    })
    _write_jsonl(rdir / "20261210-110000-初-legend-葛城リーリヤ.jsonl", [
        {"ts": 1796803610.0, "step": 1, "screen": "consult", "week": 9},
        {
            "ts": 1796803690.0,
            "event": "guard_blocked",
            "category": "jewel_spend",
            "matched_text": "ジュエル消費",
            "reason": "dangerous screen (jewel_spend)",
            "label": "購入する",
        },
    ])

    # Malformed, non-dict, and hidden files must be ignored gracefully
    (rdir / "broken.json").write_text("{not valid json", encoding="utf-8")
    (rdir / "array.json").write_text("[1, 2, 3]", encoding="utf-8")
    _write_json(rdir / ".hidden-tmp.json", {"run_id": "hidden", "status": "running"})

    # Secret file outside runs_dir to verify path traversal cannot read it
    _write_json(data / "produce" / "secret.json", {"secret": True})

    return data


def test_list_runs_empty_or_missing(tmp_path: Path):
    assert produceweb.list_runs(tmp_path / "nonexistent") == []
    (tmp_path / "empty" / "produce" / "runs").mkdir(parents=True)
    assert produceweb.list_runs(tmp_path / "empty") == []
    assert produceweb.run_detail(tmp_path / "nonexistent", "any-run") is None


def test_list_runs_populated_newest_first(sample_produce_data: Path):
    runs = produceweb.list_runs(sample_produce_data)
    assert len(runs) == 2
    assert runs[0]["run_id"] == "20261210-110000-初-legend-葛城リーリヤ"
    assert runs[1]["run_id"] == "20261210-100000-初-legend-花海咲季"

    r0 = runs[0]
    assert r0["status"] == "guard_blocked"
    assert r0["scenario"] == "初"
    assert r0["difficulty"] == "legend"
    assert r0["idol"] == "葛城リーリヤ"
    assert r0["dry_run"] is False
    assert r0["week"] == 9
    assert r0["max_weeks"] == 18
    assert r0["stats"] == {"vo": 910, "da": 820, "vi": 760}
    assert r0["stamina"] == 19
    assert r0["max_stamina"] == 42
    assert r0["p_points"] == 210
    assert r0["deck_size"] == 4
    assert r0["drinks"] == ["特製ハブ茶"]
    assert r0["guard_blocks"] == 1
    assert r0["steps_count"] == 1
    assert r0["started"] == 1796803600.0
    assert r0["updated"] == 1796803700.0

    r1 = runs[1]
    assert r1["status"] == "dry_run_done"
    assert r1["dry_run"] is True
    assert r1["deck_size"] == 3
    assert r1["drinks"] == ["初星ブレンド", "プロテイン"]
    assert r1["guard_blocks"] == 0


def test_run_detail_and_events(sample_produce_data: Path):
    detail = produceweb.run_detail(sample_produce_data, "20261210-100000-初-legend-花海咲季")
    assert detail is not None
    assert detail["run_id"] == "20261210-100000-初-legend-花海咲季"
    assert detail["snapshot"]["idol"] == "花海咲季"
    assert detail["snapshot"]["deck"] == ["表情の基本", "リアクションの基本", "国民的アイドル"]
    # Malformed line skipped -> 2 valid events parsed
    assert len(detail["events"]) == 2
    assert detail["events"][0]["screen"] == "week_schedule"
    assert detail["events"][1]["recommendation"]["delta_vs_base"] == 412.5
    assert detail["summary"]["steps_count"] == 2

    blocked = produceweb.run_detail(sample_produce_data, "20261210-110000-初-legend-葛城リーリヤ")
    assert blocked is not None
    assert blocked["summary"]["guard_blocks"] == 1
    assert any(ev.get("event") == "guard_blocked" for ev in blocked["events"])


def test_path_traversal_rejected(sample_produce_data: Path):
    for bad in ("../secret", "..", ".hidden-tmp", "a/b", "a\\b", "foo\x00bar", ""):
        assert produceweb.run_detail(sample_produce_data, bad) is None


def test_starlette_produce_routes(sample_produce_data: Path, monkeypatch):
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    monkeypatch.setattr(gw, "DATA", sample_produce_data)
    client = tc.TestClient(gw.app)

    r_list = client.get("/api/produce/runs")
    assert r_list.status_code == 200
    assert r_list.headers.get("cache-control") == "no-cache"
    items = r_list.json()
    assert len(items) == 2
    assert items[0]["run_id"] == "20261210-110000-初-legend-葛城リーリヤ"

    r_detail = client.get("/api/produce/runs/20261210-100000-初-legend-花海咲季")
    assert r_detail.status_code == 200
    assert r_detail.headers.get("cache-control") == "no-cache"
    body = r_detail.json()
    assert body["run_id"] == "20261210-100000-初-legend-花海咲季"
    assert body["snapshot"]["plan"] == "センス"
    assert len(body["events"]) == 2

    r_missing = client.get("/api/produce/runs/does-not-exist")
    assert r_missing.status_code == 404

    r_dot = client.get("/api/produce/runs/.hidden-tmp")
    assert r_dot.status_code == 400

    r_dotdot = client.get("/api/produce/runs/foo..bar")
    assert r_dotdot.status_code == 400

    r_bslash = client.get("/api/produce/runs/..%5Csecret")
    assert r_bslash.status_code == 400

    r_trav = client.get("/api/produce/runs/..%2Fsecret")
    assert "application/json" not in r_trav.headers.get("content-type", "")
    assert "secret" not in r_trav.text


def test_produce_live_idle_bus_cache_and_rpc_replay(monkeypatch, tmp_path):
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw
    from gk.proto import envelope

    monkeypatch.setattr(gw.hub, "last_produce", None)
    monkeypatch.setattr(gw, "DATA", tmp_path)
    monkeypatch.setattr(gw, "is_local", lambda _conn: True)
    client = tc.TestClient(gw.app)

    # Before any broadcast, GET /api/produce/live returns the idle shape.
    r_idle = client.get("/api/produce/live")
    assert r_idle.status_code == 200
    assert r_idle.headers.get("cache-control") == "no-cache"
    idle_body = r_idle.json()
    assert idle_body["active"] is False
    assert idle_body["status"] == "idle"
    assert idle_body["run_id"] is None
    assert idle_body["stats"] == {"vo": 0, "da": 0, "vi": 0}

    # Publish a live `produce` message from the `actions` bus layer.
    live_payload = {
        "active": True,
        "updated": 1796805000.0,
        "run_id": "20261211-120000-初-legend-花海咲季",
        "status": "running",
        "dry_run": False,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "花海咲季",
        "plan": "センス",
        "specialty": "vo",
        "week": 4,
        "total_weeks": 18,
        "midterm_week": 10,
        "weeks_remaining": 14,
        "weeks_to_exam": 6,
        "stats": {"vo": 420, "da": 380, "vi": 310},
        "stat_weights": {"vo": 1.2, "da": 1.0, "vi": 0.8},
        "stamina": 28,
        "max_stamina": 40,
        "p_points": 140,
        "deck": ["表情の基本", "国民的アイドル"],
        "items": ["初星ブレス"],
        "drinks": ["初星ブレンド"],
        "guard_blocks": 0,
        "guard_block": None,
        "in_battle": False,
        "screen": "card_pick",
        "step": 7,
        "recommendation": {
            "pick": "国民的アイドル",
            "delta_vs_base": 412.5,
            "ranked": [{"candidate": "国民的アイドル", "delta_vs_base": 412.5, "mean_score": 12450.0}],
        },
        "planned_tap": {"label": "国民的アイドル", "point": [0.5, 0.55], "reason": "best card"},
        "recent_steps": [{"ts": 1796804995.0, "step": 7, "screen": "card_pick", "week": 4}],
        "final_rank": None,
        "final_score": None,
    }
    with client.websocket_connect("/ws/bus?role=actions") as bus_ws:
        bus_ws.send_text(envelope("produce", live_payload))
        # Read back from GET /api/produce/live
        r_live = client.get("/api/produce/live")
        assert r_live.status_code == 200
        assert r_live.headers.get("cache-control") == "no-cache"
        got = r_live.json()
        assert got["active"] is True
        assert got["run_id"] == live_payload["run_id"]
        assert got["week"] == 4
        assert got["recommendation"]["delta_vs_base"] == 412.5

        # A newly connected browser on /ws/rpc receives the cached `produce` envelope.
        with client.websocket_connect("/ws/rpc") as rpc_ws:
            seen_produce = None
            for _ in range(8):
                msg = json.loads(rpc_ws.receive_text())
                if msg.get("topic") == "produce":
                    seen_produce = msg
                    break
            assert seen_produce is not None
            assert seen_produce["payload"]["run_id"] == live_payload["run_id"]
            assert seen_produce["payload"]["idol"] == "花海咲季"
            assert seen_produce["payload"]["screen"] == "card_pick"


def test_run_detail_enriches_terminal_choices_from_evidence_and_inline(tmp_path: Path):
    data = tmp_path / "data"
    run_id = "20261222-070000-初-legend-花海咲季"
    rdir = data / "produce" / "runs"
    edir = data / "produce" / "evidence" / run_id

    _write_json(rdir / f"{run_id}.json", {
        "run_id": run_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "花海咲季",
        "plan": "センス",
        "dry_run": False,
        "status": "done",
        "week": 8,
        "deck": ["表情の基本", "国民的アイドル"],
        "drinks": ["初星ブレンド", "プロテイン"],
        "history": [
            {"ts": 1.0, "step": 1, "screen": "card_pick", "week": 4, "recommendation": {"action": "reroll_offer", "pick": None, "ranked": []}},
        ],
    })
    _write_jsonl(rdir / f"{run_id}.jsonl", [
        {
            "ts": 1.0,
            "step": 1,
            "screen": "card_pick",
            "week": 4,
            "recommendation": {"action": "reroll_offer", "pick": None, "ranked": [{"candidate": "天真爛漫", "delta_vs_base": 100.0}]},
        },
        {
            "ts": 2.0,
            "step": 2,
            "screen": "drink_pick",
            "week": 5,
            "recommendation": {"pick": "初星水", "replace_slot": 1, "ranked": []},
        },
        {
            "ts": 3.0,
            "step": 3,
            "screen": "upgrade_pick",
            "week": 6,
            "recommendation": {"upgrade": "表情の基本", "ranked": []},
        },
        {
            "ts": 4.0,
            "step": 4,
            "screen": "consult",
            "week": 7,
            "recommendation": {
                "best": {"kind": "exit"},
                "options": [],
                "shop_forecast": {
                    "best_index": 0,
                    "choices": [{"kind": "save"}, {"kind": "upgrade", "index": 0, "price": 100}],
                    "ranked": [
                        {"index": 0, "mean_grade": 18200.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "grades": [18200] * 16},
                        {"index": 1, "mean_grade": 18150.0, "delta_vs_base": -50.0, "paired_se_vs_base": 12.5, "grades": [18150] * 16},
                    ],
                },
            },
        },
        {
            "ts": 5.0,
            "step": 5,
            "screen": "consult",
            "week": 8,
            "recommendation": {"best": {"kind": "customize", "target": "国民的アイドル", "step_label": "好調+2"}},
            "training": {
                "ranked": [
                    {"target": "国民的アイドル", "candidate": "好調+2", "cost": 100, "mean_score": 18500.0, "delta_vs_base": 120.0},
                ],
                "terminal": {
                    "best_index": 1,
                    "choices": [{"kind": "save"}, {"kind": "training", "index": 1, "picks": [1], "price": 100}],
                    "ranked": [
                        {"index": 1, "mean_grade": 18500.0, "delta_vs_base": 120.0, "paired_se_vs_base": 24.0, "grades": [18500] * 16},
                        {"index": 0, "mean_grade": 18380.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "grades": [18380] * 16},
                    ],
                },
            },
        },
    ])
    _write_jsonl(edir / "events.jsonl", [
        "{bad json line",
        {
            "event": "decision",
            "step": 1,
            "screen": "card_pick",
            "before_dispatch": {"deck": ["表情の基本"], "drinks": ["初星ブレンド"]},
            "parsed": {
                "terminal": {
                    "best_index": 2,
                    "choices": [{"kind": "save"}, {"kind": "card", "name": "天真爛漫"}, {"kind": "reroll", "allow_skip": True}],
                    "ranked": [
                        {"index": 2, "mean_grade": 18400.123, "delta_vs_base": 200.123, "paired_se_vs_base": 33.456, "win_rate_vs_base": 0.75, "grades": [18400] * 32},
                        {"index": 1, "mean_grade": 18300.0, "delta_vs_base": 100.0, "paired_se_vs_base": 25.0, "win_rate_vs_base": 0.625, "grades": [18300] * 32},
                        {"index": 0, "mean_grade": 18200.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "win_rate_vs_base": 0.5, "grades": [18200] * 32},
                    ],
                },
            },
        },
        {
            "event": "decision",
            "step": 2,
            "screen": "drink_pick",
            "before_dispatch": {"deck": ["表情の基本"], "drinks": ["初星ブレンド", "プロテイン"]},
            "parsed": {
                "terminal": {
                    "best_index": 1,
                    "choices": [{"kind": "save"}, {"kind": "drink", "name": "初星水", "index": 1}],
                    "ranked": [
                        {"index": 1, "mean_grade": 18350.0, "delta_vs_base": 90.0, "paired_se_vs_base": 18.0, "grades": [18350] * 16},
                        {"index": 0, "mean_grade": 18260.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "grades": [18260] * 16},
                    ],
                },
            },
        },
        {
            "event": "decision",
            "step": 3,
            "screen": "upgrade_pick",
            "before_dispatch": {"deck": ["表情の基本", "国民的アイドル"], "drinks": []},
            "parsed": {
                "terminal": {
                    "best_index": 1,
                    "choices": [{"kind": "save"}, {"kind": "upgrade", "index": 0}],
                    "ranked": [
                        {"index": 1, "mean_grade": 18420.0, "delta_vs_base": 70.0, "paired_se_vs_base": 15.0, "grades": [18420] * 16},
                        {"index": 0, "mean_grade": 18350.0, "delta_vs_base": 0.0, "paired_se_vs_base": 0.0, "grades": [18350] * 16},
                    ],
                },
            },
        },
    ])

    detail = produceweb.run_detail(data, run_id)
    assert detail is not None
    evs = {e["step"]: e for e in detail["events"]}

    # Step 1: card_pick enriched from evidence with reroll preserved and bulky grades stripped
    t1 = evs[1]["terminal"]
    assert t1["best_index"] == 2
    assert [c["kind"] for c in t1["choices"]] == ["save", "card", "reroll"]
    assert "grades" not in t1["ranked"][0]
    assert t1["ranked"][0]["paired_se_vs_base"] == 33.46
    # Snapshot history also enriched
    assert detail["snapshot"]["history"][0]["terminal"]["best_index"] == 2

    # Step 2: drink_pick slot index resolved to replaced drink name
    t2 = evs[2]["terminal"]
    assert t2["choices"][1]["replaced"] == "プロテイン"

    # Step 3: upgrade_pick deck index resolved to card_name
    t3 = evs[3]["terminal"]
    assert t3["choices"][1]["card_name"] == "表情の基本"

    # Step 4: consult shop_forecast enriched inline without needing evidence
    t4 = evs[4]["terminal"]
    assert t4["choices"][1]["card_name"] == "表情の基本"
    assert "grades" not in t4["ranked"][0]

    # Step 5: training terminal enriched inline with card_name + step_label
    t5 = evs[5]["terminal"]
    assert t5["choices"][1]["card_name"] == "国民的アイドル"
    assert t5["choices"][1]["step_label"] == "好調+2"


def test_compact_terminal_report_computes_p10_p90_from_grades():
    grades = [14000, 15000, 16000, 17000, 18000, 19000, 20000, 21000, 22000, 23000]
    compact = produceweb.compact_terminal_report(
        {
            "best_index": 1,
            "effort": "semifast",
            "choices": [{"kind": "save"}, {"kind": "card", "name": "国民的アイドル"}],
            "ranked": [
                {
                    "index": 1,
                    "mean_grade": 18500.0,
                    "delta_vs_base": 500.0,
                    "paired_se_vs_base": 80.0,
                    "seeds_evaluated": 10,
                    "grades": grades,
                },
                {
                    "index": 0,
                    "mean_grade": 18000.0,
                    "delta_vs_base": 0.0,
                    "paired_se_vs_base": 0.0,
                    "seeds_evaluated": 10,
                    "grades": [g - 500 for g in grades],
                },
            ],
        }
    )
    assert compact is not None
    top = compact["ranked"][0]
    assert "grades" not in top
    assert top["p10"] == 14900.0
    assert top["p90"] == 22100.0
    assert compact["effort"] == "semifast"


def test_derive_live_ops_weekly_multi_segment_and_final_retry(tmp_path: Path):
    runs = tmp_path / "produce" / "runs"
    runs.mkdir(parents=True)
    seg1 = "20261229-100000-seg1"
    seg2 = "20261229-110000-seg2"
    base_meta = {
        "idol": "氷渡香名江【メタモルフォーゼ】",
        "plan": "センス",
        "scenario": "初",
        "difficulty": "legend",
        "dry_run": False,
        "campaign_origin": seg1,
        "midterm_week": 10,
        "total_weeks": 18,
    }
    # Segment 1 has W1 terminal (with inline p10/p90) and W2 (two decisions -> latest wins).
    (runs / f"{seg1}.json").write_text(json.dumps({**base_meta, "run_id": seg1, "started_at": 100.0, "updated_at": 200.0}), encoding="utf-8")
    _write_jsonl(runs / f"{seg1}.jsonl", [
        {
            "ts": 110.0, "step": 1, "week": 1, "screen": "week_schedule",
            "terminal": {
                "best_index": 0, "effort": "fast",
                "choices": [{"kind": "lesson", "stat": "vo", "sp": True}],
                "ranked": [{"index": 0, "mean_grade": 15200.5, "p10": 13100.0, "p90": 17400.0, "delta_vs_base": 0.0, "seeds_evaluated": 16}],
            },
        },
        {
            "ts": 120.0, "step": 2, "week": 2, "screen": "week_schedule",
            "terminal": {
                "best_index": 0, "effort": "fast",
                "choices": [{"kind": "activity", "name": "outing"}],
                "ranked": [{"index": 0, "mean_grade": 15400.0, "p10": 13200.0, "p90": 17500.0, "delta_vs_base": 0.0, "seeds_evaluated": 16}],
            },
        },
        {
            "ts": 130.0, "step": 3, "week": 2, "screen": "card_pick",
            "terminal": {
                "best_index": 1, "effort": "fast",
                "choices": [{"kind": "save"}, {"kind": "card", "name": "深呼吸"}],
                "ranked": [{"index": 1, "mean_grade": 15800.25, "p10": 13600.0, "p90": 18100.0, "delta_vs_base": 400.0, "seeds_evaluated": 16}],
            },
        },
    ])

    # Segment 2 resumes from seg1, has stale legacy weekly_forecasts on snapshot (must be ignored!),
    # plus W17 terminal (missing inline p10/p90 -> recovered from evidence grades) and W18 final_retry.
    (runs / f"{seg2}.json").write_text(json.dumps({
        **base_meta,
        "run_id": seg2,
        "campaign_parent": seg1,
        "campaign_sources": [seg1],
        "started_at": 210.0,
        "updated_at": 300.0,
        "weekly_forecasts": [
            {"week": 1, "mean": 13800.0, "p10": 12000.0, "p90": 15500.0, "n": 1024, "source": "live", "as_of": 999.0, "phase": "pre_midterm", "model": "legend_stats_v1"},
        ],
    }), encoding="utf-8")
    _write_jsonl(runs / f"{seg2}.jsonl", [
        {
            "ts": 250.0, "step": 4, "week": 17, "screen": "consult",
            "terminal": {
                "best_index": 1, "effort": "balanced",
                "choices": [{"kind": "save"}, {"kind": "training", "card_name": "意地+"}],
                "ranked": [{"index": 1, "mean_grade": 18376.25, "delta_vs_base": 120.0, "seeds_evaluated": 16}],
            },
        },
        {
            "ts": 290.0, "step": 5, "week": 18, "screen": "exam_ranking",
            "final_retry": {
                "forecast": {
                    "retry": False,
                    "deals": 24,
                    "expected_evaluation": 17549.54,
                    "se": 264.54,
                    "scenarios": [],
                },
            },
        },
    ])
    ev_dir = tmp_path / "produce" / "evidence" / seg2
    ev_dir.mkdir(parents=True)
    _write_jsonl(ev_dir / "events.jsonl", [
        {
            "event": "decision", "step": 4, "screen": "consult",
            "parsed": {
                "terminal": {
                    "best_index": 1, "effort": "balanced",
                    "choices": [{"kind": "save"}, {"kind": "training", "card_name": "意地+"}],
                    "ranked": [{"index": 1, "mean_grade": 18376.25, "delta_vs_base": 120.0, "seeds_evaluated": 16, "grades": [16000 + i * 300 for i in range(16)]}],
                },
            },
        },
    ])

    detail = produceweb.run_detail(tmp_path, seg2)
    assert detail is not None
    wf = detail["weekly_forecasts"]
    assert [r["week"] for r in wf] == [1, 2, 17, 18]
    # W1 uses real live-ops terminal, NOT stale legacy 13800
    assert wf[0]["source"] == "terminal"
    assert wf[0]["mean"] == 15200.5
    assert wf[0]["decision"] == "SP lesson VO"
    assert wf[0]["phase"] == "pre_midterm"
    # W2 takes the latest step (card_pick 深呼吸)
    assert wf[1]["mean"] == 15800.25
    assert wf[1]["decision"] == "深呼吸"
    # W17 recovered p10/p90 from evidence grades
    assert wf[2]["source"] == "terminal"
    assert wf[2]["p10"] < wf[2]["mean"] < wf[2]["p90"]
    assert wf[2]["phase"] == "post_midterm"
    assert wf[2]["decision"] == "training 意地+"
    # W18 derived from final_retry
    assert wf[3]["source"] == "final_retry"
    assert wf[3]["mean"] == 17549.54
    assert wf[3]["n"] == 24
    assert wf[3]["p10"] < wf[3]["mean"] < wf[3]["p90"]
    assert wf[3]["decision"] == "keep"


def test_derive_live_ops_weekly_empty_dry_run_and_legacy_fallback(tmp_path: Path):
    runs = tmp_path / "produce" / "runs"
    runs.mkdir(parents=True)
    # Dry run always returns empty
    assert produceweb.derive_live_ops_weekly(tmp_path, {"run_id": "dry", "dry_run": True}) == []
    # Empty/missing run returns empty gracefully
    assert produceweb.derive_live_ops_weekly(tmp_path, {"run_id": "missing", "dry_run": False}) == []
    # Pre-Wave-69A legacy run with no terminal/final_retry falls back to saved legacy weekly_forecasts
    legacy_row = {
        "week": 5, "mean": 14100.0, "p10": 12500.0, "p90": 15800.0,
        "n": 1024, "source": "live", "as_of": 100.0, "phase": "pre_midterm", "model": "legend_stats_v1",
    }
    snap = {"run_id": "old-run", "idol": "花海咲季", "dry_run": False, "weekly_forecasts": [legacy_row]}
    assert produceweb.derive_live_ops_weekly(tmp_path, snap) == [legacy_row]


def test_list_runs_cache_hit_invalidation_and_deletion(tmp_path: Path, monkeypatch):
    rdir = tmp_path / "produce" / "runs"
    p1 = _write_json(rdir / "run-a.json", {
        "run_id": "run-a", "idol": "花海咲季", "status": "running",
        "started_at": 100.0, "updated_at": 110.0, "week": 3,
    })
    p2 = _write_json(rdir / "run-b.json", {
        "run_id": "run-b", "idol": "葛城リーリヤ", "status": "done",
        "started_at": 200.0, "updated_at": 250.0, "week": 18, "final_score": 18500, "final_rank": "SS+",
    })

    reads = 0
    orig_read_text = Path.read_text

    def counted_read_text(self: Path, *args, **kwargs):
        nonlocal reads
        if self.parent == rdir.resolve() and self.suffix == ".json":
            reads += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read_text)

    first = produceweb.list_runs(tmp_path)
    assert len(first) == 2
    assert reads == 2

    # Warm call with unchanged (mtime_ns, size) must not re-read JSON from disk
    second = produceweb.list_runs(tmp_path)
    assert len(second) == 2
    assert reads == 2
    # Mutating a returned dict must not corrupt the cache
    second[0]["status"] = "mutated"
    assert produceweb.list_runs(tmp_path)[0]["status"] == "done"
    assert reads == 2

    # Updating one file invalidates only that file
    _write_json(p1, {
        "run_id": "run-a", "idol": "花海咲季", "status": "done",
        "started_at": 100.0, "updated_at": 300.0, "week": 18, "final_score": 19100, "final_rank": "SS+",
    })
    third = produceweb.list_runs(tmp_path)
    assert reads == 3
    assert third[0]["run_id"] == "run-a"
    assert third[0]["final_score"] == 19100

    # Deleting a file prunes it from both the result and the cache
    p2.unlink()
    fourth = produceweb.list_runs(tmp_path)
    assert [r["run_id"] for r in fourth] == ["run-a"]
    assert p2.resolve() not in produceweb._summary_cache


def test_account_guard_summary_and_campaign_aggregate(tmp_path: Path):
    rdir = tmp_path / "produce" / "runs"
    seg1 = "20270101-010000-seg1"
    seg2 = "20270101-020000-seg2"
    _write_json(rdir / f"{seg1}.json", {
        "run_id": seg1, "idol": "花海咲季", "status": "stopped", "dry_run": False,
        "campaign_origin": seg1, "started_at": 100.0, "updated_at": 200.0,
        "guard_audit": [
            {"ts": 110.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": True}},
            {"ts": 120.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": False, "deny": "capability"}},
            {"ts": 130.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": False, "deny": "capability"}},
        ],
    })
    _write_json(rdir / f"{seg2}.json", {
        "run_id": seg2, "idol": "花海咲季", "status": "done", "dry_run": False,
        "campaign_origin": seg1, "campaign_parent": seg1, "campaign_sources": [seg1],
        "started_at": 300.0, "updated_at": 400.0, "final_score": 19000, "final_rank": "SS+",
        "guard_audit": [
            {"ts": 310.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": True}},
            {"ts": 320.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": False, "deny": "target"}},
            {"ts": 330.0, "decision": "allow", "account_guard": {"mode": "shadow", "allowed": False, "deny": ""}},
        ],
    })

    runs = {r["run_id"]: r for r in produceweb.list_runs(tmp_path)}
    assert runs[seg2]["segments"] == 2
    assert runs[seg2]["campaign_origin"] == seg1
    assert runs[seg2]["ag_mode"] == "shadow"
    assert runs[seg2]["ag_checks"] == 3
    assert runs[seg2]["ag_denies"] == 2
    assert runs[seg2]["ag_deny_counts"] == {"target": 1, "unknown": 1}

    detail = produceweb.run_detail(tmp_path, seg2)
    assert detail is not None
    ag_sum = detail["account_guard_summary"]
    assert ag_sum["mode"] == "shadow"
    assert ag_sum["checks"] == 6
    assert ag_sum["denies"] == 4
    assert ag_sum["deny_counts"] == {"capability": 2, "target": 1, "unknown": 1}
    assert ag_sum["segment_checks"] == 3
    assert ag_sum["segment_denies"] == 2
    assert ag_sum["segments"] == 2


def test_compute_run_timing_six_buckets_chained_and_empty(tmp_path: Path):
    rdir = tmp_path / "produce" / "runs"
    seg1 = "20270101-030000-seg1"
    seg2 = "20270101-040000-seg2"
    # Seg 1: 1000 -> 1120 (120s active): setup 30s, think 20s, battle 40s, wait 10s, scene tail 20s
    _write_json(rdir / f"{seg1}.json", {
        "run_id": seg1, "idol": "葛城リーリヤ", "status": "stopped", "dry_run": False,
        "campaign_origin": seg1, "started_at": 1000.0, "updated_at": 1120.0,
        "history": [
            {"ts": 1030.0, "screen": "setup_wizard"},                                     # +30 setup
            {"ts": 1050.0, "screen": "week_schedule", "terminal": {"best_index": 0}},     # +20 think
            {"ts": 1050.0, "screen": "lesson_or_exam"},                                   # +0 scene
            {"ts": 1090.0, "screen": "card_pick"},                                        # +40 battle (prev lesson_or_exam)
            {"ts": 1100.0, "screen": "unknown", "wait_kind": "loading/transition"},       # +10 wait
        ],
    })
    # Offline gap of 880s (1120 -> 2000), then Seg 2: 2000 -> 2080 (80s active):
    # think (final_retry) 25s, scene 15s, mem tail 40s (result + final_score)
    _write_json(rdir / f"{seg2}.json", {
        "run_id": seg2, "idol": "葛城リーリヤ", "status": "done", "dry_run": False,
        "campaign_origin": seg1, "campaign_parent": seg1, "campaign_sources": [seg1],
        "started_at": 2000.0, "updated_at": 2080.0, "final_score": 18819, "final_rank": "SS+",
        "history": [
            {"ts": 2025.0, "screen": "exam_ranking", "final_retry": {"forecast": {}}},    # +25 think
            {"ts": 2040.0, "screen": "result"},                                           # +15 scene, then +40 mem tail
        ],
    })

    detail = produceweb.run_detail(tmp_path, seg2)
    assert detail is not None
    t = detail["timing"]
    assert t is not None
    assert t["segments"] == 2
    assert t["campaign_origin"] == seg1
    assert t["active_s"] == 200.0
    assert t["irl_s"] == 1080.0
    assert t["active_pct"] == round(100.0 * 200.0 / 1080.0, 1)
    assert t["setup_s"] == 30.0
    assert t["think_s"] == 45.0
    assert t["battle_s"] == 40.0
    assert t["wait_s"] == 10.0
    assert t["scene_s"] == 35.0
    assert t["mem_s"] == 40.0

    # Zero-span / missing timestamps return None
    assert produceweb.compute_run_timing(tmp_path, {"run_id": "empty"}) is None
    assert produceweb.compute_run_timing(
        tmp_path, {"run_id": "zero", "started_at": 500.0, "updated_at": 500.0}
    ) is None


def test_per_idol_pb_ignores_dry_run_and_computes_delta(tmp_path: Path):
    rdir = tmp_path / "produce" / "runs"
    _write_json(rdir / "run-pb.json", {
        "run_id": "run-pb", "idol": "花海咲季", "status": "done", "dry_run": False,
        "started_at": 100.0, "updated_at": 150.0, "final_score": 20000, "final_rank": "SSS",
    })
    _write_json(rdir / "run-lower.json", {
        "run_id": "run-lower", "idol": "花海咲季", "status": "done", "dry_run": False,
        "started_at": 200.0, "updated_at": 250.0, "final_score": 19500, "final_rank": "SS+",
    })
    # Higher score dry_run must NOT become PB
    _write_json(rdir / "run-dry.json", {
        "run_id": "run-dry", "idol": "花海咲季", "status": "dry_run_done", "dry_run": True,
        "started_at": 300.0, "updated_at": 350.0, "final_score": 25000, "final_rank": "SSS",
    })
    # In-progress run has idol PB metadata but null delta / is_pb=False
    _write_json(rdir / "run-live.json", {
        "run_id": "run-live", "idol": "花海咲季", "status": "running", "dry_run": False,
        "started_at": 400.0, "updated_at": 450.0, "final_score": None,
    })

    runs = {r["run_id"]: r for r in produceweb.list_runs(tmp_path)}
    assert runs["run-pb"]["is_pb"] is True
    assert runs["run-pb"]["pb_delta"] == 0
    assert runs["run-pb"]["idol_pb_score"] == 20000
    assert runs["run-pb"]["idol_pb_run_id"] == "run-pb"

    assert runs["run-lower"]["is_pb"] is False
    assert runs["run-lower"]["pb_delta"] == -500
    assert runs["run-lower"]["idol_pb_score"] == 20000
    assert runs["run-lower"]["idol_pb_rank"] == "SSS"
    assert runs["run-lower"]["idol_pb_run_id"] == "run-pb"

    assert runs["run-dry"]["is_pb"] is False
    assert runs["run-dry"]["pb_delta"] is None
    assert runs["run-dry"]["idol_pb_score"] == 20000

    assert runs["run-live"]["is_pb"] is False
    assert runs["run-live"]["pb_delta"] is None
    assert runs["run-live"]["idol_pb_score"] == 20000

    # run_detail summary includes the same PB fields
    detail = produceweb.run_detail(tmp_path, "run-lower")
    assert detail is not None
    assert detail["summary"]["pb_delta"] == -500
    assert detail["summary"]["idol_pb_run_id"] == "run-pb"
    assert detail["summary"]["is_pb"] is False
