"""Forecast points are anchored to their own week, with no post-result leakage."""
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from gk.agent import produce, weekly
from gk.config import CONFIG
from gk.gateway import produceweb

IDOL = "葛城リーリヤ【Agitato】"
REPLAY = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/agent/weekly_forecasts.py"))["replay"]


def segment(name="first", **kw):
    return dict(dict(run_id=name, idol=IDOL, plan="センス", scenario="初", difficulty="legend",
                     dry_run=False, started_at=1, updated_at=20, history=[], campaign_origin="first"), **kw)


def event(week=1, kind="class", **kw):
    return dict(dict(week=week, ts=week, stats=dict(vo=300, da=250, vi=100+week),
                     planned_tap={"label": "test"}, screen="week_schedule", recommendation={"kind":kind}), **kw)


def fake_estimate(obs, source):
    value = sum(obs["stats"].values())
    return dict(week=obs["week"], as_of=obs["as_of"], source=source, phase="pre_midterm", model="test",
                n=8, mean=value, p10=value-30, p90=value+30, stats=obs["stats"])


def test_no_battle_points_or_future_results_in_early_estimates():
    first = segment(history=[event(), event(3), event(18, screen="lesson_or_exam"),
                             event(10, screen="exam_ranking")],
                    last_battle_spec=dict(kind="final",week=18),
                    midterm_result=dict(midterm_score=36833,midterm_rank=1))
    second = segment("second", history=[event(10,"outing"),event(12,"lesson")])
    (_, early), (_, later) = list(weekly.reconstruct([first, second]))
    assert [p["week"] for p in early] == [1,3]
    assert all("midterm" not in p for p in early)
    assert [p["week"] for p in later] == [1,3,11,12]
    assert "post_midterm_map" in later[-2]["assumptions"]
    assert later[-1]["midterm"]["midterm_score"] == 36833
    first["midterm_result"]["midterm_score"] = 100000
    assert next(weekly.reconstruct([first]))[1] == early


def test_explicit_final_opening_and_result_are_separate():
    mid = dict(midterm_rank=1, midterm_score=36833)
    obs = weekly.observation(event(17, screen="lesson_or_exam"), segment(), [], midterm=mid,
                             battle={"week":18,"kind":"final"})
    assert obs["week"] == 18 and "final_score" not in obs
    assert weekly.observation(event(18, screen="result"), segment(), [], midterm=mid) is None
    assert weekly.observation(event(18), segment(), [], midterm=mid) is None
    assert weekly.observation(event(17, screen="lesson_or_exam"), segment(), [],
                              battle={"week":18,"kind":"final"}) is None


def test_sidecar_is_a_read_only_overlay_and_live_wins(tmp_path):
    runs = tmp_path/"produce/runs"
    runs.mkdir(parents=True)
    snapshot = segment(history=[event()])
    path = runs/"first.json"
    path.write_text(json.dumps(snapshot))
    original = path.read_bytes()
    rows = REPLAY(tmp_path, "first", persist=True, estimate=fake_estimate)["weekly_forecasts"]
    assert rows[0]["source"] == "replay" and path.read_bytes() == original
    assert produceweb.run_detail(tmp_path, "first")["snapshot"]["weekly_forecasts"] == rows
    live = dict(rows[0], source="live", mean=100)
    weekly.write_saved(tmp_path, snapshot, [live])
    assert REPLAY(tmp_path, "first", persist=True, estimate=fake_estimate)["weekly_forecasts"] == [live]
    assert weekly.read_saved(tmp_path, dict(snapshot, idol="other")) == []
    assert weekly.read_saved(tmp_path, dict(snapshot, campaign_origin="another")) == []
    assert weekly.read_saved(tmp_path, dict(snapshot, dry_run=True)) == []
    assert weekly.read_saved(tmp_path, dict(snapshot, run_id="../first")) == []
    assert path.read_bytes() == original


def test_background_capture_never_taps_or_changes_decision(tmp_path, monkeypatch):
    s = produce.ProduceState("first", idol=IDOL, dry_run=False, history=[event()], campaign_origin="first")
    monkeypatch.setattr(weekly, "estimate", fake_estimate)
    out = []
    async def send(msg):
        out.append(json.loads(msg)["payload"])
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send))

    async def run_loop():
        # Wave 69A: _emit_produce_live must NOT spawn background legend_stats_v1 forecasts.
        await produce._emit_produce_live(run, s, active=True, screen="week_schedule")
        assert getattr(s, "_weekly_task", None) is None
        assert not s.weekly_forecasts
        # Direct legacy weekly.queue still works in isolation for back-compat.
        weekly.queue(run, s, tmp_path, s.history[-1])
        await s._weekly_task
        assert len(s.weekly_forecasts) == 1 and s.weekly_forecasts[0]["source"] == "live"
        previous = s._weekly_task
        weekly.queue(run, s, tmp_path, s.history[-1])
        assert s._weekly_task is previous

    asyncio.run(run_loop())
    assert out[0]["recommendation"] == out[-1]["recommendation"]
    assert out[-1]["weekly_forecasts"] == s.weekly_forecasts
    assert produce.ProduceState.from_dict(s.to_dict()).weekly_forecasts == s.weekly_forecasts
    assert weekly.read_saved(tmp_path, s.to_dict()) == s.weekly_forecasts


def test_real_archive_uses_only_prefixes():
    last = next((CONFIG.data/"produce/runs").glob("20261212-172349-*Agitato*.json"), None)
    if not last:
        pytest.skip("requires linked W1–W17 controls")
    before = hashlib.sha256(last.read_bytes()).hexdigest()
    records = weekly.load_segments(CONFIG.data,last.stem)
    snapshots = list(weekly.reconstruct(records))
    rows = snapshots[-1][1]
    assert [r["week"] for r in rows] == list(range(1,18))
    assert all("midterm" not in r for r in rows[:10])
    assert rows[10]["midterm"] == {"midterm_rank":1, "midterm_score":36833}
    assert rows[-1]["stats"] == {"vo":1488, "da":1390, "vi":1866}
    assert rows[2]["stats"]["vi"] == 325
    assert rows[14]["stats"]["vo"] == 1161
    assert rows[9]["stats"] == {"vo":832,"da":466,"vi":764}
    changed = deepcopy(records)
    changed[-1]["stats"] = {"vo":3000, "da":3000, "vi":3000}
    changed[-1]["final_score"] = 999999
    assert list(weekly.reconstruct(changed))[-1][1] == rows
    assert hashlib.sha256(last.read_bytes()).hexdigest() == before


def test_pinned_reentry_inherits_only_authorized_earlier_points(tmp_path):
    parent = segment()
    before = fake_estimate(event(1, as_of=2), "replay")
    after = fake_estimate(event(3, as_of=100), "replay")
    weekly.write_saved(tmp_path, parent, [before, after])
    child = segment("child", started_at=21, updated_at=22, campaign_sources=["first", "second"],
                    campaign_parent="second")
    assert weekly.read_saved(tmp_path, child) == [before]
    for change in ({"campaign_origin":"wrong"}, {"campaign_parent":"first"}, {"idol":"different"},
                   {"campaign_sources":["../first","second"]}, {"dry_run":True}):
        assert weekly.read_saved(tmp_path, dict(child, **change)) == []
    runs = tmp_path/"produce/runs"
    runs.mkdir(parents=True)
    (runs/"child.json").write_text(json.dumps(child))
    live = produceweb.latest_weekly(tmp_path)
    assert live["run_id"] == "child" and not live["active"] and live["weekly_forecasts"] == [before]
    assert live["planned_tap"] is None and not live["in_battle"]


def test_matched_rust_projection_has_real_statistics():
    from gk.exam import _rust
    if not hasattr(_rust.load(), "produce_weekly_forecast"):
        pytest.skip("rebuild gk-py to exercise Rust forecasts")
    before = weekly.observation(event(),segment(),[])
    early = weekly.estimate(before, "replay")
    assert early["n"] == 1024 and early["p10"] < early["mean"] < early["p90"]
    mid = dict(midterm_rank=1, midterm_score=36833)
    after = weekly.observation(event(18,screen="lesson_or_exam",stats=dict(vo=1488,da=1390,vi=1866)),
                               segment(),[],midterm=mid,battle=dict(kind="final",week=18))
    post = weekly.estimate(after, "live")
    assert post["mean"] > early["mean"] and post["midterm_failures"] == 0
    assert post == weekly.estimate(after, "live")
    changed = dict(after,midterm=dict(midterm_rank=1,midterm_score=74393))
    assert weekly.estimate(changed,"live")["mean"] > post["mean"]


def test_legacy_archive_keeps_gaps_and_excludes_final_result():
    last = next((CONFIG.data/"produce/runs").glob("20261212-092213-*Agitato*.json"), None)
    if not last:
        pytest.skip("requires the five unlinked historical segments")
    legacy = runpy.run_path(str(Path(__file__).resolve().parents[3]/"tools/agent/weekly_forecasts.py"))["legacy_agitato"]
    observed = []
    def capture(obs, source):
        observed.append(obs)
        return fake_estimate(obs,source)
    snapshot = legacy(CONFIG.data, last.stem, estimate=capture)
    assert {w for w in range(1,19)} - {p["week"] for p in observed} == {8,11,14}
    assert observed[0]["stats"] == {"vo":140, "da":186, "vi":323}
    assert all("midterm" not in p for p in observed if p["week"] <= 10)
    assert observed[-1]["stats"] == {"vo":1361, "da":928, "vi":2422}
    assert observed[-1]["midterm"] == {"midterm_rank":1,"midterm_score":74393}
    assert snapshot["final_score"] == 15893 and all("final_score" not in p for p in observed)
    with pytest.raises(ValueError):
        legacy(CONFIG.data, "unrelated", estimate=capture)


def test_deck_context_in_reconstruct_does_not_leak_same_segment_end():
    first = segment(
        history=[event(1), event(3)],
        deck=["アピールの基本", "深呼吸", "存在感+"],
        drinks=["初星ホエイプロテイン"],
    )
    second = segment("second", history=[event(4, "lesson")])
    (_, early), (_, later) = list(weekly.reconstruct([first, second]))
    # Segment-end deck of `first` never leaks into `first`'s own events, only subsequent segments.
    assert all("deck" not in p for p in early)
    assert later[-1]["week"] == 4
    assert later[-1]["deck"] == ["アピールの基本", "深呼吸", "存在感+"]
    assert later[-1]["drinks"] == ["初星ホエイプロテイン"]


def test_deck_calibrated_weekly_forecast_tracks_dec16_and_stays_conservative_on_starters():
    from gk.exam import _rust, produce_master

    backend = _rust.load()
    if not hasattr(backend, "produce_weekly_forecast") or produce_master._rust_master() is None:
        pytest.skip("requires built gk-py extension and Legend master")

    # 1. Backward-compatible stat-only 2-arg call still works with no calibrated_final_k.
    stat_only_obs = {
        "week": 18,
        "as_of": 1.0,
        "source_run": "stat_only",
        "idol": IDOL,
        "stats": {"vo": 874, "da": 2246, "vi": 1841},
        "midterm": {"midterm_score": 97030, "midterm_rank": 1},
        "challenge_items": ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"],
        "challenge_triggers": {"slot1": 5, "school_end": 3, "every3": 5},
        "assumptions": [],
    }
    stat_res = weekly.estimate(stat_only_obs, "live")
    assert stat_res is not None
    assert "deck_calibrated_k" not in stat_res["assumptions"]
    assert "calibrated_final_k" not in stat_res

    # 2. Weak basic starter decks across Sense, Logic, and Anomaly stay conservative (< 15,000).
    for idol, deck in (
        (IDOL, ["アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                "表現の基本", "表現の基本", "深呼吸", "軽い足取り"]),
        ("有村麻央【Feel Jewel Dream】", ["アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                                          "表現の基本", "表現の基本", "可愛い仕草", "イメトレ"]),
        ("有村麻央【Campus mode!!】", ["アピールの基本", "アピールの基本", "ポーズの基本", "ポーズの基本",
                                        "表現の基本", "表現の基本", "カウントダウン", "せーのっ！"]),
    ):
        weak_obs = {
            "week": 18,
            "as_of": 1.0,
            "source_run": "starter",
            "idol": idol,
            "stats": {"vo": 1200, "da": 1200, "vi": 1200},
            "midterm": {"midterm_score": 35000, "midterm_rank": 1},
            "challenge_items": [],
            "assumptions": [],
            "deck": deck,
            "drinks": [],
            "items": [],
        }
        weak_res = weekly.estimate(weak_obs, "live")
        assert weak_res is not None
        assert "deck_calibrated_k" in weak_res["assumptions"]
        assert weak_res["mean"] < 15000.0
        assert weak_res["p10"] <= weak_res["mean"] <= weak_res["p90"]

    # 3. Saved Dec 16 W18 state (actual SS+ 19,305) moves from ~15.6k up into realistic SS+ range.
    r18_path = CONFIG.data / "produce/runs/20261216-180231-初-legend-葛城リーリヤ_Agitato_.json"
    r17_path = CONFIG.data / "produce/runs/20261216-174046-初-legend-葛城リーリヤ_Agitato_.json"
    if not (r18_path.is_file() and r17_path.is_file()):
        pytest.skip("requires saved Dec 16 W18 run archive")
    r18 = json.loads(r18_path.read_text())
    r17 = json.loads(r17_path.read_text())
    dec16_obs = {
        **stat_only_obs,
        "growth_pct": r18["growth_reading"]["growth_pct"],
        "deck": r18["deck"],
        "drinks": r17["drinks"],
        "items": r18["items"],
        "stamina": r17["stamina"],
        "max_stamina": r17["max_stamina"],
        "custom_cards": r18["custom_cards"],
        "custom_card_slots": r18["custom_card_slots"],
        "custom_receipts": r18["custom_receipts"],
    }
    dec16_res = weekly.estimate(dec16_obs, "live")
    assert dec16_res is not None
    assert "deck_calibrated_k" in dec16_res["assumptions"]
    assert "empirical_deal_spread" in dec16_res["assumptions"]
    assert dec16_res["calibrated_final_k"] > 1200.0
    assert dec16_res["mean"] > stat_res["mean"] + 2000.0
    assert 18000.0 <= dec16_res["mean"] <= 20500.0
    assert dec16_res["n"] == 768
    assert "direct_empirical_final" in dec16_res["assumptions"]
    assert dec16_res == weekly.estimate(dec16_obs, "live")


def test_missing_challenge_triggers_preserves_challenge_items_at_w18():
    mid = dict(midterm_rank=1, midterm_score=36833)
    equipped = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    obs = weekly.observation(
        event(18, screen="lesson_or_exam"),
        segment(),
        [],
        midterm=mid,
        equipped=equipped,
        triggers=None,
        battle={"week": 18, "kind": "final"},
    )
    assert obs is not None
    assert obs["challenge_items"] == equipped
    assert "challenge_triggers" not in obs
    assert "missing_challenge_counts" in obs["assumptions"]


def test_deck_context_canonicalizes_drinks_and_threads_extra_draw():
    ctx = weekly._deck_context({
        "deck": ["アピールの基本", "深呼吸"],
        "drinks": ["ルイボスティ一", "初星ホエイプロテイン"],
        "extra_draw": 1,
    })
    assert ctx is not None
    assert ctx["extra_draw"] == 1
    assert "初星ホエイプロテイン" in ctx["drinks"]
    assert len(ctx["drinks"]) == 2


def test_w18_opening_refresh_updates_only_when_verified_opening_differs():
    mid = dict(midterm_rank=1, midterm_score=36833)
    ev = event(18, screen="lesson_or_exam", ts=100.0)
    pre_battle = {"week": 18, "kind": "final", "deck": ["アピールの基本"], "drinks": []}
    first = weekly.observation(ev, segment(), [], midterm=mid, battle=pre_battle)
    assert first is not None
    # Same opening state -> no-op refresh
    same = weekly.observation(ev, segment(), [first], midterm=mid, battle=pre_battle, refresh_opening=True)
    assert same is None
    # Verified opening adds extra_draw + drink -> accepted with strictly newer as_of
    verified = dict(pre_battle, drinks=["初星ホエイプロテイン"], extra_draw=1)
    refreshed = weekly.observation(ev, segment(), [first], midterm=mid, battle=verified, refresh_opening=True)
    assert refreshed is not None
    assert refreshed["extra_draw"] == 1
    assert refreshed["drinks"] == ["初星ホエイプロテイン"]
    assert refreshed["as_of"] > first["as_of"]


def test_reconstruct_rejects_wave15_upward_ocr_spikes_without_latching():
    # Synthetic mirror of Wave 15 Logic W05 vo 110 -> 2751 -> 275 and W17 real SP +672.
    seg = segment(
        history=[
            event(4, "lesson", stats=dict(vo=110, da=192, vi=552)),
            event(5, "allowance", stats=dict(vo=2751, da=259, vi=643)),
            event(5, "confirm_selected", stats=dict(vo=2751, da=259, vi=643)),
            event(6, "class", stats=dict(vo=2751, da=259, vi=683)),
            event(6, "confirm_selected", stats=dict(vo=2751, da=259, vi=683)),
            event(7, "lesson", stats=dict(vo=275, da=259, vi=923)),
            event(8, "consult", stats=dict(vo=343, da=329, vi=1242)),
            # Real large SP lesson (+672 <= 950) commits on 2nd agreeing frame (confirm_selected)
            event(9, "lesson", stats=dict(vo=1015, da=329, vi=1249)),
            event(9, "confirm_selected", stats=dict(vo=1015, da=329, vi=1249)),
        ]
    )
    rows = list(weekly.reconstruct([seg]))[-1][1]
    by_week = {r["week"]: r for r in rows}
    assert by_week[4]["stats"]["vo"] == 110
    assert by_week[5]["stats"]["vo"] == 110 and "filtered_jump_vo" in by_week[5]["assumptions"]
    assert by_week[6]["stats"]["vo"] == 110 and "filtered_jump_vo" in by_week[6]["assumptions"]
    assert by_week[7]["stats"]["vo"] == 275
    assert by_week[8]["stats"]["vo"] == 343
    assert by_week[9]["stats"]["vo"] == 1015
