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
