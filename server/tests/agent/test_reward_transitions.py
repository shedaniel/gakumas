"""Sparse archived observations, real Produce loop and guards, inert local transport."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import actions, produce as p
from gk.agent.reader import Reader
from gk.config import CONFIG
from test_produce import FakeProduceRun

ARCHIVE = CONFIG.data / "produce"
CLASS = "135100-offers/17970835"


def saved(key):
    path = ARCHIVE / "reviews" / f"20261212-{key}.json"
    if not path.exists() or not path.with_suffix(".jpg").exists():
        pytest.skip("missing capture " + key)
    view = p._as_view(json.loads(path.read_text())["payload"])
    image = cv2.imread(str(path.with_suffix(".jpg")))
    assert image is not None and view.ts > 0
    return view, image


def segment(stamp):
    path = next((ARCHIVE / "runs").glob(f"20261212-{stamp}-*Agitato*.json"), None)
    if not path:
        pytest.skip("missing campaign " + stamp)
    return json.loads(path.read_text())


@pytest.fixture(scope="module")
def reader():
    return Reader(url="")  # local OCR only, even on hosts configured for remote reads


class Replay(FakeProduceRun):
    """Run._scene applies the real freshness gate. Every output must hit the observed label."""

    def __init__(self, tmp_path, frames, steps, reader):
        super().__init__([], args=dict(dry_run="0", max_steps=steps, deals=4, loadout="none"), data_dir=tmp_path)
        self.frames = iter(frames)
        self.service.reader = reader
        self.service.request_read = self.read
        self.service.scene_event = SimpleNamespace(wait=self.read, clear=lambda: None)
        self.now = frames[0][0].ts
        self.tapped_at = self.now - actions.SETTLE_AFTER_TAP
        self.accepted = []

    async def read(self):
        self.service.view, self.image = deepcopy(next(self.frames))
        self.now = max(self.now, self.service.view.ts)

    async def scene(self, want=lambda v: True, what="screen", timeout=actions.WAIT):
        view = await actions.Run._scene(self, want, what, timeout)
        self.accepted.append(view.ts)
        return view

    async def sleep(self, seconds):
        self.now += seconds

    async def frame(self):
        return self.image

    async def tap(self, el, why, point=None, *, hold=None):
        assert hold is None and any(e.text == el.text and e.state not in ("dim", "disabled")
                                    and e.centre == pytest.approx(point, abs=0.0001) for e in self.service.view.elements), (el, why, point)
        self.tapped_at = self.now
        await super().tap(el, why, point)

    def play(self, monkeypatch, resume=None):
        root = self.service.cfg.data
        if resume:
            for key in [*resume["campaign_sources"], resume["run_id"]]:
                path = ARCHIVE / "runs" / (key + ".json")
                if not path.exists():
                    pytest.skip("missing lineage " + key)
                (p.runs_dir(root) / path.name).write_bytes(path.read_bytes())
            self.args.update(idol=resume["idol"], resume_campaign=resume["run_id"])
        existing = set(p.runs_dir(root).glob("*.json"))
        for mod in (p, actions):
            monkeypatch.setattr(mod, "time", SimpleNamespace(time=lambda: self.now))
            monkeypatch.setattr(mod, "asyncio", SimpleNamespace(**dict(vars(asyncio), sleep=self.sleep)))
        monkeypatch.setattr(p.weekly, "queue", lambda *args, **kwargs: None)  # unrelated background forecasts
        reason = asyncio.run(p.produce_play(self))
        assert reason.startswith("reached max_steps"), reason
        assert next(self.frames, None) is None and not self.drags
        path, = set(p.runs_dir(root).glob("*.json")) - existing
        result = json.loads(path.read_text())
        assert [row["label"] for row in result["guard_audit"] if row["decision"] == "allow"] == [
            label for label, _, _ in self.taps]
        return result


def test_w6_receive_once_through_class_effects_to_schedule(tmp_path, monkeypatch):
    # The recorded selection precedes these pairs. Seed its deck and week, without
    # passing the controller any expected recommendation or the later snapshot deck.
    source = segment("135100")
    selected = source["history"][15]
    assert selected["recommendation"]["action"] == "select_card"
    init = p.ProduceState.__post_init__

    def opening(state):
        state.idol = source["idol"]
        init(state)
        state.deck = list(selected["offer_deck"])
        for field in ("week", "stats", "stamina", "max_stamina", "p_points"):
            setattr(state, field, deepcopy(selected[field]))
        state.prior_history = source["history"][:16]

    monkeypatch.setattr(p.ProduceState, "__post_init__", opening)
    frames = [saved(CLASS + suffix) for suffix in ("17166", "18767", "21280", "23582", "33323")]
    frames += [saved("reopen-w6stop"), saved("reopen-w7start")]
    assert frames[0][0].ts > selected["ts"]
    run = Replay(tmp_path, frames, len(frames), None)
    result = run.play(monkeypatch)
    assert result["deck"] == [*selected["offer_deck"], "楽観的+"]
    history = result["history"]
    decision = history[-1]["recommendation"]
    assert decision["kind"] == "lesson" and decision["stat"] == decision["ranked"][0]["stat"]
    assert [t[0] for t in run.taps] == ["受け取る", "楽観的+", decision["action"]["label"]]
    assert [e["step"] for e in history if e["planned_tap"]] == [1, 3, 7]
    assert history[2]["recommendation"]["receipt_only"]
    assert history[4]["wait_kind"] == "in-produce transition"
    assert history[5]["wait_kind"] == "loading/transition"
    assert history[6]["screen"] == "week_schedule" and result["week"] == 7


def test_w10_local_next_then_memory(tmp_path, monkeypatch, reader):
    ranking, memory = saved("reopen-w10ranking"), saved("reopen-w10popup")
    assert not ranking[0].find("次へ")
    source = segment("154633")
    run = Replay(tmp_path, [ranking, ranking, memory], 2, reader)
    result = run.play(monkeypatch, source)
    assert run.accepted == [ranking[0].ts, memory[0].ts]  # stale redelivery never enters the planner
    assert [t[0] for t in run.taps] == ["次へ", "メモリー効果"]
    assert run.taps[0][2] != ranking[0].find("再挑戦").centre
    assert result["midterm_result"] == {"midterm_score": 36833, "midterm_rank": 1}
    assert result["deck"] == [*source["deck"], "国民的アイドル+"]


def test_w16_linked_points_resume_drink_once(tmp_path, monkeypatch):
    source = segment("165708")
    points = next(e for e in source["history"] if e["step"] == 8)
    assert points["planned_tap"]["label"] == "獲得Pポイント"
    assert source["guard_audit"][-1]["decision"] == "allow"
    assert source["guard_audit"][-1]["label"] == points["planned_tap"]["label"]
    drink, linger = saved("w16post"), saved("w16post2")
    assert points["ts"] < drink[0].ts < linger[0].ts
    run = Replay(tmp_path, [drink, drink, linger], 2, None)
    result = run.play(monkeypatch, source)
    assert run.accepted == [drink[0].ts, linger[0].ts]
    assert [t[0] for t in run.taps] == ["アイスコーヒー"]
    assert not result["history"][-1]["planned_tap"]


def test_other_lesson_points_then_w16_drink_control(tmp_path, monkeypatch, reader):
    # No image of 165708 step 8 survived. This older lesson is a separate control
    # with a virtual delivery time. It cannot prove continuity with Week 16.
    path = CONFIG.data / "shots/produce/25_lesson_perfect_ppoints.jpg"
    if not path.exists():
        pytest.skip("missing earlier points receipt")
    image = cv2.imread(str(path))
    drink, linger = saved("w16post"), saved("w16post2")
    points = p._as_view(dict(reader(image), ts=drink[0].ts - 2)), image
    repeated = deepcopy(points)
    repeated[0].ts += 1  # fault injection, same receipt still visible after the input
    run = Replay(tmp_path, [points, points, repeated, drink, linger], 4, reader)
    result = run.play(monkeypatch)
    assert [t[0] for t in run.taps] == ["獲得Pポイント", "アイスコーヒー"]
    assert result["history"][1]["recommendation"]["action"] == "wait_reward_transition"
    assert not result["history"][-1]["planned_tap"]


@pytest.mark.parametrize("fault", ["missing tile name", "different tile", "stale receipt", "no confirmation"])
def test_w6_unverified_receipt_never_becomes_an_event_choice(fault):
    source = segment("135100")
    state = p.ProduceState.from_dict(source)
    state.history = source["history"][:17]
    view, _ = saved(CLASS + "21280")
    if fault == "missing tile name":
        view, _ = saved(CLASS + "23582")
    elif fault == "different tile":
        view.all("tile")[0].text = saved(CLASS + "17166")[0].find("アドリブ", ("tile",)).text
    elif fault == "stale receipt":
        view.ts = state.history[-1]["ts"]
    else:
        state.history.pop()
    result = asyncio.run(p._scout_live_scene(SimpleNamespace(), view, state, 4, p.ProduceGuard()))
    assert result["screen"] == "popup_reward" and not result["planned_tap"]
    assert state.deck == source["deck"]


@pytest.mark.parametrize("fault", ["missing log", "disabled next", "conflicting controls", "different image"])
def test_w10_uncertain_next_never_retries(tmp_path, monkeypatch, reader, fault):
    ranking, image = saved("reopen-w10ranking")
    if fault == "missing log":
        ranking.elements.remove(ranking.find("ログ"))
    elif fault == "different image":
        _, image = saved("reopen-w10popup")
    else:
        # A conflicting control is an injected fault, never a successful observation.
        control = deepcopy(ranking.find("再挑戦"))
        control.text = "次へ"
        ranking.elements.append(control)
        if fault == "disabled next":
            control.state = "dim"
        else:
            ranking.elements.append(deepcopy(control))
    run = Replay(tmp_path, [(ranking, image)], 1, reader)
    result = run.play(monkeypatch, segment("154633"))
    assert not run.taps and not result["history"][0]["planned_tap"]


@pytest.mark.parametrize("fault", ["old week", "stale drink", "missing effect", "duplicate title", "intervening action"])
def test_w16_points_authority_is_narrow(fault):
    source = segment("165708")
    state = p.ProduceState.from_dict(source)
    view, _ = saved("w16post")
    points = next(e for e in state.history if e["step"] == 8)
    if fault == "old week":
        state.week += 1
    elif fault == "stale drink":
        view.ts = points["ts"]
    elif fault == "missing effect":
        view.elements.remove(view.find("集中+3"))
    elif fault == "duplicate title":
        view.elements.append(deepcopy(view.find("アイスコーヒー")))
    else:
        state.history.append(segment("170708")["history"][0])
    result = asyncio.run(p._scout_live_scene(SimpleNamespace(), view, state, 4, p.ProduceGuard()))
    assert not result["planned_tap"]


@pytest.mark.parametrize("segment_id,step,week,expected", [
    ("113350", 104, 4, "ビタミンドリンク"),
    ("114313", 15, 5, "仲良しアルバム"),
    ("114313", 39, 6, "ピークタイムフラッグ"),
    ("114313", 58, 6, None),
])
def test_passive_reward_evidence(segment_id, step, week, expected):
    root = next((ARCHIVE / "evidence").glob(f"20261213-{segment_id}-*Agitato*"), None)
    if not root:
        pytest.skip("private supervised run unavailable")
    history = [json.loads(line) for line in (ARCHIVE / "runs" / f"{root.name}.jsonl").read_text().splitlines()]
    with (root / "events.jsonl").open() as events:
        scene = next(row["scene"] for line in events if (row := json.loads(line))["event"] == "scene"
                     and row.get("step") == step)
    v = p._as_view(scene)
    state = p.ProduceState("offline", week=week)
    state.history = [row for row in history if row["step"] < step]
    if not expected:
        state.deck = ["スリリング"]
    guard = p.ProduceGuard()

    def scout():
        return asyncio.run(p._scout_live_scene(SimpleNamespace(), v, state, 4, guard))

    report = scout()
    tap = report["planned_tap"]
    assert report["screen"] == "popup_reward" and p._anchored_tap(v, tap)
    assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"
    rec = report["recommendation"]
    assert (rec.get("item") or rec.get("drink")) == expected
    assert not rec.get("acquired_card")
    state.history.append(dict(report, week=week, ts=v.ts))
    v.ts += 1
    assert not scout()["planned_tap"]
    if not expected:
        assert state.deck == ["スリリング"] and not state.items


@pytest.mark.parametrize("control", ["購入する", "交換", "決定", "受け取る", "キャンセル", "選択してください"])
def test_passive_reward_anchor_rejects_controls(control):
    v = p.View([p.El("text", (.1, .2, .5, .05), "授業終了時"),
                p.El("button", (.2, .6, .5, .1), control, "primary"),
                p.El("text", (.1, .8, .5, .05), "好調5ターン")], 123)
    assert not p._reward_line(v, {"parsed": {}, "recommendation": {"cues": ["pitem_popup"]}})


def test_class_card_receipt_accepts_text_banner_and_rejects_unconfirmed():
    from gk.agent.scene import El, View

    seq294_syn = View(
        [
            El("button", (0.044, 0.029, 0.222, 0.092), "授業", "secondary"),
            El("button", (0.735, 0.029, 0.222, 0.092), "300 審査基準", "secondary"),
            El("text", (0.411, 0.050, 0.189, 0.029), "39/45"),
            El("text", (0.509, 0.082, 0.107, 0.031), "290"),
            El("text", (0.239, 0.341, 0.122, 0.021), "【高難易度】"),
            El("text", (0.226, 0.358, 0.124, 0.022), "授業終了時"),
            El("tile", (0.344, 0.421, 0.315, 0.200), "深呼吸", tile_class="card"),
            El("text", (0.443, 0.620, 0.117, 0.029), "深呼吸"),
            El("text", (0.428, 0.668, 0.159, 0.028), "深呼吸"),
            El("text", (0.244, 0.713, 0.130, 0.029), "集中+2"),
        ],
        ts=200.0,
    )
    views = [seq294_syn]
    ev_path = ARCHIVE / "evidence/20261214-211836-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") == 294:
                views.append(p._as_view(row["scene"]))

    prior_history = [
        {
            "week": 6,
            "ts": 100.0,
            "screen": "card_pick",
            "offer_deck": ["アドリブ"],
            "recommendation": {"action": "confirm_card", "pick": "深呼吸"},
            "planned_tap": {"label": "受け取る"},
        },
        {
            "week": 6,
            "ts": 102.0,
            "screen": "popup_reward",
            "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"]},
            "planned_tap": None,
        },
    ]

    for view in views:
        st = p.ProduceState(
            "class-card-receipt-test",
            week=6,
            idol="葛城リーリヤ【Agitato】",
            dry_run=False,
            deck=["アドリブ", "深呼吸"],
            prior_history=list(prior_history),
        )
        out = p.scout_scene(view, st)
        assert out["screen"] == "popup_reward"
        assert out["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "深呼吸",
        }
        assert out["planned_tap"] is not None
        assert out["planned_tap"]["label"] == "深呼吸"
        assert out["planned_tap"]["point"][1] > 0.65
        assert st.deck.count("深呼吸") == 1

    no_history = p.ProduceState("no-hist", week=6, idol="葛城リーリヤ【Agitato】", dry_run=False, deck=["アドリブ", "深呼吸"])
    assert p.scout_scene(seq294_syn, no_history)["planned_tap"] is None

    wrong_count = p.ProduceState(
        "wrong-cnt",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["アドリブ"],
        prior_history=list(prior_history),
    )
    assert p.scout_scene(seq294_syn, wrong_count)["planned_tap"] is None


def test_pitem_primary_banner_tolerates_icon_prefix_and_rejects_mismatch():
    from gk.agent.scene import El, View

    seq90_syn = View(
        [
            El("button", (0.044, 0.029, 0.222, 0.092), "中間まで 3週", "secondary"),
            El("button", (0.735, 0.029, 0.222, 0.092), "300 審査基準", "secondary"),
            El("button", (0.106, 0.660, 0.791, 0.045), "äとうちょーのきろく", "primary"),
            El("button", (0.100, 0.698, 0.802, 0.109), "授業·営業終了時、 ビジュアル上昇+15 体力回復2", "secondary"),
            El("text", (0.443, 0.050, 0.161, 0.029), "39/45"),
            El("text", (0.509, 0.081, 0.102, 0.031), "290"),
        ],
        ts=200.0,
    )
    views = [seq90_syn]
    ev_path = ARCHIVE / "evidence/20261214-215538-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") == 90:
                views.append(p._as_view(row["scene"]))

    for view in views:
        st = p.ProduceState(
            "pitem-prefix-test",
            week=7,
            idol="葛城リーリヤ【Agitato】",
            dry_run=False,
            items=["とうちょーのきろく"],
        )
        out = p.scout_scene(view, st)
        assert out["screen"] == "popup_reward"
        assert out["recommendation"]["item"] == "とうちょーのきろく"
        assert out["planned_tap"] is not None
        assert out["planned_tap"]["label"] == "äとうちょーのきろく"
        assert st.items.count("とうちょーのきろく") == 1

    assert p._matches_banner_title("äとうちょーのきろく", "とうちょーのきろく")
    assert p._matches_banner_title("©とうちょーのきろく", "とうちょーのきろく")
    assert p._matches_banner_title("団なりきりデビル+", "なりきりデビル+")
    assert not p._matches_banner_title("星のリトルプリンス", "とうちょーのきろく")
    assert not p._matches_banner_title("とうちょーのきろくを購入", "とうちょーのきろく")
    assert not p._matches_banner_title("なりきりデビル", "なりきりデビル+")
    assert not p._matches_banner_title("決定", "とうちょーのきろく")
