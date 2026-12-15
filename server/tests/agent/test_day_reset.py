"""Offline checks. No service, game driver or campaign edits."""
import json
from pathlib import Path

import cv2
import pytest

from gk.agent import day_reset as reset, produce

ROOT=Path(__file__).resolve().parents[3]/"data"


def saved(key):
    path=ROOT/"produce"/"reviews"/("20261212-"+key+".json")
    if not path.is_file():
        pytest.skip("requires local Agitato ending captures")
    return produce._as_view(json.loads(path.read_text())["payload"])


@pytest.mark.parametrize("key,kind", [
    ("r2date","reset"),("retrytail-11458-1797105777","title"),("w18titleafter","login")])
def test_exact_controls(key,kind):
    scene=saved(key)
    event,button=reset.step(scene)
    assert event==kind and button in scene.elements
    assert produce.ProduceGuard().check_tap(scene,button.text,"verified interrupted final")["decision"]=="allow"
    scene.elements.remove(button)
    assert reset.step(scene) is None


def test_clipped_completion_needs_both_color_and_receipt():
    scene=saved("w18complete")
    frame=cv2.imread(str(ROOT/"produce/reviews/20261212-w18complete.jpg"))
    checked=reset.completion_next(scene,frame)
    assert checked and checked.text=="次"
    assert not reset.completion_next(scene,frame*0)
    scene.elements=[e for e in scene.elements if "履歴" not in e.text]
    assert not reset.completion_next(scene,frame)


def test_ignore_only_proven_completed_trace(tmp_path):
    root=tmp_path/"produce"
    (root/"reviews").mkdir(parents=True)
    (root/"runs").mkdir()
    marker={"origin":"start","source":"last","trace":"end.jsonl"}
    (root/"reviews/last.rollover.json").write_text(json.dumps(marker))
    assert not reset.completed_trace(tmp_path,"end.jsonl")
    row={"campaign_origin":"start","campaign_sources":["last"],"memory_generated":True,
         "final_score":13607,"status":"done","dry_run":False}
    (root/"runs/end.json").write_text(json.dumps(row))
    assert reset.completed_trace(tmp_path,"end.jsonl")
    assert not reset.completed_trace(tmp_path,"other.jsonl")


def test_midrun_day_reset_katakana_title_he_and_recovery(tmp_path, monkeypatch):
    import asyncio
    from gk.config import CONFIG
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    monkeypatch.setenv("GK_DATA", str(CONFIG.data))

    def make_reset_view(ts):
        return View(
            [
                El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
                El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
                El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
                El("button", (0.3241, 0.876, 0.3537, 0.0625), "タイトルヘ", "secondary"),
            ],
            ts=ts,
        )

    archived_ev = CONFIG.data / "produce/evidence/20261214-200157-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if archived_ev.is_file():
        seq47 = next(
            json.loads(line)
            for line in archived_ev.read_text().splitlines()
            if json.loads(line).get("seq") == 47
        )
        archived_view = produce._as_view(seq47["scene"])
        ctrl = reset.interruption(archived_view)
        assert ctrl is not None and ctrl.text == "タイトルヘ"

    first = make_reset_view(1.0)
    ctrl = reset.interruption(first)
    assert ctrl is not None and ctrl.text == "タイトルヘ"

    def make_title_view(ts):
        return View(
            [
                El("text", (0.1, 0.9, 0.3, 0.03), "VER.1.0.0"),
                El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
                El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
            ],
            ts=ts,
        )

    def make_login_view(ts):
        return View(
            [
                El("text", (0.2, 0.12, 0.6, 0.05), "LOGIN BONUS"),
                El("text", (0.2, 0.18, 0.6, 0.05), "ログインボーナス"),
            ],
            ts=ts,
        )

    reopen_view = View(
        [El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース再開", "primary")],
        ts=7.0,
    )

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    source = "20261214-200157-初-legend-葛城リーリヤ_Agitato_"
    (runs_dir / f"{source}.json").write_text(
        json.dumps(
            {
                "run_id": source,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 3,
                "total_weeks": 18,
                "stamina": 35,
                "max_stamina": 45,
                "p_points": 110,
                "stats": {"vo": 230, "da": 305, "vi": 407},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "campaign_origin": "origin-1",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "event_choice"}],
            },
            ensure_ascii=False,
        )
    )

    class _RunStub:
        def __init__(self, views):
            self.views = list(views)
            self.taps = []

        async def scene(self, pred, what="", timeout=15):
            while self.views:
                cand = self.views.pop(0)
                if pred(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, reason, point=None):
            self.taps.append((el.text, reason))

    state = produce.ProduceState(
        run_id="resumed",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run = _RunStub(
        [
            make_reset_view(2.0),
            make_title_view(3.0),
            make_title_view(4.0),
            make_login_view(5.0),
            make_login_view(6.0),
            reopen_view,
        ]
    )
    returned = asyncio.run(
        reset.recover(run, tmp_path, state, produce.ProduceGuard(), source, first)
    )
    assert returned is reopen_view
    assert state.drinks == ["初星ホエイプロテイン"]
    assert [label for label, _ in run.taps] == ["タイトルヘ", "TAP TO START", "ログインボーナス"]
    mark_path = tmp_path / "produce" / "reviews" / f"{source}.rollover.json"
    assert mark_path.is_file()
    mark_data = json.loads(mark_path.read_text())
    assert mark_data["mode"] == "midrun"
    assert mark_data["week"] == 3
    assert reset.completed_trace(tmp_path, "any.jsonl") is False

    # Title screen with Ver.3.7.1 slash/plus noise ('TAP TO START/ +') recovers mid-run stopped state.
    title_slash = make_title_view(10.0)
    for e in title_slash.elements:
        if e.text == "TAP TO START":
            e.text = "TAP TO START/ +"
        elif e.text == "Ver.2.9.0":
            e.text = "Ver.3.7.1"
    assert reset.is_title(title_slash) and reset.step(title_slash)[0] == "title"
    title_slash2 = make_title_view(10.5)
    for e in title_slash2.elements:
        if e.text == "TAP TO START":
            e.text = "TAP TO START/ +"
        elif e.text == "Ver.2.9.0":
            e.text = "Ver.3.7.1"
    reopen_view2 = View(
        [El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース再開", "primary")],
        ts=13.0,
    )
    title_run = _RunStub([title_slash2, make_login_view(11.0), make_login_view(12.0), reopen_view2])
    title_state = produce.ProduceState(
        run_id="resumed-title",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    source2 = "20261215-015744-初-legend-葛城リーリヤ_Agitato_"
    (runs_dir / f"{source2}.json").write_text(
        json.dumps(
            {
                "run_id": source2,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 9,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 370,
                "stats": {"vo": 353, "da": 690, "vi": 784},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["フレッシュビネガー"],
                "campaign_origin": "origin-title",
                "started_at": 150.0,
                "updated_at": 250.0,
                "history": [{"screen": "consult", "week": 9}],
            },
            ensure_ascii=False,
        )
    )
    got_view = asyncio.run(reset.recover(title_run, tmp_path, title_state, produce.ProduceGuard(), source2, title_slash))
    assert got_view is reopen_view2
    assert getattr(title_state, "_reopened_from_title", False) is True
    assert [label for label, _ in title_run.taps] == ["TAP TO START/ +", "ログインボーナス"]

    # Safety negative check: stopped checkpoint ending in lesson_or_exam must raise without tapping.
    bad_source = "20261214-200158-初-legend-葛城リーリヤ_Agitato_"
    (runs_dir / f"{bad_source}.json").write_text(
        json.dumps(
            {
                "run_id": bad_source,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 3,
                "total_weeks": 18,
                "stamina": 35,
                "max_stamina": 45,
                "p_points": 110,
                "stats": {"vo": 230, "da": 305, "vi": 407},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "campaign_origin": "origin-2",
                "started_at": 300.0,
                "updated_at": 400.0,
                "history": [{"screen": "lesson_or_exam"}],
            },
            ensure_ascii=False,
        )
    )
    bad_state = produce.ProduceState(
        run_id="resumed-bad",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    bad_run = _RunStub([make_reset_view(2.0)])
    with pytest.raises(ValueError, match="wrong mid-run checkpoint"):
        asyncio.run(reset.recover(bad_run, tmp_path, bad_state, produce.ProduceGuard(), bad_source, first))
    assert bad_run.taps == []
    assert not (tmp_path / "produce" / "reviews" / f"{bad_source}.rollover.json").exists()
