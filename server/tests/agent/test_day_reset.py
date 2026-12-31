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


def test_day_reset_200741_post_login_popups_and_consult_landing(tmp_path, monkeypatch):
    import asyncio
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    # Negative tests: spend/confirm/gacha/jewel/destructive popups are NEVER dismissed by day_reset.step.
    for word in ("購入", "消費", "交換", "ガシャ", "ジュエル", "課金", "決定", "削除", "破棄", "リタイア"):
        blocked_close = View(
            [
                El("dialog", (0.05, 0.2, 0.9, 0.6), "+"),
                El("text", (0.1, 0.25, 0.8, 0.05), f"お知らせ {word}"),
                El("button", (0.3, 0.8, 0.4, 0.06), "閉じる", "secondary"),
            ],
            ts=1.0,
        )
        blocked_next = View(
            [
                El("text", (0.1, 0.25, 0.8, 0.05), word),
                El("text", (0.25, 0.85, 0.5, 0.05), "TAP TO NEXT"),
            ],
            ts=1.0,
        )
        assert reset.step(blocked_close) is None
        assert reset.step(blocked_next) is None

    reset_view = View(
        [
            El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
            El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
            El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
            El("button", (0.3241, 0.876, 0.3537, 0.0625), "×タイトルへ", "secondary"),
        ],
        ts=1.0,
    )
    title_view = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=3.0,
    )
    login_view = View(
        [
            El("text", (0.2, 0.12, 0.6, 0.05), "LOGIN BONUS"),
            El("text", (0.2, 0.18, 0.6, 0.05), "ログインボーナス"),
        ],
        ts=5.0,
    )
    tap_next_view = View(
        [
            El("text", (0.2, 0.18, 0.6, 0.05), "獲得"),
            El("text", (0.25, 0.85, 0.5, 0.05), "TAP TO NEXT+"),
        ],
        ts=7.0,
    )
    notice_view = View(
        [
            El("dialog", (0.05, 0.2, 0.9, 0.6), "+"),
            El("text", (0.1, 0.22, 0.8, 0.05), "お知らせ"),
            El("text", (0.1, 0.32, 0.8, 0.05), "開催期間"),
            El("button", (0.3, 0.82, 0.4, 0.06), "閉じる", "secondary"),
        ],
        ts=9.0,
    )
    reopen_view = View(
        [El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース中", "primary")],
        ts=11.0,
    )
    consult_view = View(
        [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "相談", "secondary"),
            El("text", (0.5074, 0.0719, 0.1037, 0.0312), "480"),
            El("text", (0.1722, 0.2313, 0.6593, 0.0208), "Pポイントと交換するものを選んでください"),
            El("button", (0.513, 0.7292, 0.413, 0.0563), "削除 100", "secondary"),
            El("button", (0.3352, 0.8187, 0.3315, 0.0583), "交換する", "dim"),
            El("button", (0.7852, 0.8167, 0.2148, 0.0625), "終了", "secondary"),
        ],
        ts=11.0,
    )
    assert reset.step(tap_next_view)[0] == "tap_next"
    assert reset.step(notice_view)[0] == "notice_close"

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    source = "20261217-200741-初-legend-葛城リーリヤ_Agitato_"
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
                "week": 8,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 380,
                "stats": {"vo": 353, "da": 690, "vi": 784},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "campaign_origin": "origin-200741",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 8}],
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

    def _bump(v, ts):
        from copy import deepcopy
        c = deepcopy(v)
        c.ts = ts
        return c

    state = produce.ProduceState(
        run_id="resumed-200741-home",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run_home = _RunStub(
        [
            _bump(reset_view, 2.0),
            title_view,
            _bump(title_view, 4.0),
            login_view,
            _bump(login_view, 6.0),
            tap_next_view,
            _bump(tap_next_view, 8.0),
            notice_view,
            _bump(notice_view, 10.0),
            reopen_view,
        ]
    )
    got_home = asyncio.run(reset.recover(run_home, tmp_path, state, produce.ProduceGuard(), source, reset_view))
    assert got_home is reopen_view
    assert [t[0] for t in run_home.taps] == ["×タイトルへ", "TAP TO START", "ログインボーナス", "TAP TO NEXT+", "閉じる"]

    # Also verifies direct mid-run `consult` acceptance after rollover.
    state2 = produce.ProduceState(
        run_id="resumed-200741-consult",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run_consult = _RunStub(
        [
            _bump(reset_view, 2.0),
            title_view,
            _bump(title_view, 4.0),
            login_view,
            _bump(login_view, 6.0),
            notice_view,
            _bump(notice_view, 10.0),
            consult_view,
        ]
    )
    got_consult = asyncio.run(reset.recover(run_consult, tmp_path, state2, produce.ProduceGuard(), source, reset_view))
    assert got_consult is consult_view
    assert [t[0] for t in run_consult.taps] == ["×タイトルへ", "TAP TO START", "ログインボーナス", "閉じる"]


def test_day_reset_202550_rapid_buffered_frames_and_unrecognized_blank_guard(tmp_path, monkeypatch):
    """100+ rapid loading/fade frames after `×タイトルへ` (reproducing `20261217-202550`)
    throttle with `_POLL_SLEEP_S`, respect `reset`/`title` cooldowns, and reach Home `プロデュース中`,
    while 10 unrecognized non-loading frames still fail with `unrecognized daily transition`.
    """
    import asyncio
    from copy import deepcopy
    from gk.agent.scene import El, View

    sleeps = []

    async def _fast_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    source = "20261217-200741-初-legend-葛城リーリヤ_Agitato_"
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
                "week": 8,
                "total_weeks": 18,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 380,
                "stats": {"vo": 353, "da": 690, "vi": 784},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "campaign_origin": "origin-202550",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 8}],
            },
            ensure_ascii=False,
        )
    )

    reset_base = View(
        [
            El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
            El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
            El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
            El("button", (0.3241, 0.876, 0.3537, 0.0625), "×タイトルへ", "secondary"),
        ],
        ts=1.0,
    )
    loading_base = View([El("text", (0.35, 0.85, 0.3, 0.04), "Now Loading...")], ts=0.0)
    title_base = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=0.0,
    )
    reopen_view = View([El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース中", "primary")], ts=200.0)

    def _at(tmpl, ts):
        c = deepcopy(tmpl)
        c.ts = ts
        return c

    # Reproduces 20261217-202550: fresh reset, 75 lingering reset frames (< 4s -> no spam tap,
    # then > 4s -> 2nd reset tap allowed once), 40 rapid loading frames, title frames, reopen.
    stream = [_at(reset_base, 2.0)]
    ts = 2.5
    for _ in range(75):
        stream.append(_at(reset_base, round(ts, 4)))
        ts += 0.03  # 75 * 0.03 = 2.25s (< 4.0s cooldown; only 1 reset tap!)
    # Advance past 4.0s cooldown while reset still lingers to verify bounded retry (reset_taps < 2).
    stream.append(_at(reset_base, 7.0))
    stream.append(_at(reset_base, 7.5))
    ts = 8.0
    for _ in range(40):
        stream.append(_at(loading_base, round(ts, 4)))
        ts += 0.03
    stream.extend([_at(title_base, 12.0), _at(title_base, 12.5), _at(title_base, 13.0), reopen_view])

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
        run_id="resumed-202550",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run = _RunStub(stream)
    got = asyncio.run(reset.recover(run, tmp_path, state, produce.ProduceGuard(), source, reset_base))
    assert got is reopen_view
    assert [t[0] for t in run.taps] == ["×タイトルへ", "×タイトルへ", "TAP TO START"]
    assert sleeps.count(1.5) == 3
    assert sleeps.count(reset._POLL_SLEEP_S) >= 110

    # Existing blank >= 10 failure path remains intact on unrecognized non-loading screens.
    weird_base = View([El("text", (0.2, 0.4, 0.6, 0.05), "謎の画面")], ts=0.0)
    bad_stream = [_at(reset_base, 2.0)] + [_at(weird_base, 3.0 + i) for i in range(15)]
    bad_state = produce.ProduceState(
        run_id="resumed-202550-bad",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    with pytest.raises(ValueError, match="unrecognized daily transition"):
        asyncio.run(reset.recover(_RunStub(bad_stream), tmp_path, bad_state, produce.ProduceGuard(), source, reset_base))


def test_day_reset_4koma_loading_parked_login_and_ancestor_rollover(tmp_path, monkeypatch):
    import asyncio
    from copy import deepcopy
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    def _run_doc(run_id, *, origin="origin-roll", parent=None, sources=None, week=8, history=None, started_at=100.0, updated_at=200.0):
        doc = {
            "run_id": run_id,
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "plan": "センス",
            "status": "stopped",
            "dry_run": False,
            "post_produce": False,
            "week": week,
            "total_weeks": 18,
            "stamina": 45,
            "max_stamina": 45,
            "p_points": 380,
            "stats": {"vo": 353, "da": 690, "vi": 784},
            "deck": ["ステップの基本"],
            "items": ["天性の才能"],
            "drinks": ["初星ホエイプロテイン"],
            "campaign_origin": origin,
            "started_at": started_at,
            "updated_at": updated_at,
            "history": history if history is not None else [{"screen": "unknown", "week": week}],
        }
        if parent is not None:
            doc["campaign_parent"] = parent
        if sources is not None:
            doc["campaign_sources"] = sources
        return doc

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

    def _at(tmpl, ts):
        c = deepcopy(tmpl)
        c.ts = ts
        return c

    # (a) 4-koma `Now Loading` comic tip classifies as `event_choice` yet does NOT exit early
    #     and does NOT increment `blank` across >10 frames, reaching login -> Home `プロデュース中`.
    root_a = tmp_path / "comic"
    (root_a / "produce" / "runs").mkdir(parents=True)
    src_a = "20261217-203000-初-legend-葛城リーリヤ_Agitato_"
    (root_a / "produce" / "runs" / f"{src_a}.json").write_text(
        json.dumps(_run_doc(src_a, origin="origin-a"), ensure_ascii=False)
    )
    reset_v = View(
        [
            El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
            El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
            El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
            El("button", (0.3241, 0.876, 0.3537, 0.0625), "×タイトルへ", "secondary"),
        ],
        ts=1.0,
    )
    comic_v = View(
        [
            El("button", (0.12, 0.35, 0.76, 0.08), "お姉ちゃんだもの! 当然でしょ!", "secondary"),
            El("button", (0.12, 0.48, 0.76, 0.08), "だって姉だから!", "secondary"),
            El("text", (0.35, 0.86, 0.3, 0.04), "Now Loading..."),
        ],
        ts=3.0,
    )
    assert produce.inspect_produce_screen(comic_v).kind == "event_choice"
    assert reset.step(comic_v) is None

    parked_login_v = View(
        [
            El("text", (0.15, 0.10, 0.7, 0.04), "150日ログインまで あと5日 1,000"),
            El("text", (0.20, 0.18, 0.6, 0.05), "LOGIN BONUS"),
            El("text", (0.20, 0.24, 0.6, 0.05), "ログインボーナス"),
            El("text", (0.20, 0.60, 0.4, 0.04), "レッスンノート"),
            El("text", (0.65, 0.60, 0.15, 0.04), "100"),
        ],
        ts=20.0,
    )
    reopen_v = View([El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース中", "primary")], ts=30.0)
    stream_a = [_at(reset_v, 2.0)] + [_at(comic_v, 3.0 + 0.5 * i) for i in range(14)] + [
        parked_login_v,
        _at(parked_login_v, 21.0),
        reopen_v,
    ]
    st_a = produce.ProduceState(
        run_id="resumed-comic",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run_a = _RunStub(stream_a)
    got_a = asyncio.run(reset.recover(run_a, root_a, st_a, produce.ProduceGuard(), src_a, reset_v))
    assert got_a is reopen_v
    assert [t[0] for t in run_a.taps] == ["×タイトルへ", "ログインボーナス"]

    # (b) Direct resume on parked `LOGIN BONUS` + `'EVENT LOGIN BONUS'` variant.
    root_b = tmp_path / "login_direct"
    (root_b / "produce" / "runs").mkdir(parents=True)
    src_b = "20261217-203100-初-legend-葛城リーリヤ_Agitato_"
    (root_b / "produce" / "runs" / f"{src_b}.json").write_text(
        json.dumps(_run_doc(src_b, origin="origin-b"), ensure_ascii=False)
    )
    assert reset.can_resume_entry(root_b, src_b, parked_login_v) is True
    ev_b, btn_b = reset.step(parked_login_v)
    assert ev_b == "login" and btn_b.text == "ログインボーナス"
    assert produce.ProduceGuard().check_tap(parked_login_v, btn_b.text, "return from daily reset to Produce")["decision"] == "allow"

    event_login_v = View(
        [
            El("text", (0.2, 0.14, 0.6, 0.05), "EVENT LOGIN BONUS"),
            El("text", (0.2, 0.22, 0.6, 0.05), "ログインボーナス"),
        ],
        ts=20.0,
    )
    assert reset.step(event_login_v)[0] == "login"
    assert reset.can_resume_entry(root_b, src_b, event_login_v) is True

    st_b = produce.ProduceState(
        run_id="resumed-login",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run_b = _RunStub([_at(parked_login_v, 21.0), reopen_v])
    got_b = asyncio.run(reset.recover(run_b, root_b, st_b, produce.ProduceGuard(), src_b, parked_login_v))
    assert got_b is reopen_v
    assert (root_b / "produce" / "reviews" / f"{src_b}.rollover.json").is_file()
    assert [t[0] for t in run_b.taps] == ["ログインボーナス"]

    # (c) Ancestor `.rollover.json` resume on `notice_close` / `tap_next` when latest segment has
    #     0 non-reopen taps, plus negative checks for missing rollover and post-rollover non-reopen tap.
    anc_id = "20261217-200741-初-legend-葛城リーリヤ_Agitato_"
    child_ok = "20261217-202550-初-legend-葛城リーリヤ_Agitato_"
    child_tapped = "20261217-202600-初-legend-葛城リーリヤ_Agitato_"
    no_roll_id = "20261217-202700-初-legend-葛城リーリヤ_Agitato_"

    def _setup_ancestor_dir(name, *, with_rollover=True, child_id=None, child_hist=None):
        base = tmp_path / name
        (base / "produce" / "runs").mkdir(parents=True)
        (base / "produce" / "reviews").mkdir(parents=True)
        (base / "produce" / "runs" / f"{anc_id}.json").write_text(
            json.dumps(_run_doc(anc_id, origin="origin-c"), ensure_ascii=False)
        )
        if with_rollover:
            (base / "produce" / "reviews" / f"{anc_id}.rollover.json").write_text(
                json.dumps({"mode": "midrun", "source": anc_id, "origin": "origin-c", "week": 8, "updated_at": 200.0})
            )
        if child_id is not None:
            (base / "produce" / "runs" / f"{child_id}.json").write_text(
                json.dumps(
                    _run_doc(
                        child_id,
                        origin="origin-c",
                        parent=anc_id,
                        sources=[anc_id],
                        history=child_hist,
                        started_at=300.0,
                        updated_at=400.0,
                    ),
                    ensure_ascii=False,
                )
            )
        return base

    root_c = _setup_ancestor_dir(
        "anc_ok",
        with_rollover=True,
        child_id=child_ok,
        child_hist=[{"screen": "lobby", "week": 8, "planned_tap": {"label": "プロデュース再開"}}],
    )
    root_tapped = _setup_ancestor_dir(
        "anc_tapped",
        with_rollover=True,
        child_id=child_tapped,
        child_hist=[{"screen": "week_schedule", "week": 8, "planned_tap": {"label": "決定"}}],
    )
    root_noroll = tmp_path / "anc_noroll"
    (root_noroll / "produce" / "runs").mkdir(parents=True)
    (root_noroll / "produce" / "runs" / f"{no_roll_id}.json").write_text(
        json.dumps(_run_doc(no_roll_id, origin="origin-none"), ensure_ascii=False)
    )

    notice_v = View(
        [
            El("dialog", (0.05, 0.2, 0.9, 0.6), "+"),
            El("text", (0.1, 0.22, 0.8, 0.05), "お知らせ"),
            El("button", (0.3, 0.82, 0.4, 0.06), "閉じる", "secondary"),
        ],
        ts=10.0,
    )
    tap_next_v = View(
        [
            El("text", (0.2, 0.18, 0.6, 0.05), "獲得"),
            El("text", (0.25, 0.85, 0.5, 0.05), "TAP TO NEXT"),
        ],
        ts=12.0,
    )
    assert reset.can_resume_entry(root_c, child_ok, notice_v) is True
    assert reset.can_resume_entry(root_c, child_ok, tap_next_v) is True
    assert reset.can_resume_entry(root_noroll, no_roll_id, notice_v) is False
    assert reset.can_resume_entry(root_noroll, no_roll_id, tap_next_v) is False
    assert reset.can_resume_entry(root_tapped, child_tapped, notice_v) is False
    assert reset.can_resume_entry(root_tapped, child_tapped, tap_next_v) is False

    st_c = produce.ProduceState(
        run_id="resumed-anc",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run_c = _RunStub([_at(notice_v, 11.0), tap_next_v, _at(tap_next_v, 13.0), reopen_v])
    got_c = asyncio.run(reset.recover(run_c, root_c, st_c, produce.ProduceGuard(), child_ok, notice_v))
    assert got_c is reopen_v
    assert [t[0] for t in run_c.taps] == ["閉じる", "TAP TO NEXT"]

    st_tapped = produce.ProduceState(
        run_id="resumed-tapped",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    with pytest.raises(ValueError, match="expected exact day-change screen"):
        asyncio.run(reset.recover(_RunStub([_at(notice_v, 11.0)]), root_tapped, st_tapped, produce.ProduceGuard(), child_tapped, notice_v))


def test_session_timeout_return_to_title_and_direct_event_choice_recovery(tmp_path, monkeypatch):
    """Session timeout `通信エラ-` + `時間が経っているのでタイトルに戻します` with `閉じる`/`×閉じる`/`メ閉じる`
    triggers bounded title recovery (including cross-frame close glyph jitter and landing on `event_choice`),
    while fatal `別の端末` / `アクセストークン` dialogs stay untouched and `_is_retryable_comm_error_view` rejects both."""
    import asyncio
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)

    def _timeout_view(btn_txt: str = "閉じる", *, btn_state: str = "secondary", ts: float = 1.0) -> View:
        return View(
            [
                El("dialog", (0.037, 0.72, 0.926, 0.19), "通信エラ-"),
                El("button", (0.037, 0.72, 0.767, 0.05), "通信エラ-", "secondary"),
                El("text", (0.08, 0.78, 0.84, 0.03), "時間が経っているのでタイトルに戻します。"),
                El("button", (0.324, 0.876, 0.354, 0.062), btn_txt, btn_state),
            ],
            ts=ts,
        )

    for lbl in ("閉じる", "×閉じる", "メ閉じる"):
        tv = _timeout_view(lbl)
        btn = reset.interruption(tv)
        assert btn is not None and btn.text == lbl
        assert produce._is_retryable_comm_error_view(tv) is False
        assert produce._retryable_comm_error_btn(tv) is None

    # `step()` notice close also recognizes `"メ閉じる"`.
    notice_me = View(
        [
            El("dialog", (0.05, 0.2, 0.9, 0.6), "+"),
            El("text", (0.1, 0.22, 0.8, 0.05), "お知らせ"),
            El("button", (0.3, 0.82, 0.4, 0.06), "メ閉じる", "secondary"),
        ],
        ts=2.0,
    )
    assert reset.step(notice_me)[0] == "notice_close"

    # Negative safety: maintenance/unrelated fatal dialogs stay untouched and return None.
    maint_v = View(
        [
            El("dialog", (0.037, 0.72, 0.926, 0.19), "通信エラー"),
            El("text", (0.08, 0.78, 0.84, 0.03), "現在メンテナンス中です。タイトルへ戻ります。"),
            El("button", (0.324, 0.876, 0.354, 0.062), "× タイトルヘ", "secondary"),
        ],
        ts=3.0,
    )
    assert reset.interruption(maint_v) is None
    assert produce._is_retryable_comm_error_view(maint_v) is False
    mixed_v = View(
        [
            El("dialog", (0.037, 0.72, 0.926, 0.19), "通信エラ-"),
            El("text", (0.08, 0.78, 0.84, 0.03), "別の端末で時間が経っているのでタイトルに戻します。"),
            El("button", (0.324, 0.876, 0.354, 0.062), "閉じる", "secondary"),
        ],
        ts=3.5,
    )
    assert reset.interruption(mixed_v) is None

    src = "20261218-012500-初-legend-葛城リーリヤ_Agitato_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    (runs_dir / f"{src}.json").write_text(
        json.dumps(
            {
                "run_id": src,
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "センス",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 18,
                "total_weeks": 18,
                "stamina": 20,
                "max_stamina": 36,
                "p_points": 120,
                "stats": {"vo": 1000, "da": 900, "vi": 800},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": [],
                "campaign_origin": "origin-timeout",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 18}],
            },
            ensure_ascii=False,
        )
    )

    assert reset.can_resume_entry(tmp_path, src, _timeout_view("閉じる")) is True
    assert reset.can_resume_entry(tmp_path, src, maint_v) is False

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

    title_v = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "タップしてスタート"),
        ],
        ts=10.0,
    )
    title_v2 = View(list(title_v.elements), ts=11.0)
    event_end = View(
        [
            El("text", (0.10, 0.04, 0.25, 0.03), "【CEnd】"),
            El("button", (0.78, 0.04, 0.18, 0.05), "SKIP", "primary"),
            El("text", (0.12, 0.72, 0.40, 0.04), "リーリヤ"),
            El("text", (0.12, 0.78, 0.76, 0.04), "夢の舞台が終わりました。"),
        ],
        ts=15.0,
    )

    st = produce.ProduceState(
        run_id="resumed-timeout",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run = _RunStub(
        [
            _timeout_view("×閉じる", ts=2.0),  # tests `閉じる` vs `×閉じる` glyph jitter match!
            title_v,
            title_v2,
            event_end,
        ]
    )
    got = asyncio.run(reset.recover(run, tmp_path, st, produce.ProduceGuard(), src, _timeout_view("閉じる", ts=1.0)))
    assert got is event_end
    assert [t[0] for t in run.taps] == ["×閉じる", "タップしてスタート"]


def test_token_expiry_return_to_title_in_campaign_and_home_recovery(tmp_path, monkeypatch):
    """Exact OCR from `20261218-071339-初-legend-葛城リーリヤ_白線_` (`通信エラー` + split-line
    `アクセストークンの有効` / `期限が切れたため、タイトルへ戻ります。` + `× タイトルヘ`) recovers
    cleanly both in-campaign (`source=<run_id>`) and pre-setup/Home (`source=None` and mid-loop
    `produce_play` after tapping `プロデュース`), while `_is_retryable_comm_error_view` rejects it
    and maintenance/billing dialogs stay blocked."""
    import asyncio
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _token_expiry_view(btn_txt: str = "× タイトルヘ", *, btn_state: str = "secondary", ts: float = 1.0) -> View:
        return View(
            [
                El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信エラー"),
                El("button", (0.037, 0.7073, 0.7667, 0.049), "通信エラー", "secondary"),
                El("button", (0.3241, 0.876, 0.3519, 0.0604), btn_txt, btn_state),
                El("text", (0.0759, 0.7812, 0.8426, 0.0271), "別の端末でログインされたか、アクセストークンの有効"),
                El("text", (0.0722, 0.8083, 0.6296, 0.0292), "期限が切れたため、タイトルへ戻ります。"),
            ],
            ts=ts,
        )

    for lbl in ("タイトルへ", "×タイトルへ", "× タイトルヘ", "Xタイトルへ", "xタイトルへ", "メタイトルへ"):
        tv = _token_expiry_view(lbl)
        btn = reset.interruption(tv)
        assert btn is not None and btn.text == lbl
        assert produce._is_retryable_comm_error_view(tv) is False
        assert produce._retryable_comm_error_btn(tv) is None
        assert produce.ProduceGuard().check_tap(tv, btn.text, "return from interruption to Home")["decision"] == "allow"

    # Dim or primary button is rejected; maintenance / billing / generic comm error stay untouched.
    assert reset.interruption(_token_expiry_view("× タイトルヘ", btn_state="primary")) is None
    assert reset.interruption(_token_expiry_view("× タイトルヘ", btn_state="dim")) is None
    for blocked_body in (
        "メンテナンスのためタイトルへ戻ります。",
        "ジュエル購入エラーのためタイトルへ戻ります。",
        "通信中にエラーが発生しました。タイトルへ戻ります。",
    ):
        bv = View(
            [
                El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信エラー"),
                El("text", (0.0759, 0.7812, 0.8426, 0.0271), blocked_body),
                El("button", (0.3241, 0.876, 0.3519, 0.0604), "× タイトルヘ", "secondary"),
            ],
            ts=1.0,
        )
        assert reset.interruption(bv) is None

    def _title_view(ts: float) -> View:
        return View(
            [
                El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
                El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
                El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
            ],
            ts=ts,
        )

    def _login_view(ts: float) -> View:
        return View(
            [
                El("text", (0.2, 0.12, 0.6, 0.05), "LOGIN BONUS"),
                El("text", (0.2, 0.18, 0.6, 0.05), "ログインボーナス"),
            ],
            ts=ts,
        )

    def _home_view(ts: float) -> View:
        return View(
            [
                El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
                El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
                El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
            ],
            ts=ts,
        )

    reopen_v = View([El("button", (0.65, 0.78, 0.28, 0.08), "プロデュース再開", "primary")], ts=20.0)

    class _RunStub:
        def __init__(self, views, *, args=None):
            self.views = list(views)
            self.taps = []
            self.args = dict(args or {})
            self.steps = []

        async def scene(self, pred=None, what="", timeout=15):
            while self.views:
                cand = self.views.pop(0)
                if pred is None or pred(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, reason, point=None):
            self.taps.append((el.text, reason))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

    # 1. In-campaign recovery (`source=<run_id>`), including cross-frame glyph jitter (`× タイトルヘ` -> `メタイトルへ`).
    src = "20261218-071339-初-legend-葛城リーリヤ_白線_"
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    (runs_dir / f"{src}.json").write_text(
        json.dumps(
            {
                "run_id": src,
                "idol": "葛城リーリヤ【白線】",
                "scenario": "初",
                "difficulty": "legend",
                "plan": "ロジック",
                "status": "stopped",
                "dry_run": False,
                "post_produce": False,
                "week": 4,
                "total_weeks": 18,
                "stamina": 30,
                "max_stamina": 40,
                "p_points": 120,
                "stats": {"vo": 150, "da": 180, "vi": 220},
                "deck": ["笑顔の基本"],
                "items": ["夢へのライフログ"],
                "drinks": [],
                "campaign_origin": "origin-token",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 4}],
            },
            ensure_ascii=False,
        )
    )
    assert reset.can_resume_entry(tmp_path, src, _token_expiry_view()) is True
    st_camp = produce.ProduceState(
        run_id="resumed-token-camp",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_camp = _RunStub([_token_expiry_view("メタイトルへ", ts=2.0), _title_view(3.0), _title_view(4.0), reopen_v])
    got_camp = asyncio.run(reset.recover(run_camp, tmp_path, st_camp, produce.ProduceGuard(), src, _token_expiry_view(ts=1.0)))
    assert got_camp is reopen_v
    assert [t[0] for t in run_camp.taps] == ["メタイトルへ", "TAP TO START"]
    assert (tmp_path / "produce" / "reviews" / f"{src}.rollover.json").is_file()

    # 2. Pre-setup / Home recovery (`source=None`) lands cleanly on Home (`lobby`) without writing a rollover marker.
    home_v = _home_view(10.0)
    st_home = produce.ProduceState(
        run_id="fresh-token-home",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_home = _RunStub([_token_expiry_view("× タイトルヘ", ts=2.0), _title_view(3.0), _title_view(4.0), _login_view(5.0), _login_view(6.0), home_v])
    got_home = asyncio.run(reset.recover(run_home, tmp_path, st_home, produce.ProduceGuard(), None, _token_expiry_view(ts=1.0)))
    assert got_home is home_v
    assert [t[0] for t in run_home.taps] == ["× タイトルヘ", "TAP TO START", "ログインボーナス"]
    assert getattr(st_home, "_reopened_from_title", False) is False

    # 3. `produce_play` triggered right after tapping `プロデュース` on Home recovers to Home and taps `プロデュース` again!
    home_root = tmp_path / "live_home_loop"
    monkeypatch.setenv("GK_DATA", str(home_root))
    setup_v = View(
        [
            El("text", (0.1, 0.04, 0.4, 0.04), "1.プロデュースアイドル選択"),
            El("button", (0.65, 0.88, 0.3, 0.06), "次へ", "primary"),
        ],
        ts=20.0,
    )
    run_play = _RunStub(
        [
            _home_view(1.0),                 # verify entry screen -> lobby -> tap プロデュース
            _token_expiry_view(ts=2.0),      # mid-loop unknown -> triggers day_reset.recover(source=None)
            _token_expiry_view(ts=3.0),      # fresh verify inside day_reset.recover
            _title_view(4.0),
            _title_view(5.0),
            _home_view(6.0),                 # returned from day_reset.recover -> next step taps プロデュース again!
            setup_v,
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "plan": "ロジック",
            "dry_run": "0",
            "max_steps": "3",
        },
    )
    res = asyncio.run(produce.produce_play(run_play))
    assert "stopped safely" not in res
    assert [t[0] for t in run_play.taps] == ["プロデュース", "× タイトルヘ", "TAP TO START", "プロデュース"]

    # 4. `produce_play` launched fresh when ALREADY parked on the token-expiry modal recovers to Home and taps `プロデュース`.
    entry_root = tmp_path / "live_entry_token"
    monkeypatch.setenv("GK_DATA", str(entry_root))
    run_entry = _RunStub(
        [
            _token_expiry_view(ts=1.0),      # entry screen is already the token-expiry modal
            _token_expiry_view(ts=2.0),      # fresh verify inside day_reset.recover
            _title_view(3.0),
            _title_view(4.0),
            _home_view(5.0),                 # returned as first_view -> step 1 taps プロデュース
            setup_v,
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "plan": "ロジック",
            "dry_run": "0",
            "max_steps": "1",
        },
    )
    res_entry = asyncio.run(produce.produce_play(run_entry))
    assert "stopped safely" not in res_entry
    assert [t[0] for t in run_entry.taps] == ["× タイトルヘ", "TAP TO START", "プロデュース"]


def test_go_home_waits_transient_fade_in_and_taps_finish_summary_card(monkeypatch):
    """`Run.home()` tolerates brief transient `「?」` fade-in frames before the final Produce Summary Card
    (`完了する`) appears, taps `完了する` cleanly, and still raises `Failed` on persistent dead-end screens.
    """
    import asyncio
    import pytest
    from gk.agent import actions
    from gk.agent.scene import El, View

    async def _fast_sleep(_s):
        return None

    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    class _HomeRun(actions.Run):
        def __init__(self, views: list[View]):
            self._views = list(views)
            self.taps: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, *_a, **_kw) -> View:
            return self._views.pop(0)

        async def tap(self, el: El, why: str = "", **_kw):
            self.taps.append(el.text)

        async def round_close(self) -> bool:
            return False

    fade_in = View([El("text", (0.48, 0.48, 0.04, 0.03), "?")], ts=1.0)
    summary_card = View([
        El("text", (0.20, 0.10, 0.60, 0.04), "プロデュース評価"),
        El("text", (0.25, 0.30, 0.50, 0.03), "最終試験 3位"),
        El("button", (0.32, 0.86, 0.36, 0.06), "完了する", "primary"),
    ], ts=2.0)
    home_v = View([
        El("text", (0.04, 0.92, 0.14, 0.03), "ホーム"),
        El("text", (0.22, 0.92, 0.14, 0.03), "コミュ"),
        El("text", (0.40, 0.92, 0.18, 0.03), "アイドル"),
        El("text", (0.60, 0.92, 0.18, 0.03), "コンテスト"),
        El("text", (0.80, 0.92, 0.14, 0.03), "ガシャ"),
        El("text", (0.04, 0.72, 0.18, 0.03), "お仕事"),
        El("text", (0.04, 0.62, 0.18, 0.03), "ミッション"),
        El("button", (0.70, 0.78, 0.25, 0.08), "プロデュース", "primary"),
    ], ts=3.0)

    assert actions._is_completion_screen(summary_card) is True
    run = _HomeRun([fade_in, fade_in, summary_card, home_v])
    got = asyncio.run(run.home())
    assert got.is_home
    assert run.taps == ["完了する"]

    # Negative: persistent dead-end screen with buttons (and no home/back/close/completion) still raises `Failed`.
    dead_end = View([
        El("text", (0.10, 0.05, 0.40, 0.03), "謎の画面"),
        El("button", (0.30, 0.70, 0.40, 0.06), "詳細を見る", "secondary"),
    ], ts=10.0)
    with pytest.raises(actions.Failed, match="no way home from"):
        asyncio.run(_HomeRun([dead_end]).home())


def test_split_login_bonus_step_and_recover_to_home(tmp_path, monkeypatch):
    """Split `LOGIN` + `BONUS` OCR boxes after 05:00 JST reset must be recognized by `day_reset.step`
    and dismissed cleanly inside `day_reset.recover` (never treated as `event_choice`)."""
    import asyncio
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    def make_split_login(ts: float) -> View:
        return View(
            [
                El("button", (0.487, 0.5406, 0.4778, 0.0917), "150日ログインまで あとろ日 1,000", "secondary"),
                El("icon", (0.7574, 0.6823, 0.1222, 0.0917), "1,500"),
                El("text", (0.3222, 0.0542, 0.1889, 0.0323), "LOGIN"),
                El("text", (0.4963, 0.0542, 0.187, 0.0312), "BONUS"),
                El("text", (0.1204, 0.0833, 0.7537, 0.0625), "ログインボーナス"),
                El("text", (0.6889, 0.4, 0.1093, 0.025), "5,000"),
                El("text", (0.2352, 0.8198, 0.1333, 0.0437), "再挑戦"),
            ],
            ts=ts,
        )

    v = make_split_login(10.0)
    guard = produce.ProduceGuard()
    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "unknown"
    assert "ログインボーナス" in info.cues
    assert not info.danger.dangerous

    ev = reset.step(v)
    assert ev is not None and ev[0] == "login" and ev[1].text == "ログインボーナス"
    assert guard.check_tap(v, ev[1].text, "dismiss login bonus")["decision"] == "allow"

    # Removing the OCR-anchored `ログインボーナス` banner yields None (no hardcoded fallback).
    v_missing = make_split_login(10.5)
    v_missing.elements = [e for e in v_missing.elements if e.text != "ログインボーナス"]
    assert reset.step(v_missing) is None

    notice_v = View(
        [
            El("dialog", (0.06, 0.18, 0.88, 0.68), "お知らせ"),
            El("button", (0.35, 0.82, 0.30, 0.06), "閉じる", "secondary"),
        ],
        ts=12.0,
    )
    reopen_v = View(
        [El("button", (0.252, 0.740, 0.380, 0.104), "プロデュース中 9週目", "secondary")],
        ts=14.0,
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

    st = produce.ProduceState(
        run_id="split-login-home",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run = _RunStub(
        [
            make_split_login(11.0),
            notice_v,
            View(list(notice_v.elements), ts=13.0),
            reopen_v,
        ]
    )
    got = asyncio.run(reset.recover(run, tmp_path, st, guard, None, v))
    assert got is reopen_v
    assert [label for label, _ in run.taps] == ["ログインボーナス", "閉じる"]


def test_dim_home_resume_control_unambiguous_after_day_reset():
    """Home's translucent `プロデュース中 9週目` pill tagged `state='dim'` over a dark idol dress
    must stay anchored in `_scout_live_scene` and satisfy `_is_reopen_label` (no ambiguous resume stop)."""
    import asyncio
    from types import SimpleNamespace
    from gk.agent.scene import El, View

    home_dim_merged = View(
        [
            El("button", (0.4148, 0.0229, 0.2685, 0.0292), "99/100", "dim"),
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント", badge=True),
            El("icon", (0.0481, 0.4177, 0.0926, 0.076), "活動費"),
            El("icon", (0.8333, 0.4167, 0.1407, 0.0792), "ミッション"),
            El("text", (0.05, 0.5625, 0.0944, 0.0229), "お仕事"),
            El("button", (0.2407, 0.7375, 0.3889, 0.1104), "プロデュース中 9週目", "dim"),
            El("icon", (0.8056, 0.6885, 0.1519, 0.1042), "ショップ"),
            El("text", (0.25, 0.9, 0.1222, 0.0396), "アイドル", badge=True),
            El("text", (0.6148, 0.8979, 0.1519, 0.0427), "コンテスト"),
        ],
        ts=100.0,
    )
    home_split = View(
        [
            El("icon", (0.8333, 0.326, 0.1389, 0.075), "プレゼント", badge=True),
            El("icon", (0.0481, 0.4177, 0.0926, 0.076), "活動費"),
            El("icon", (0.8352, 0.4167, 0.137, 0.0771), "ミッション"),
            El("text", (0.05, 0.5625, 0.0944, 0.0229), "お仕事"),
            El("button", (0.2593, 0.7469, 0.3741, 0.0865), "プロデュース中", "secondary"),
            El("text", (0.4481, 0.8104, 0.1037, 0.0271), "9週目"),
            El("icon", (0.8074, 0.6885, 0.1481, 0.1031), "ショップ"),
            El("text", (0.2481, 0.9, 0.1241, 0.0396), "アイドル", badge=True),
            El("text", (0.6148, 0.8979, 0.15, 0.0427), "コンテスト"),
        ],
        ts=101.0,
    )

    guard = produce.ProduceGuard()
    st = produce.ProduceState(
        run_id="home-dim-resume",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    st.campaign_origin = "origin-run"
    st.campaign_parent = "parent-run"
    st.week = 9

    rep_merged = asyncio.run(produce._scout_live_scene(SimpleNamespace(), home_dim_merged, st, 4, guard))
    assert rep_merged["screen"] == "lobby"
    assert rep_merged["recommendation"]["action"] == "enter_produce"
    tap_merged = rep_merged["planned_tap"]
    assert tap_merged is not None
    assert tap_merged["label"] == "プロデュース中 9週目"
    assert tap_merged["point"] == list(home_dim_merged.find("プロデュース中 9週目").centre)
    assert produce._campaign_reopen(home_dim_merged)
    assert produce._is_reopen_label(tap_merged["label"])

    rep_split = asyncio.run(produce._scout_live_scene(SimpleNamespace(), home_split, st, 4, guard))
    assert rep_split["screen"] == "lobby"
    assert rep_split["planned_tap"] is not None
    assert rep_split["planned_tap"]["label"] == "プロデュース中"
    assert produce._is_reopen_label(rep_split["planned_tap"]["label"])

    # Safety guards: never bypass `dim` when a dialog is open, off-Home, wrong point, or non-resume label.
    with_dialog = View([*home_dim_merged.elements, El("dialog", (0.1, 0.2, 0.8, 0.5), "確認")], ts=102.0)
    assert not produce._anchored_home_resume_control(with_dialog, tap_merged)
    off_home = View([El("button", (0.2407, 0.7375, 0.3889, 0.1104), "プロデュース中 9週目", "dim")], ts=103.0)
    assert not produce._anchored_home_resume_control(off_home, tap_merged)
    assert not produce._anchored_home_resume_control(home_dim_merged, {"label": "プロデュース中 9週目", "point": [0.5, 0.5]})
    plain_dim = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("icon", (0.8333, 0.4167, 0.1407, 0.0792), "ミッション"),
            El("button", (0.2407, 0.7375, 0.3889, 0.1104), "プロデュース", "dim"),
        ],
        ts=104.0,
    )
    plain_btn = plain_dim.find("プロデュース")
    assert not produce._anchored_home_resume_control(plain_dim, {"label": "プロデュース", "point": list(plain_btn.centre)})


def test_wednesday_gakumas_day_login_bonus_recovery_and_jewel_modal_blocks(tmp_path, monkeypatch):
    """Exact `seq: 41906` / `41911` 「学マ水曜日」(毎週水曜日は学マスの日) free 250-jewel login bonus
    is safely recognized and dismissed via its OCR-anchored header (even across `每`/`毎` and
    `ジエル`/`ジュエル` jitter), both in `day_reset.recover` and when `produce_play` starts already
    parked on it — while all jewel-spend / gacha / shop / button / dialog modals with `開催期間`
    remain strictly blocked."""
    import asyncio
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _wed_41906(ts: float = 1.0) -> View:
        return View(
            [
                El("text", (0.5667, 0.0708, 0.2444, 0.0208), "每週水曜日は学マスの日"),
                El("text", (0.2352, 0.1677, 0.5315, 0.024), "開催期間:2026/12/3004:59まで"),
                El("text", (0.5111, 0.5448, 0.0778, 0.0219), "250"),
                El("text", (0.4296, 0.5938, 0.137, 0.024), "ジエル"),
                El("text", (0.1407, 0.0292, 0.4352, 0.1385), "学冰"),
                El("text", (0.5019, 0.0792, 0.3481, 0.0875), "曜日m"),
            ],
            ts=ts,
        )

    def _wed_41911(ts: float = 2.0) -> View:
        return View(
            [
                El("text", (0.1407, 0.0292, 0.4352, 0.1385), "学水"),
                El("text", (0.5019, 0.0792, 0.3481, 0.0875), "曜日m"),
                El("text", (0.5667, 0.0708, 0.2444, 0.0208), "毎週水曜日は学マスの日"),
                El("text", (0.2352, 0.1677, 0.5315, 0.024), "開催期間:2026/12/3004:59まで"),
                El("text", (0.5111, 0.5448, 0.0778, 0.0219), "250"),
                El("text", (0.4259, 0.5917, 0.1481, 0.0271), "ジュエル"),
            ],
            ts=ts,
        )

    guard = produce.ProduceGuard()
    for v, expected_label in ((_wed_41906(1.0), "每週水曜日は学マスの日"), (_wed_41911(2.0), "毎週水曜日は学マスの日")):
        rep = guard.classify(v)
        assert not rep.dangerous
        info = produce.inspect_produce_screen(v, guard=guard)
        assert info.kind == "unknown"
        ev = reset.step(v)
        assert ev is not None and ev[0] == "login" and ev[1].text == expected_label
        assert guard.check_tap(v, ev[1].text, "return from interruption to Home")["decision"] == "allow"

    # Missing either required anchor (`毎週水曜日は学マスの日` or `開催期間`) disables both step() and jewel exemption.
    no_header = _wed_41911(3.0)
    no_header.elements = [e for e in no_header.elements if "学マスの日" not in e.text]
    assert reset.step(no_header) is None
    assert guard.classify(no_header).dangerous

    no_period = _wed_41911(3.5)
    no_period.elements = [e for e in no_period.elements if "開催期間" not in e.text]
    assert reset.step(no_period) is None
    assert guard.classify(no_period).dangerous

    # Strict negative safety: gacha / shop / jewel-spend / confirm modals with `開催期間` stay 100% blocked.
    for blocked_word in ("購入", "消費", "交換", "引く", "ガシャ", "ショップ", "実行", "AP回復", "決定", "有償ジュエル", "ジュエル消費"):
        modal_with_period = View(
            [
                El("text", (0.20, 0.12, 0.60, 0.04), "開催期間:2026/12/30 04:59まで"),
                El("text", (0.35, 0.45, 0.30, 0.04), "ジュエル"),
                El("text", (0.25, 0.60, 0.50, 0.04), blocked_word),
            ],
            ts=4.0,
        )
        assert reset.step(modal_with_period) is None
        assert guard.classify(modal_with_period).dangerous

        # Even if a spoofed/hybrid screen also contains `毎週水曜日は学マスの日`, any blocked keyword disqualifies it.
        spoofed = View(list(_wed_41911(4.5).elements) + [El("text", (0.25, 0.75, 0.50, 0.04), blocked_word)], ts=4.5)
        assert reset.step(spoofed) is None
        assert guard.classify(spoofed).dangerous

    # Any dialog or button element on a screen with `毎週水曜日は学マスの日` + `ジュエル` stays blocked.
    with_dialog = View(list(_wed_41911(5.0).elements) + [El("dialog", (0.05, 0.2, 0.9, 0.6), "確認")], ts=5.0)
    assert reset.step(with_dialog) is None
    assert guard.classify(with_dialog).dangerous

    with_button = View(list(_wed_41911(5.5).elements) + [El("button", (0.3, 0.8, 0.4, 0.06), "閉じる", "secondary")], ts=5.5)
    assert reset.step(with_button) is None
    assert guard.classify(with_button).dangerous

    # End-to-end: `produce_play` started while ALREADY parked on `seq: 41906` -> verifies `seq: 41911`
    # across `每`/`毎` + `ジエル`/`ジュエル` jitter, dismisses cleanly, lands on Home, and taps `プロデュース`.
    def _home_view(ts: float) -> View:
        return View(
            [
                El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
                El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
                El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
            ],
            ts=ts,
        )

    setup_v = View(
        [
            El("text", (0.1, 0.04, 0.4, 0.04), "1.プロデュースアイドル選択"),
            El("button", (0.65, 0.88, 0.3, 0.06), "次へ", "primary"),
        ],
        ts=20.0,
    )

    class _RunStub:
        def __init__(self, views, *, args=None):
            self.views = list(views)
            self.taps = []
            self.args = dict(args or {})
            self.steps = []

        async def scene(self, pred=None, what="", timeout=15):
            while self.views:
                cand = self.views.pop(0)
                if pred is None or pred(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, reason, point=None):
            self.taps.append((el.text, reason))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

    entry_root = tmp_path / "wednesday_entry"
    monkeypatch.setenv("GK_DATA", str(entry_root))
    run_entry = _RunStub(
        [
            _wed_41906(1.0),   # entry screen already parked on 学マ水曜日 (`每` + `ジエル`)
            _wed_41911(2.0),   # fresh verify frame inside day_reset.recover (`毎` + `ジュエル`)
            _home_view(5.0),   # returned from day_reset.recover -> step 1 taps プロデュース
            setup_v,
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "plan": "ロジック",
            "dry_run": "0",
            "max_steps": "1",
        },
    )
    res_entry = asyncio.run(produce.produce_play(run_entry))
    assert "stopped safely" not in res_entry
    assert [t[0] for t in run_entry.taps] == ["毎週水曜日は学マスの日", "プロデュース"]


def test_session_auth_error_1003_live_snapshot_and_home_recovery(monkeypatch):
    """Exact live parked `/api/scene` snapshot (`通信工` + `認証エラーです` + `エラーコード:1003` + `× タイトルへ`)
    is safely recognized by `day_reset.is_session_auth_error` / `interruption`, recovers cleanly through
    `Run.home()` -> `day_reset.recover(...)` -> title -> login bonus -> idle Home, and strictly rejects
    all spend/gacha/purchase/delete/abandon/maintenance dialogs."""
    import asyncio
    from gk.agent import actions
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    live_payload = {
        "ms": 716,
        "size": [540, 960],
        "misses": 5,
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.7073, 0.9259, 0.199], "text": "通信工", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.7073, 0.7667, 0.049], "text": "通信工", "score": 0.956, "state": "dim"},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0625], "text": "× タイトルへ", "score": 0.857, "state": "secondary"},
            {"kind": "text", "box": [0.9074, 0.324, 0.0907, 0.0604], "text": "は", "score": 0.956},
            {"kind": "text", "box": [0.0833, 0.5375, 0.2481, 0.0333], "text": "RPランキング", "score": 0.795},
            {"kind": "text", "box": [0.5722, 0.5208, 0.1648, 0.0542], "text": "TOPS", "score": 0.706},
            {"kind": "text", "box": [0.6315, 0.6781, 0.2093, 0.0281], "text": "コンテスト", "score": 0.841},
            {"kind": "text", "box": [0.0778, 0.7844, 0.2389, 0.024], "text": "認証エラーです", "score": 0.999},
            {"kind": "text", "box": [0.0759, 0.8104, 0.3148, 0.0271], "text": "エラーコード:1003", "score": 0.959},
            {"kind": "badge", "box": [0.9259, 0.9083, 0.0167, 0.0104], "score": 1.0},
        ],
        "ts": 1798181695.4767513,
    }
    live_view = produce._as_view(live_payload)

    assert reset.is_session_auth_error(live_view) is True
    btn = reset.interruption(live_view)
    assert btn is not None and btn.text == "× タイトルへ"
    ev = reset.step(live_view)
    assert ev is not None and ev[0] == "reset" and ev[1] is btn
    assert produce._is_retryable_comm_error_view(live_view) is False
    assert produce._has_system_interrupt_text(live_view) is True

    guard = produce.ProduceGuard()
    assert not guard.classify(live_view).dangerous
    assert guard.check_tap(live_view, btn.text, "return from interruption to Home")["decision"] == "allow"

    # OCR variants (full header, dash jitter, katakana へ, fullwidth colon, clipped header with both body lines).
    for hdr, body_lines, btn_lbl in (
        ("通信エラー", ("認証エラーです",), "× タイトルへ"),
        ("通信エラ-", ("エラーコード: 1003",), "× タイトルヘ"),
        ("通信工", ("エラーコード：1003",), "タイトルへ"),
        ("+", ("認証エラーです", "エラーコード:1003"), "× タイトルへ"),
    ):
        vv = View(
            [
                El("dialog", (0.037, 0.7073, 0.9259, 0.199), hdr),
                El("button", (0.3222, 0.875, 0.3556, 0.0625), btn_lbl, "secondary"),
                *[El("text", (0.08, 0.78 + i * 0.03, 0.4, 0.025), line) for i, line in enumerate(body_lines)],
            ],
            ts=10.0,
        )
        assert reset.is_session_auth_error(vv) is True
        assert reset.interruption(vv) is not None

    # Plain `通信工` without auth-error / 1003 body cues must NOT match.
    bare_comm = View(
        [
            El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信工"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "× タイトルへ", "secondary"),
        ],
        ts=11.0,
    )
    assert reset.is_session_auth_error(bare_comm) is False
    assert reset.interruption(bare_comm) is None

    # Strict negative safety: any spend/gacha/purchase/delete/abandon/maintenance cue or extra primary/cancel
    # button disqualifies return-to-title recovery even if auth-error text is also present.
    for blocked in (
        "購入", "消費", "交換", "ガシャ", "ガチャ", "ジュエル", "課金",
        "決定", "削除", "破棄", "リタイア", "ショップ", "AP回復",
        "メンテナンス", "あきらめる", "諦める", "DMMポイント",
    ):
        spoofed = View(list(live_view.elements) + [El("text", (0.1, 0.84, 0.4, 0.025), blocked)], ts=12.0)
        assert reset.is_session_auth_error(spoofed) is False
        assert reset.interruption(spoofed) is None

    with_primary = View(
        list(live_view.elements) + [El("button", (0.55, 0.875, 0.35, 0.06), "実行する", "primary")],
        ts=13.0,
    )
    assert reset.is_session_auth_error(with_primary) is False
    assert reset.interruption(with_primary) is None

    with_cancel = View(
        list(live_view.elements) + [El("button", (0.05, 0.875, 0.25, 0.06), "キャンセル", "secondary")],
        ts=14.0,
    )
    assert reset.is_session_auth_error(with_cancel) is False
    assert reset.interruption(with_cancel) is None

    # Run.close_dialog handles the live snapshot cleanly.
    class _CloseStub:
        def __init__(self):
            self.taps = []

        async def tap(self, el, why, point=None):
            self.taps.append((el.text, why))

    close_stub = _CloseStub()
    assert asyncio.run(actions.Run.close_dialog(close_stub, live_view)) is True
    assert [t[0] for t in close_stub.taps] == ["× タイトルへ"]

    # End-to-end Run.home(): live 1003 modal -> fresh verify -> TAP TO START -> Christmas login bonus -> idle Home.
    live_verify = produce._as_view(dict(live_payload, ts=live_payload["ts"] + 1.0))
    title_1 = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=live_payload["ts"] + 5.0,
    )
    title_2 = View(list(title_1.elements), ts=live_payload["ts"] + 6.0)
    xmas_login_1 = View(
        [
            El("text", (0.25, 0.14, 0.5, 0.04), "クリスマスログインボーナス"),
            El("text", (0.30, 0.20, 0.4, 0.04), "ログインボーナス"),
            El("text", (0.30, 0.55, 0.4, 0.04), "SSR確定ガシャチケット"),
        ],
        ts=live_payload["ts"] + 10.0,
    )
    xmas_login_2 = View(list(xmas_login_1.elements), ts=live_payload["ts"] + 11.0)
    home_view = View(
        [
            El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
            El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
        ],
        ts=live_payload["ts"] + 15.0,
    )

    class _HomeRun:
        home = actions.Run.home
        close_dialog = actions.Run.close_dialog

        def __init__(self, views):
            self.views = list(views)
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            while self.views:
                cand = self.views.pop(0)
                if want(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, why, point=None):
            self.taps.append((el.text, why))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

        async def round_close(self):
            return False

    run = _HomeRun([live_view, live_verify, title_1, title_2, xmas_login_1, xmas_login_2, home_view])
    got = asyncio.run(run.home())
    assert got is home_view
    assert [t[0] for t in run.taps] == ["× タイトルへ", "TAP TO START", "ログインボーナス"]


def test_day_reset_recover_transient_home_fade_in_and_persistent_danger(tmp_path, monkeypatch):
    """A 1-frame partial Home fade-in after `TAP TO START` that transiently trips `guard.classify(view).dangerous`
    (before `プロデュース` and bottom nav finish rendering) settles into a verified non-dangerous `view.is_home`
    with zero taps on the dangerous frame; even an `is_home=True` frame that is still `dangerous=True` waits
    to settle rather than bypassing `guard.classify`; and a persistent dangerous screen (3 consecutive dangerous
    reads, including a dialog-less dangerous overlay over Home) fails closed with `ValueError('unsafe transition')`
    and zero taps."""
    import asyncio
    from gk.agent.scene import El, View

    sleeps = []

    async def _fast_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)

    def _auth_err(ts: float) -> View:
        return View(
            [
                El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信エラー"),
                El("button", (0.3222, 0.875, 0.3556, 0.0625), "× タイトルへ", "secondary"),
                El("text", (0.0778, 0.7844, 0.2389, 0.024), "認証エラーです"),
                El("text", (0.0759, 0.8104, 0.3148, 0.0271), "エラーコード:1003"),
            ],
            ts=ts,
        )

    def _title(ts: float) -> View:
        return View(
            [
                El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
                El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
                El("text", (0.25, 0.75, 0.5, 0.05), "+TAP TO START"),
            ],
            ts=ts,
        )

    # Partial Home fade-in frame: `ショップ` rendered before `プロデュース` and bottom nav.
    partial_home_fade = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("icon", (0.8056, 0.6885, 0.1519, 0.1042), "ショップ"),
        ],
        ts=10.0,
    )
    # Home frame where `is_home` is already True (`プロデュース` + `プレゼント`) while bottom nav hasn't rendered yet.
    partial_home_with_produce = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
            El("icon", (0.8056, 0.6885, 0.1519, 0.1042), "ショップ"),
        ],
        ts=11.0,
    )
    settled_home = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("icon", (0.8333, 0.4167, 0.1407, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
            El("icon", (0.8056, 0.6885, 0.1519, 0.1042), "ショップ"),
            El("text", (0.04, 0.90, 0.14, 0.04), "ホーム"),
            El("text", (0.25, 0.90, 0.12, 0.04), "アイドル"),
            El("text", (0.61, 0.90, 0.15, 0.04), "コンテスト"),
        ],
        ts=12.0,
    )
    guard = produce.ProduceGuard()
    assert guard.classify(partial_home_fade).dangerous is True
    assert partial_home_fade.is_home is False
    assert guard.classify(partial_home_with_produce).dangerous is True
    assert partial_home_with_produce.is_home is True
    assert guard.classify(settled_home).dangerous is False
    assert settled_home.is_home is True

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

    # 1. Transient 1-frame dangerous fade-in followed by settled Home succeeds with zero taps on the dangerous frame.
    st_ok = produce.ProduceState(
        run_id="fade-ok",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_ok = _RunStub([_auth_err(2.0), _title(5.0), _title(6.0), partial_home_fade, settled_home])
    got_ok = asyncio.run(reset.recover(run_ok, tmp_path, st_ok, guard, None, _auth_err(1.0)))
    assert got_ok is settled_home
    assert [t[0] for t in run_ok.taps] == ["× タイトルへ", "+TAP TO START"]
    assert reset._DANGER_RECHECK_SLEEP_S in sleeps

    # 2. Even when `view.is_home` is already True while `guard.classify(view).dangerous` is still True,
    #    recover() does NOT bypass the guard: it waits through the settle loop (zero taps) and returns `settled_home`.
    st_home_settle = produce.ProduceState(
        run_id="fade-home-settle",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_home_settle = _RunStub([_auth_err(2.0), _title(5.0), _title(6.0), partial_home_with_produce, settled_home])
    got_settled = asyncio.run(reset.recover(run_home_settle, tmp_path, st_home_settle, guard, None, _auth_err(1.0)))
    assert got_settled is settled_home
    assert not guard.classify(got_settled).dangerous
    assert [t[0] for t in run_home_settle.taps] == ["× タイトルへ", "+TAP TO START"]

    # 3. Persistent dangerous screen (3 consecutive dangerous reads) still raises `ValueError("unsafe transition")`
    #    with zero taps on the dangerous screen — including a dialog-less dangerous overlay over `is_home=True`.
    def _gacha_spend(ts: float) -> View:
        return View(
            [
                El("dialog", (0.05, 0.20, 0.90, 0.60), "ガシャ購入確認"),
                El("text", (0.15, 0.35, 0.70, 0.05), "有償ジュエルを消費して10回引く"),
                El("button", (0.55, 0.72, 0.30, 0.06), "購入する", "primary"),
            ],
            ts=ts,
        )

    assert guard.classify(_gacha_spend(20.0)).dangerous is True
    st_bad = produce.ProduceState(
        run_id="fade-persistent-danger",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_bad = _RunStub(
        [_auth_err(2.0), _title(5.0), _title(6.0), _gacha_spend(20.0), _gacha_spend(21.5), _gacha_spend(23.0)]
    )
    with pytest.raises(ValueError, match="unsafe transition"):
        asyncio.run(reset.recover(run_bad, tmp_path, st_bad, guard, None, _auth_err(1.0)))
    assert [t[0] for t in run_bad.taps] == ["× タイトルへ", "+TAP TO START"]

    def _home_overlay_spend(ts: float) -> View:
        return View(
            [
                El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
                El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
                El("text", (0.15, 0.35, 0.70, 0.05), "有償ジュエルを消費して10回引く"),
            ],
            ts=ts,
        )

    assert _home_overlay_spend(30.0).is_home is True
    assert guard.classify(_home_overlay_spend(30.0)).dangerous is True
    st_bad_home = produce.ProduceState(
        run_id="fade-persistent-home-overlay",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    run_bad_home = _RunStub(
        [
            _auth_err(2.0),
            _title(5.0),
            _title(6.0),
            _home_overlay_spend(30.0),
            _home_overlay_spend(31.5),
            _home_overlay_spend(33.0),
        ]
    )
    with pytest.raises(ValueError, match="unsafe transition"):
        asyncio.run(reset.recover(run_bad_home, tmp_path, st_bad_home, guard, None, _auth_err(1.0)))
    assert [t[0] for t in run_bad_home.taps] == ["× タイトルへ", "+TAP TO START"]


def test_data_download_prompt_dec26_positive_and_fail_closed():
    """Wave 51D: `データダウンロード` confirmation modal (`決定`) is recognized cleanly on the
    Dec 26 1.54 GB patch scene (with or without a `dialog` frame), while any spend/jewel/delete
    or active-download screen fails closed."""
    from gk.agent.scene import El, View

    guard = produce.ProduceGuard()

    # Exact Dec 26 1.54 GB patch scene structure (/tmp/dec26_contest_scene.json).
    dec26_view = View(
        [
            El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
            El("text", (0.0833, 0.7406, 0.6056, 0.0271), "ゲームデータのダウンロードを行います"),
            El("text", (0.387, 0.7937, 0.2278, 0.0354), "1.54GB"),
        ],
        ts=1798265398.7566853,
    )
    assert guard.classify(dec26_view).dangerous is False
    assert reset.is_data_download_prompt(dec26_view) is True
    ev = reset.step(dec26_view)
    assert ev is not None
    assert ev[0] == "data_download"
    assert ev[1].text == "決定"
    assert guard.check_tap(dec26_view, ev[1].text, "confirm guarded data download")["decision"] == "allow"

    # Also accepted when perception emits a `dialog` bounding box around the same modal.
    dec26_with_dialog = View(
        [El("dialog", (0.037, 0.6667, 0.926, 0.28), "データダウンロード"), *dec26_view.elements],
        ts=1798265399.5,
    )
    assert guard.classify(dec26_with_dialog).dangerous is False
    assert reset.is_data_download_prompt(dec26_with_dialog) is True
    assert reset.step(dec26_with_dialog)[0] == "data_download"
    assert (
        guard.check_tap(
            dec26_with_dialog,
            "決定",
            "confirm guarded data download",
            allow_unknown_dialog=True,
        )["decision"]
        == "allow"
    )

    # Negative fail-closed: any blocked spend/jewel/purchase/delete/gacha/currency token -> False.
    for blocked_word in ("ジュエル", "購入", "削除", "消費", "ガシャ", "ショップ", "AP回復", "課金", "100円", "¥500"):
        bad_view = View(
            [
                El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
                El("text", (0.0833, 0.7406, 0.6056, 0.0271), f"ゲームデータのダウンロードを行います {blocked_word}"),
                El("text", (0.387, 0.7937, 0.2278, 0.0354), "1.54GB"),
                El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
                El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
            ],
            ts=10.0,
        )
        assert reset.is_data_download_prompt(bad_view) is False, f"must reject {blocked_word}"
        assert reset.step(bad_view) is None, f"step() must reject {blocked_word}"

    # Negative: active download screen (`データダウンロード中`) must NOT trigger `決定` tap.
    active_dl_view = View(
        [
            El("text", (0.2, 0.70, 0.6, 0.04), "データダウンロード中"),
            El("text", (0.387, 0.7937, 0.2278, 0.0354), "1.54GB"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
        ],
        ts=11.0,
    )
    assert reset.is_data_download_prompt(active_dl_view) is False
    assert reset.step(active_dl_view) is None

    # Negative: dim `決定` or missing body cue -> False.
    dim_view = View(
        [
            El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
            El("text", (0.0833, 0.7406, 0.6056, 0.0271), "ゲームデータのダウンロードを行います"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "dim"),
        ],
        ts=12.0,
    )
    assert reset.is_data_download_prompt(dim_view) is False

    no_body_view = View(
        [
            El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
        ],
        ts=13.0,
    )
    assert reset.is_data_download_prompt(no_body_view) is False


def test_data_download_recover_waits_past_180s_and_home_invokes_recover(tmp_path, monkeypatch):
    """Wave 51D: `day_reset.recover()` taps `決定`, extends its deadline cleanly across a long
    `データダウンロード中` patch (>180s and >300 polls, capped at 1200s), and lands on Home;
    `Run.home()` routes `データダウンロード` through `day_reset.recover()` without ever tapping
    `×キャンセル` via `close_dialog`."""
    import asyncio
    from gk.agent import actions
    from gk.agent.scene import El, View

    fake_mono = [1000.0]

    async def _advance_sleep(delay):
        fake_mono[0] += float(delay)

    monkeypatch.setattr(reset.asyncio, "sleep", _advance_sleep)
    monkeypatch.setattr(reset.time, "monotonic", lambda: fake_mono[0])

    def _dl_prompt(ts: float, *, with_dialog: bool = False) -> View:
        els = [
            El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
            El("text", (0.0833, 0.7406, 0.6056, 0.0271), "ゲームデータのダウンロードを行います"),
            El("text", (0.387, 0.7937, 0.2278, 0.0354), "1.54GB"),
        ]
        if with_dialog:
            els.insert(0, El("dialog", (0.037, 0.6667, 0.926, 0.28), "データダウンロード"))
        return View(els, ts=ts)

    def _downloading(ts: float, pct: int) -> View:
        return View(
            [
                El("text", (0.25, 0.82, 0.5, 0.04), f"データダウンロード中 {pct}%"),
            ],
            ts=ts,
        )

    home_view = View(
        [
            El("icon", (0.8315, 0.326, 0.1426, 0.0771), "プレゼント"),
            El("icon", (0.8333, 0.4167, 0.1407, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
        ],
        ts=5000.0,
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

    # 1. Long download: 320 `データダウンロード中` frames * 2.0 s = 640 s (> 180 s default deadline
    #    and > 300 iterations, < 1200 s safety cap) -> succeeds and returns Home.
    dl_frames = [_downloading(10.0 + i, min(99, i // 3)) for i in range(320)]
    run_long = _RunStub([_dl_prompt(2.0), *dl_frames, home_view])
    st_long = produce.ProduceState(
        run_id="dl-long",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
    )
    got = asyncio.run(reset.recover(run_long, tmp_path, st_long, produce.ProduceGuard(), None, _dl_prompt(1.0)))
    assert got is home_view
    assert [t[0] for t in run_long.taps] == ["決定"]
    assert fake_mono[0] - 1000.0 > 600.0

    # 2. Safety cap: stalled download exceeding 1200 s fails closed instead of hanging forever.
    fake_mono[0] = 2000.0
    stalled_frames = [_downloading(10.0 + i, 50) for i in range(700)]
    run_stall = _RunStub([_dl_prompt(2.0), *stalled_frames])
    with pytest.raises(ValueError, match="daily transition unresolved"):
        asyncio.run(reset.recover(run_stall, tmp_path, st_long, produce.ProduceGuard(), None, _dl_prompt(1.0)))
    assert [t[0] for t in run_stall.taps] == ["決定"]
    assert fake_mono[0] - 2000.0 >= reset._DOWNLOAD_MAX_CAP_S

    # 3. `Run.home()` with `dialog` present on `データダウンロード` invokes `day_reset.recover()`
    #    and taps `決定` (NEVER `×キャンセル` via `close_dialog`).
    fake_mono[0] = 3000.0

    class _HomeRun:
        home = actions.Run.home
        close_dialog = actions.Run.close_dialog

        def __init__(self, views):
            self.views = list(views)
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            while self.views:
                cand = self.views.pop(0)
                if want(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, why, point=None):
            self.taps.append((el.text, why))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

        async def round_close(self):
            return False

    home_run = _HomeRun(
        [
            _dl_prompt(1.0, with_dialog=True),
            _dl_prompt(2.0, with_dialog=True),
            _downloading(5.0, 25),
            _downloading(7.0, 80),
            home_view,
        ]
    )
    got_home = asyncio.run(home_run.home())
    assert got_home is home_view
    assert [t[0] for t in home_run.taps] == ["決定"]


def test_stylized_campaign_login_bonus_wave57g_positive_and_fail_closed(tmp_path, monkeypatch):
    """Wave 57G: Stylized campaign login bonus with garbled `ログインボーナス` (`ロブインポケス`)
    and `dim` `開催期間:YYYY/MM/DD...まで` pill is recognized via anchor-derived structural cues
    (zero hardcoded campaign names or coordinates), recovers across OCR jitter to `プロデュース中`,
    and strictly rejects gacha/shop/news/spend/dialog/button screens that also have `開催期間`."""
    import asyncio
    from copy import deepcopy
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)

    def _run16_campaign_login(ts: float = 10.0, *, header_text: str = "ロブインポケス", ribbon: str | None = "TVCM放映記念") -> View:
        els = [
            El("button", (0.1722, 0.1667, 0.6556, 0.0271), "開催期間:2027/02/0110:59まで", "dim"),
            El("icon", (0.5259, 0.6885, 0.1593, 0.0885), "100,000"),
            El("icon", (0.4426, 0.7917, 0.15, 0.0979), "50,000"),
            El("text", (0.1519, 0.0833, 0.6852, 0.0583), header_text),
            El("text", (0.4759, 0.5427, 0.1148, 0.0271), "3,000"),
            El("text", (0.3815, 0.5938, 0.2389, 0.024), "レッスンノート"),
            El("text", (0.2815, 0.8646, 0.1148, 0.025), "2,000"),
            El("text", (0.8444, 0.8531, 0.0481, 0.0281), "-"),
            El("text", (0.2963, 0.9125, 0.0574, 0.0333), "■"),
            El("badge", (0.313, 0.0344, 0.0315, 0.0187), ""),
        ]
        if ribbon is not None:
            els.append(El("text", (0.3556, 0.0354, 0.2833, 0.0417), ribbon, badge=True))
        return View(els, ts=ts)

    guard = produce.ProduceGuard()

    # Positive: exact Run #16 scene + arbitrary/missing campaign ribbon + fuzzy OCR variants.
    for hdr, rib in (
        ("ロブインポケス", "TVCM放映記念"),
        ("ロブインポケス", "新シーズン記念"),
        ("ロブインポケス", None),
        ("ログインボーナス", "記念キャンペーン"),
        ("ロクインボーナス", None),
        ("ログインポナス", None),
    ):
        v = _run16_campaign_login(10.0, header_text=hdr, ribbon=rib)
        assert not guard.classify(v).dangerous
        ev = reset.step(v)
        assert ev is not None and ev[0] == "login"
        assert ev[1].text == hdr
        assert ev[1].kind == "text"
        assert guard.check_tap(v, ev[1].text, "return from daily reset to Produce")["decision"] == "allow"

    # Positive: `開催期間` emitted as `text` (no buttons) with start~end range also works.
    text_period_v = View(
        [
            El("text", (0.15, 0.08, 0.68, 0.06), "ロブインポケス"),
            El("text", (0.17, 0.17, 0.66, 0.03), "開催期間:2027/01/01 11:00〜2027/02/01 10:59まで"),
            El("text", (0.45, 0.54, 0.12, 0.03), "3,000"),
        ],
        ts=11.0,
    )
    ev_tp = reset.step(text_period_v)
    assert ev_tp is not None and ev_tp[0] == "login" and ev_tp[1].text == "ロブインポケス"

    # Negative: missing `開催期間` banner, missing header, wrong header, header below period, or missing reward qty.
    no_period = _run16_campaign_login(12.0)
    no_period.elements = [e for e in no_period.elements if "開催期間" not in e.text]
    assert reset.step(no_period) is None

    for unrelated_hdr in ("イベント開催", "プラチナガシャ", "キャンペーン", "期間限定ミッション", "特別パック", "お知らせ"):
        wrong_hdr = _run16_campaign_login(12.5, header_text=unrelated_hdr)
        assert reset.step(wrong_hdr) is None

    header_below_period = View(
        [
            El("button", (0.17, 0.08, 0.66, 0.03), "開催期間:2027/02/0110:59まで", "dim"),
            El("text", (0.15, 0.25, 0.68, 0.06), "ロブインポケス"),
            El("text", (0.45, 0.54, 0.12, 0.03), "3,000"),
        ],
        ts=13.0,
    )
    assert reset.step(header_below_period) is None

    no_reward_qty = View(
        [
            El("text", (0.15, 0.08, 0.68, 0.06), "ロブインポケス"),
            El("button", (0.17, 0.17, 0.66, 0.03), "開催期間:2027/02/0110:59まで", "dim"),
            El("text", (0.38, 0.59, 0.24, 0.03), "レッスンノート"),
        ],
        ts=13.5,
    )
    assert reset.step(no_reward_qty) is None

    # Negative: gacha/shop/news/spend/announcement/modal cues with `開催期間:...まで` are strictly rejected
    # even if a spoofed screen also contains `ロブインポケス` and numeric quantities.
    for blocked in (
        "ガシャ", "ガチャ", "ショップ", "購入", "消費", "交換", "ジュエル", "課金",
        "お知らせ", "詳細", "規約", "データ連携", "タイトル", "メンテナンス",
        "リタイア", "削除", "破棄", "決定", "AP回復", "引く", "DMMポイント", "100円", "¥500",
    ):
        spoofed = _run16_campaign_login(14.0)
        spoofed.elements.append(El("text", (0.2, 0.4, 0.6, 0.04), blocked))
        assert reset.step(spoofed) is None, f"must reject blocked cue {blocked!r}"

    # Negative: open `dialog` or any interactive button (`閉じる`, `決定`, `キャンセル`, `はい`, `いいえ`,
    # `詳細`, `購入`, `タイトルへ`, or non-dim `開催期間`) is strictly rejected.
    with_dialog = _run16_campaign_login(15.0)
    with_dialog.elements.insert(0, El("dialog", (0.05, 0.2, 0.9, 0.6), "確認"))
    assert reset.step(with_dialog) is None

    for btn_label, btn_state in (
        ("決定", "primary"),
        ("キャンセル", "secondary"),
        ("はい", "primary"),
        ("いいえ", "secondary"),
        ("詳細", "secondary"),
        ("購入", "primary"),
        ("交換", "primary"),
        ("タイトルへ", "secondary"),
        ("開催期間:2027/02/0110:59まで", "secondary"),
    ):
        with_btn = _run16_campaign_login(15.5)
        if btn_label.startswith("開催期間"):
            with_btn.elements = [e for e in with_btn.elements if "開催期間" not in e.text]
        with_btn.elements.append(El("button", (0.3, 0.85, 0.4, 0.06), btn_label, btn_state))
        assert reset.step(with_btn) is None, f"must reject interactive button {btn_label!r} ({btn_state})"

    # Note: a screen with `閉じる` button + `開催期間` is handled only by `notice_close` (never `login`).
    with_close = _run16_campaign_login(16.0)
    with_close.elements.append(El("button", (0.3, 0.85, 0.4, 0.06), "閉じる", "secondary"))
    close_ev = reset.step(with_close)
    assert close_ev is None or close_ev[0] == "notice_close"

    # End-to-end `day_reset.recover()`: `日付変更` -> `TAP TO START` -> stylized campaign login bonus
    # (with frame-to-frame OCR jitter `ロブインポケス` -> `ロクインポケス`) -> Home `プロデュース中 11週目`.
    reset_v = View(
        [
            El("dialog", (0.037, 0.7365, 0.9278, 0.1708), "+"),
            El("button", (0.037, 0.7365, 0.7667, 0.049), "日付変更", "dim"),
            El("button", (0.037, 0.7906, 0.9278, 0.1167), "日付が変わりました。", "secondary"),
            El("button", (0.3241, 0.876, 0.3537, 0.0625), "× タイトルへ", "secondary"),
        ],
        ts=1.0,
    )
    title_v = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=4.0,
    )
    reopen_v = View(
        [El("button", (0.2407, 0.7375, 0.3889, 0.1104), "プロデュース中 11週目", "secondary")],
        ts=12.0,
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
            self.taps.append((el.text, reason, el.centre))

    st = produce.ProduceState(
        run_id="wave57g-recover",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    run = _RunStub(
        [
            deepcopy(reset_v).__class__(list(reset_v.elements), ts=2.0),
            title_v,
            View(list(title_v.elements), ts=5.0),
            _run16_campaign_login(7.0, header_text="ロブインポケス"),
            _run16_campaign_login(8.0, header_text="ロクインポケス"),
            reopen_v,
        ]
    )
    got = asyncio.run(reset.recover(run, tmp_path, st, guard, None, reset_v))
    assert got is reopen_v
    assert [t[0] for t in run.taps] == ["× タイトルへ", "TAP TO START", "ロクインポケス"]

    # Direct parked resume (`can_resume_entry` + `recover` starting on the stylized login bonus screen).
    runs_dir = tmp_path / "produce" / "runs"
    runs_dir.mkdir(parents=True)
    source = "20261226-202213-初-legend-葛城リーリヤ_Agitato_"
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
                "week": 11,
                "total_weeks": 18,
                "stamina": 34,
                "max_stamina": 45,
                "p_points": 70,
                "stats": {"vo": 333, "da": 984, "vi": 1061},
                "deck": ["ステップの基本"],
                "items": ["天性の才能"],
                "drinks": ["初星ホエイプロテイン"],
                "campaign_origin": "origin-run16",
                "started_at": 100.0,
                "updated_at": 200.0,
                "history": [{"screen": "unknown", "week": 11}],
            },
            ensure_ascii=False,
        )
    )
    parked = _run16_campaign_login(20.0, header_text="ロブインポケス")
    assert reset.can_resume_entry(tmp_path, source, parked) is True
    st_parked = produce.ProduceState(
        run_id="wave57g-parked",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
    )
    reopen_v2 = View(list(reopen_v.elements), ts=25.0)
    run_parked = _RunStub([_run16_campaign_login(21.0, header_text="ロブインポケス"), reopen_v2])
    got_parked = asyncio.run(reset.recover(run_parked, tmp_path, st_parked, guard, source, parked))
    assert got_parked is reopen_v2
    assert [t[0] for t in run_parked.taps] == ["ロブインポケス"]


def test_dec27_data_update_redirect_and_parked_title_recovery(tmp_path, monkeypatch):
    """Wave 58C: `データ更新` / season-reset `× タイトルヘ` modals and parked Title Screens where
    OCR omits `TAP TO START` (`/tmp/dec27_contest_scene.json`) are recognized via anchor-derived
    elements with `ProduceGuard.check_tap == 'allow'`, recover cleanly via `day_reset.recover()`
    and `Run.home()`, and strictly fail closed on maintenance/spend/dialog screens."""
    import asyncio
    from types import SimpleNamespace
    from gk.agent import actions
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)

    def _dec27_title(ts: float = 1798330781.777629) -> View:
        """Exact OCR elements from `/tmp/dec27_contest_scene.json` (no `TAP TO START` read)."""
        return View(
            [
                El("icon", (0.8389, 0.8948, 0.1074, 0.0823), "メ二ュ"),
                El("text", (0.0389, 0.0219, 0.1389, 0.0208), "Ver.3.7.1"),
                El("text", (0.8167, 0.0281, 0.1241, 0.0219), "BANDAI"),
                El("text", (0.037, 0.0479, 0.4222, 0.024), "プロデューサーID:タップで表示"),
                El("text", (0.6741, 0.0521, 0.0907, 0.0208), "CRIWARE"),
                El("text", (0.8185, 0.0427, 0.1241, 0.0208), "NAMCO"),
                El("text", (0.0407, 0.0792, 0.1778, 0.0323), "データ連携"),
                El("text", (0.0574, 0.4562, 0.8148, 0.1167), "学国学化ルマスタ"),
                El("text", (0.3574, 0.5552, 0.2907, 0.0167), "THE IDOLM@STER"),
                El("text", (0.0444, 0.9417, 0.7259, 0.0167), 'THE IDOLM@STER"& ©Bandai Namco Entertainment Inc.'),
                El("text", (0.0426, 0.9646, 0.3574, 0.0177), "Developed by QualiArts Inc."),
                El("icon", (0.863, 0.9062, 0.0704, 0.0396), "menu"),
            ],
            ts=ts,
        )

    guard = produce.ProduceGuard()
    title_v = _dec27_title()
    assert reset.is_title(title_v) is True
    assert reset.can_resume_entry(tmp_path, "dummy-source", title_v) is True
    ev = reset.step(title_v)
    assert ev is not None and ev[0] == "title"
    assert ev[1].text == "THE IDOLM@STER"
    assert 0.35 < ev[1].centre[0] < 0.65 and 0.40 < ev[1].centre[1] < 0.70
    assert guard.classify(title_v).dangerous is False
    assert guard.check_tap(title_v, ev[1].text, "return from interruption to Home")["decision"] == "allow"

    # Positive: `データ更新` / season-reset `× タイトルヘ` modals recognized by `is_return_to_title_dialog`.
    for hdr, body, btn_text in (
        ("データ更新", "データが更新されました。タイトルへ戻ります。", "× タイトルヘ"),
        ("デタ更新", "新しいデータがあります。タイトルへ戻ります。", "× タイトルへ"),
        ("確認", "シーズンが切り替わりました。タイトルに戻ります。", "タイトルヘ"),
    ):
        modal = View(
            [
                El("dialog", (0.04, 0.70, 0.92, 0.22), hdr),
                El("text", (0.08, 0.78, 0.80, 0.04), body),
                El("button", (0.32, 0.875, 0.36, 0.06), btn_text, "secondary"),
            ],
            ts=2.0,
        )
        assert reset.is_data_update_redirect(modal) is True
        assert reset.is_return_to_title_dialog(modal) is True
        m_ev = reset.step(modal)
        assert m_ev is not None and m_ev[0] == "reset" and m_ev[1].text == btn_text
        assert guard.check_tap(modal, btn_text, "return from interruption to Home")["decision"] == "allow"

    # Negative fail-closed: maintenance, spend/jewel/gacha/delete, other-device login, or extra primary/cancel.
    for bad_text in (
        "メンテナンス中です。タイトルへ戻ります。",
        "ジュエルを消費してデータ更新します。タイトルへ戻ります。",
        "購入確認 データ更新 タイトルへ戻ります。",
        "別の端末でログインされました。タイトルへ戻ります。",
    ):
        bad_modal = View(
            [
                El("dialog", (0.04, 0.70, 0.92, 0.22), "データ更新"),
                El("text", (0.08, 0.78, 0.80, 0.04), bad_text),
                El("button", (0.32, 0.875, 0.36, 0.06), "× タイトルヘ", "secondary"),
            ],
            ts=3.0,
        )
        assert reset.is_data_update_redirect(bad_modal) is False
        assert reset.is_return_to_title_dialog(bad_modal) is False
        assert reset.interruption(bad_modal) is None

    # Negative fail-closed on Title Screen fallback: open dialog, button, maintenance, loading, or spend cue.
    title_with_dialog = View([El("dialog", (0.05, 0.30, 0.90, 0.40), "お知らせ"), *title_v.elements], ts=4.0)
    assert reset.step(title_with_dialog) is None
    title_with_btn = View([*title_v.elements, El("button", (0.30, 0.70, 0.40, 0.06), "購入", "primary")], ts=4.5)
    assert reset.step(title_with_btn) is None
    title_maint = View([*title_v.elements, El("text", (0.20, 0.30, 0.60, 0.04), "メンテナンス中")], ts=5.0)
    assert reset.step(title_maint) is None
    title_downloading = View([*title_v.elements, El("text", (0.20, 0.80, 0.60, 0.04), "データダウンロード中")], ts=5.5)
    assert reset.step(title_downloading) is None

    # End-to-end `Run.home()` starting directly on parked `/tmp/dec27_contest_scene.json` -> `データダウンロード`
    # -> Home recovers cleanly through `day_reset.recover()`.
    dl_prompt = View(
        [
            El("button", (0.037, 0.6667, 0.7667, 0.049), "データダウンロード", "dim"),
            El("button", (0.1259, 0.875, 0.3556, 0.0625), "×キャンセル", "secondary"),
            El("button", (0.5222, 0.8771, 0.35, 0.0583), "決定", "primary"),
            El("text", (0.0833, 0.7406, 0.6056, 0.0271), "ゲームデータのダウンロードを行います"),
            El("text", (0.387, 0.7937, 0.2278, 0.0354), "42.5MB"),
        ],
        ts=1798330790.0,
    )
    home_view = View(
        [
            El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
            El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
        ],
        ts=1798330800.0,
    )

    class _HomeRun:
        home = actions.Run.home
        close_dialog = actions.Run.close_dialog

        def __init__(self, views):
            self.views = list(views)
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0

        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            while self.views:
                cand = self.views.pop(0)
                if want(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, why, point=None):
            self.taps.append((el.text, why, el.centre))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

        async def round_close(self):
            return False

    run = _HomeRun(
        [
            _dec27_title(10.0),
            _dec27_title(11.0),
            dl_prompt,
            View(list(dl_prompt.elements), ts=dl_prompt.ts + 1.0),
            home_view,
        ]
    )
    got = asyncio.run(run.home())
    assert got is home_view
    assert [t[0] for t in run.taps] == ["THE IDOLM@STER", "決定"]

    # Direct `day_reset.recover(..., source=None, view=_dec27_title)` also succeeds.
    run_direct = _HomeRun([_dec27_title(11.0), home_view])
    got_direct = asyncio.run(
        reset.recover(run_direct, None, SimpleNamespace(dry_run=False), guard, None, _dec27_title(10.0))
    )
    assert got_direct is home_view
    assert [t[0] for t in run_direct.taps] == ["THE IDOLM@STER"]


def test_wave60b_comm_error_no_prolonged_mark_home_and_inventory_recovery(monkeypatch):
    """Wave 60B: `通信エラ` (missing trailing `ー`) token-expiry modal (`/tmp/inv_comm_err_scene.json`)
    reuses `_COMM_ERROR_HEADER_RE` in `day_reset.interruption()` and recovers cleanly through the
    shared `day_reset.is_title_redirect()` / `day_reset.recover_to_home()` helper in both
    `Run.home()` and `inventory.Scraper.go_home()`, while failing closed on maintenance, spend,
    primary-button, cancel-button, and unknown `通信エラ` modals."""
    import asyncio
    from types import SimpleNamespace
    from gk.agent import actions, contest, inventory
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(actions.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(inventory.asyncio, "sleep", _fast_sleep)

    def _inv_comm_err(ts: float = 1798369715.41, *, btn_state: str = "secondary") -> View:
        """Exact OCR elements from `/tmp/inv_comm_err_scene.json` (`通信エラ`, no trailing `ー`)."""
        return View(
            [
                El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信エラ"),
                El("button", (0.037, 0.7073, 0.7667, 0.049), "通信エラ", "secondary"),
                El("button", (0.3222, 0.875, 0.3556, 0.0625), "X タイトルヘ", btn_state),
                El("text", (0.0407, 0.2687, 0.0759, 0.0437), "R"),
                El("text", (0.0741, 0.7792, 0.463, 0.0302), "別の端末でログインされたか、"),
                El("text", (0.5352, 0.7802, 0.3815, 0.0271), "アクセストークンの有効"),
                El("text", (0.0759, 0.8104, 0.2981, 0.025), "期限が切れたため、"),
                El("text", (0.3704, 0.8073, 0.3315, 0.0302), "タイトルへ戻ります。"),
            ],
            ts=ts,
        )

    guard = produce.ProduceGuard()
    comm_v = _inv_comm_err()
    btn = reset.interruption(comm_v)
    assert btn is not None and btn.text == "X タイトルヘ"
    assert reset.is_return_to_title_dialog(comm_v) is True
    assert reset.is_title_redirect(comm_v) is True
    assert contest._is_title_redirect is reset.is_title_redirect
    assert guard.classify(comm_v).dangerous is False
    assert guard.check_tap(comm_v, btn.text, "return from interruption to Home")["decision"] == "allow"

    # Negative fail-closed cases on `通信エラ` (no trailing `ー`):
    # 1. Primary `X タイトルヘ` button or extra primary / cancel button.
    assert reset.interruption(_inv_comm_err(btn_state="primary")) is None
    with_extra_primary = _inv_comm_err()
    with_extra_primary.elements.append(El("button", (0.68, 0.875, 0.25, 0.06), "OK", "primary"))
    assert reset.interruption(with_extra_primary) is None
    for cancel_lbl in ("キャンセル", "いいえ"):
        with_cancel = _inv_comm_err()
        with_cancel.elements.append(El("button", (0.10, 0.875, 0.22, 0.06), cancel_lbl, "secondary"))
        assert reset.interruption(with_cancel) is None

    # 2. Maintenance and spend/billing/destructive cues.
    for blocked in ("メンテナンス", "購入", "消費", "ジュエル", "ガシャ", "課金", "削除", "DMMポイント", "¥500"):
        bad = _inv_comm_err()
        bad.elements.append(El("text", (0.10, 0.74, 0.80, 0.03), blocked))
        assert reset.interruption(bad) is None, f"must reject {blocked!r}"
        assert reset.is_title_redirect(bad) is False

    # 3. Unknown `通信エラ` without token-expiry or timeout body.
    unknown_comm = View(
        [
            El("dialog", (0.037, 0.7073, 0.9259, 0.199), "通信エラ"),
            El("text", (0.08, 0.78, 0.80, 0.04), "サーバーに接続できませんでした。タイトルへ戻ります。"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "X タイトルヘ", "secondary"),
        ],
        ts=2.0,
    )
    assert reset.interruption(unknown_comm) is None
    assert reset.is_title_redirect(unknown_comm) is False

    title_v = View(
        [
            El("text", (0.1, 0.9, 0.3, 0.03), "VER.3.7.1"),
            El("text", (0.1, 0.94, 0.5, 0.03), "BANDAI NAMCO"),
            El("text", (0.25, 0.75, 0.5, 0.05), "TAP TO START"),
        ],
        ts=10.0,
    )
    login_v = View(
        [
            El("text", (0.2, 0.12, 0.6, 0.05), "LOGIN BONUS"),
            El("text", (0.2, 0.18, 0.6, 0.05), "ログインボーナス"),
        ],
        ts=15.0,
    )
    notice_v = View(
        [
            El("dialog", (0.05, 0.2, 0.9, 0.6), "お知らせ"),
            El("text", (0.1, 0.25, 0.8, 0.05), "お知らせ キャンペーン開催中"),
            El("button", (0.3, 0.82, 0.4, 0.06), "閉じる", "secondary"),
        ],
        ts=18.0,
    )
    home_v = View(
        [
            El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
            El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース", "secondary"),
        ],
        ts=22.0,
    )

    class _HomeRun:
        home = actions.Run.home
        close_dialog = actions.Run.close_dialog

        def __init__(self, views):
            self.views = list(views)
            self.taps = []
            self.steps = []
            self.tapped_at = 0.0
            self.service = SimpleNamespace(scene_raw={})

        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            while self.views:
                cand = self.views.pop(0)
                if want(cand):
                    return cand
            raise actions.Failed(f"no scene left for {what}")

        async def tap(self, el, why, point=None):
            self.taps.append((el.text, why, el.centre))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

        async def round_close(self):
            return False

    # End-to-end `Run.home()` recovery: `通信エラ` -> `TAP TO START` -> login bonus -> notice -> Home.
    run_home = _HomeRun(
        [
            _inv_comm_err(1.0),
            _inv_comm_err(2.0),
            title_v,
            View(list(title_v.elements), ts=11.0),
            login_v,
            View(list(login_v.elements), ts=16.0),
            notice_v,
            View(list(notice_v.elements), ts=19.0),
            home_v,
        ]
    )
    got_home = asyncio.run(run_home.home())
    assert got_home is home_v
    assert [t[0] for t in run_home.taps] == ["X タイトルヘ", "TAP TO START", "ログインボーナス", "閉じる"]

    # End-to-end `inventory.Scraper.go_home()` recovery on the exact `通信エラ` dialog.
    run_inv = _HomeRun(
        [
            _inv_comm_err(1.0),
            _inv_comm_err(2.0),
            title_v,
            View(list(title_v.elements), ts=11.0),
            home_v,
        ]
    )
    scraper = inventory.Scraper(run_inv)
    asyncio.run(scraper.go_home())
    assert [t[0] for t in run_inv.taps] == ["X タイトルヘ", "TAP TO START"]

    # Fail-closed `Run.home()` on `メンテナンス` `通信エラ` modal: zero taps, raises Failed.
    maint_comm = _inv_comm_err(1.0)
    maint_comm.elements.append(El("text", (0.10, 0.74, 0.80, 0.03), "メンテナンス中"))
    run_maint = _HomeRun([maint_comm])
    with pytest.raises(actions.Failed):
        asyncio.run(run_maint.home())
    assert run_maint.taps == []


@pytest.mark.parametrize("label", ["×タイトルへ", "× タイトルへ", "×タイトルヘ", "タイトルへ"])
def test_day_reset_interruption_accepts_recovered_secondary_title_pill(label):
    from gk.agent.scene import El, View

    base_elements = [
        El("dialog", (0.037, 0.7354, 0.9259, 0.1708), "日付変更"),
        El("button", (0.037, 0.7354, 0.7667, 0.049), "日付変更", "dim"),
        El("button", (0.037, 0.7896, 0.9259, 0.1167), "日付が変わりました。", "secondary"),
    ]
    # Without the recovered pill, interruption() fails closed.
    assert reset.interruption(View(list(base_elements), ts=1.0)) is None

    # With the recovered white secondary pill, interruption() selects it and ProduceGuard allows tapping it.
    v = View(base_elements + [El("button", (0.3222, 0.875, 0.3556, 0.0625), label, "secondary")], ts=2.0)
    btn = reset.interruption(v)
    assert btn is not None and btn.text == label and btn.state == "secondary"
    assert produce.ProduceGuard().check_tap(v, btn.text, "daily reset return to title")["decision"] == "allow"


def test_wave70i_wednesday_gacha_ticket_login_bonus_recovery_and_fail_closed(tmp_path, monkeypatch):
    """Wave 70I: exact Run #28 `seq: 34776` 「学マ水曜日」(毎週水曜日は学マスの日 + 学マ水曜日ガシャチケット)
    free login-bonus banner is safely recognized and dismissed via its OCR-anchored header in both
    `day_reset.recover` and `produce_play(resume_campaign=...)`, while tapping the ticket text itself
    and any gacha/spend/purchase/nav/button/dialog screen remain strictly blocked."""
    import asyncio
    from gk.agent import produce_guard
    from gk.agent.scene import El, View

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(reset.asyncio, "sleep", _fast_sleep)
    monkeypatch.setattr(reset, "_POLL_SLEEP_S", 0.0)
    monkeypatch.setattr(produce.asyncio, "sleep", _fast_sleep)

    def _wed_ticket_view(ts: float = 1.0, *, header: str = "每週水曜日は学マスの日", ticket: str = "学マ水曜日ガシャチケット") -> View:
        return View(
            [
                El("text", (0.1407, 0.0292, 0.4352, 0.1375), "学冰"),
                El("text", (0.5019, 0.0771, 0.3463, 0.0896), "曜日"),
                El("text", (0.5667, 0.0708, 0.2444, 0.0208), header),
                El("text", (0.2352, 0.1677, 0.5315, 0.024), "開催期間:2027/01/0604:59まで"),
                El("text", (0.2963, 0.5938, 0.3926, 0.024), ticket),
            ],
            ts=ts,
        )

    guard = produce.ProduceGuard()
    for header, ticket in (
        ("每週水曜日は学マスの日", "学マ水曜日ガシャチケット"),
        ("毎週水曜日は学マスの日", "学マ水曜日ガチャチケット"),
        ("毎週水曜日は学マスの日", "学マ水曜日 ガシャ チケット"),
    ):
        v = _wed_ticket_view(1.0, header=header, ticket=ticket)
        assert not guard.classify(v).dangerous
        ev = reset.step(v)
        assert ev is not None and ev[0] == "login" and ev[1].text == header
        assert guard.check_tap(v, ev[1].text, "return from daily reset to Produce")["decision"] == "allow"
        # Tapping any gacha-labeled element itself remains strictly blocked by Rust forbidden-label check.
        with pytest.raises(produce_guard.GuardBlocked) as exc_info:
            guard.check_tap(v, ticket, "should never tap ticket label")
        assert exc_info.value.category == "gacha"

    # Missing required anchor (`毎週水曜日は学マスの日` or `開催期間`) fails closed.
    base_v = _wed_ticket_view(2.0)
    no_header = View([e for e in base_v.elements if "学マスの日" not in e.text], ts=2.1)
    assert reset.step(no_header) is None
    assert guard.classify(no_header).dangerous

    no_period = View([e for e in base_v.elements if "開催期間" not in e.text], ts=2.2)
    assert reset.step(no_period) is None
    assert guard.classify(no_period).dangerous

    # Fail-closed negative checks: real gacha / spend / purchase / nav cues stay strictly blocked.
    for blocked_word in (
        "10回引く",
        "1回引く",
        "ジュエル消費",
        "購入する",
        "ガシャへ",
        "プラチナガシャ",
        "ピックアップガシャ",
        "提供割合",
        "ガシャ詳細",
        "交換",
        "チケット消費",
        "120円",
        "ショップ",
        "決定",
        "有償ジュエル",
    ):
        spoofed = View(list(base_v.elements) + [El("text", (0.25, 0.78, 0.50, 0.04), blocked_word)], ts=3.0)
        assert reset.step(spoofed) is None
        assert guard.classify(spoofed).dangerous

    for btn_label in ("閉じる", "ガシャへ", "10回引く", "購入する", "OK"):
        with_btn = View(list(base_v.elements) + [El("button", (0.30, 0.84, 0.40, 0.06), btn_label, "secondary")], ts=3.5)
        assert reset.step(with_btn) is None
        assert guard.classify(with_btn).dangerous

    with_dialog = View(list(base_v.elements) + [El("dialog", (0.05, 0.20, 0.90, 0.60), "確認")], ts=3.6)
    assert reset.step(with_dialog) is None
    assert guard.classify(with_dialog).dangerous

    # End-to-end isolated `produce_play(resume_campaign=...)` parked directly on the Wednesday gacha-ticket banner:
    # dismisses banner via `毎週水曜日は学マスの日`, lands on Home `プロデュース中 12週目`, opens `プロデュース再開`,
    # taps `再開する`, and reaches Week 12 `week_schedule` cleanly.
    from gk.config import CONFIG

    root = tmp_path / "wave70i_resume"
    seg_id = "20261229-201207-初-legend-葛城リーリヤ_Agitato_"
    runs = root / "produce" / "runs"
    runs.mkdir(parents=True)
    if (CONFIG.data / "master").is_dir():
        (root / "master").symlink_to(CONFIG.data / "master")
    seg_doc = {
        "run_id": seg_id,
        "scenario": "初",
        "difficulty": "legend",
        "idol": "葛城リーリヤ【Agitato】",
        "plan": "センス",
        "known_plan": "センス",
        "dry_run": False,
        "status": "stopped",
        "started_at": 100.0,
        "updated_at": 150.0,
        "week": 11,
        "total_weeks": 18,
        "midterm_week": 10,
        "stamina": 24,
        "max_stamina": 30,
        "p_points": 0,
        "stats": {"vo": 770, "da": 395, "vi": 1022},
        "deck": ["パフォーマンスの基本"],
        "items": [],
        "drinks": [],
        "post_produce": False,
        "memory_generated": False,
        "campaign_origin": seg_id,
        "campaign_parent": None,
        "campaign_sources": [],
        "history": [
            {
                "ts": 149.0,
                "step": 1,
                "screen": "unknown",
                "week": 11,
                "planned_tap": None,
                "reason": "return-to-title recovery failed: unsafe transition",
            }
        ],
    }
    (runs / f"{seg_id}.json").write_text(json.dumps(seg_doc, ensure_ascii=False))
    assert reset.can_resume_entry(root, seg_id, _wed_ticket_view(1.0)) is True

    home_reopen = View(
        [
            El("icon", (0.8296, 0.3271, 0.1426, 0.0729), "プレゼント"),
            El("icon", (0.8389, 0.4146, 0.1333, 0.0792), "ミッション"),
            El("button", (0.2519, 0.7406, 0.4963, 0.1031), "プロデュース中 12週目", "secondary"),
        ],
        ts=10.0,
    )
    reopen_modal = View(
        [
            El("dialog", (0.04, 0.30, 0.92, 0.40), "プロデュース再開"),
            El("text", (0.12, 0.40, 0.76, 0.04), "中断しているプロデュースを再開しますか？"),
            El("button", (0.10, 0.62, 0.36, 0.06), "キャンセル", "secondary"),
            El("button", (0.54, 0.62, 0.36, 0.06), "再開する", "primary"),
        ],
        ts=12.0,
    )
    w12_schedule = View(
        [
            El("text", (0.05, 0.03, 0.25, 0.04), "12/18週目"),
            El("text", (0.10, 0.08, 0.20, 0.03), "30/30"),
            El("button", (0.83, 0.62, 0.11, 0.08), "休む", "secondary"),
        ],
        ts=15.0,
    )

    class _ResumeStub:
        def __init__(self, views, *, args):
            self.views = list(views)
            self.taps = []
            self.args = dict(args)
            self.steps = []

        async def scene(self, pred=None, what="", timeout=15):
            while self.views:
                cand = self.views.pop(0)
                if pred is None or pred(cand):
                    return cand
            raise AssertionError(f"no scene left for {what}")

        async def tap(self, el, reason, point=None):
            self.taps.append((el.text, reason))

        async def step(self, msg, status="ok"):
            self.steps.append((msg, status))

    monkeypatch.setenv("GK_DATA", str(root))
    stub = _ResumeStub(
        [
            _wed_ticket_view(1.0, header="每週水曜日は学マスの日"),
            _wed_ticket_view(2.0, header="毎週水曜日は学マスの日"),
            home_reopen,
            reopen_modal,
            w12_schedule,
        ],
        args={
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【Agitato】",
            "plan": "センス",
            "resume_campaign": seg_id,
            "dry_run": "0",
            "max_steps": "2",
        },
    )
    res = asyncio.run(produce.produce_play(stub))
    assert "stopped safely" not in res
    assert [t[0] for t in stub.taps] == ["毎週水曜日は学マスの日", "プロデュース中 12週目", "再開する"]


@pytest.fixture
def news_modal():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from gk.agent import actions
    from gk.agent.scene import El, View

    run = object.__new__(actions.Run)
    run.tap = AsyncMock()
    close = El("button", (.32, .82, .36, .08), "閉じる", "secondary")
    view = View([El("dialog", (.05, .1, .9, .76), "お知らせ"),
                 El("button", (.1, .2, .25, .05), "ガシャ", "primary"),
                 El("text", (.1, .3, .7, .05), "【初星フェス】ことねガシャ開催！"), close], 1)
    return SimpleNamespace(run=run, view=view, close=close)


@pytest.mark.parametrize("label", ["閉じる", "× 閉じる"])
def test_home_only_uses_announcement_footer(news_modal, label):
    import asyncio
    from unittest.mock import AsyncMock
    from gk.agent import produce_guard
    from gk.agent.scene import El, View

    news_modal.close.text = label
    home = View([El("button", (.4, .7, .4, .1), "プロデュース"),
                 El("icon", (.1, .4, .1, .1), "ミッション")], 2)
    run = news_modal.run
    run.scene = AsyncMock(side_effect=[news_modal.view, home])
    assert produce_guard.classify_danger(news_modal.view).dangerous
    assert asyncio.run(run.home()) is home
    run.tap.assert_awaited_once()
    assert run.tap.await_args.args[0] is news_modal.close


def _assert_notice_blocked(news):
    import asyncio
    from gk.agent.actions import Failed

    with pytest.raises(Failed):
        asyncio.run(news.run.close_dialog(news.view))
    news.run.tap.assert_not_awaited()


@pytest.mark.parametrize("cue", ["決定", "購入", "10回引く", "OK", "はい", "ショップ", "￥1,200", "１２０円",
                                  "ジュエルを消費", "無償石50個", "ガシャ詳細", "提供割合", "確認", "キャンセル"])
def test_notice_never_dismisses_spend_or_confirm(news_modal, cue):
    from gk.agent.scene import El

    news_modal.view.elements.append(El("button", (.1, .4, .7, .05), cue))
    _assert_notice_blocked(news_modal)


@pytest.mark.parametrize("title,label,state,body", [
    ("ガシャ", "閉じる", "secondary", False), ("ショップ", "閉じる", "secondary", False),
    ("お知らせ詳細", "閉じる", "secondary", False), ("お知らせ", "OK", "secondary", False),
    ("お知らせ", "閉じる", "dim", False), ("お知らせ", "閉じる", "secondary", True),
    ("お知らせ", "閉じる詳細", "secondary", False),
])
def test_announcement_requires_exact_title_and_footer_button(news_modal, title, label, state, body):
    news_modal.view.dialog.text = title
    news_modal.close.text = label
    news_modal.close.state = state
    if body:
        news_modal.close.box = (.32, .4, .36, .08)
    _assert_notice_blocked(news_modal)


@pytest.mark.parametrize("variant", ["missing", "stacked", "duplicate"])
def test_announcement_rejects_uncertain_dialog_or_escape(news_modal, variant):
    from gk.agent.scene import El

    elements = news_modal.view.elements
    if variant == "missing":
        news_modal.view.dialog.kind = "text"
    elif variant == "stacked":
        elements.append(El("dialog", (.1, .2, .8, .5), "別画面"))
    else:
        elements.append(news_modal.close)
    _assert_notice_blocked(news_modal)
