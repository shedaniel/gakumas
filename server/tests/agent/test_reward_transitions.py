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


def _el(kind: str, text: str, box: tuple[float, float, float, float], state: str = "", tile_class: str = ""):
    return p.El(kind=kind, box=box, text=text, state=state, tile_class=tile_class)


def _archive_144033():
    run_id = "20261217-144033-初-legend-葛城リーリヤ_Agitato_"
    run_path = ARCHIVE / "runs" / f"{run_id}.json"
    ev_path = ARCHIVE / "evidence" / run_id / "events.jsonl"
    if not run_path.is_file() or not ev_path.is_file():
        return None, None, None
    run_data = json.loads(run_path.read_text())
    scenes = {}
    for raw in ev_path.read_text().splitlines():
        if not raw.strip():
            continue
        row = json.loads(raw)
        if row.get("event") == "scene":
            scenes[row["seq"]] = p._as_view(row["scene"])
    return run_data, scenes, run_id


def _parked_talk_time_upgrade_view(ts: float):
    return p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "審查基准 300", (0.733, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "17/36", (0.444, 0.050, 0.157, 0.029)),
            _el("text", "550", (0.507, 0.081, 0.106, 0.034)),
            _el("text", "【高難易度】", (0.241, 0.342, 0.118, 0.018)),
            _el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)),
            _el("text", "好調関係のスキルカードを選択して獲得", (0.252, 0.379, 0.428, 0.018)),
            _el("tile", "トークタイム", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
            _el("button", "トークタイム+", (0.370, 0.606, 0.260, 0.040), "secondary"),
            _el("text", "トークタイを強化しました", (0.200, 0.755, 0.600, 0.032)),
        ],
        ts=ts,
    )


def test_replay_20261217_144033_toasts_wait_preserve_receipt_and_upgrade_talk_time(tmp_path, monkeypatch):
    from gk.agent import legend_reward

    run_data, scenes, run_id = _archive_144033()
    if run_data is None:
        pytest.skip("requires archived 20261217-144033 run and evidence")

    # Step 102 is history[100] (`confirm_card` for `静かな意志+`); steps 103..108 are seqs 753, 757, 762, 766, 770, 774.
    confirm_row = run_data["history"][100]
    assert confirm_row["step"] == 102
    assert confirm_row["recommendation"] == {"pick": "静かな意志+", "action": "confirm_card"}
    init = p.ProduceState.__post_init__

    def seeded(state):
        state.idol = run_data["idol"]
        init(state)
        state.deck = [*confirm_row["offer_deck"], "静かな意志+"]
        state.items = list(run_data["items"])
        state.drinks = list(run_data["drinks"])
        state.week = 6
        state.stamina = 21
        state.max_stamina = 36
        state.p_points = 550
        state.stats = dict(run_data["stats"])
        state.prior_history = list(run_data["history"][:101])

    monkeypatch.setattr(p.ProduceState, "__post_init__", seeded)

    extra_toast = deepcopy(scenes[774])
    extra_toast.ts = scenes[774].ts + 0.8
    parked_upgrade = _parked_talk_time_upgrade_view(extra_toast.ts + 1.2)
    seq_views = [scenes[753], scenes[757], scenes[762], scenes[766], scenes[770], scenes[774], extra_toast, parked_upgrade]
    frames = [(v, None) for v in seq_views]
    assert len([v for v in seq_views[2:-1]]) == 5 > p.NO_PLANNED_TAP_MAX_STREAK

    run = Replay(tmp_path, frames, len(frames), None)
    result = run.play(monkeypatch)
    history = result["history"]

    # Step 103 (pre-reveal toast) and steps 105..108 + extra (5 consecutive toast frames) emit wait_reward_transition.
    assert history[0]["recommendation"]["action"] == "wait_reward_transition"
    assert history[0]["planned_tap"] is None
    assert history[1]["recommendation"]["action"] == "dismiss_popup"
    assert history[1]["recommendation"]["receipt_only"] is True
    assert history[1]["recommendation"]["acquired_card"] == "静かな意志+"
    for toast_row in history[2:7]:
        assert toast_row["screen"] == "popup_reward"
        assert toast_row["recommendation"]["action"] == "wait_reward_transition"
        assert toast_row["recommendation"]["reason"] == "passive P-item trigger toast"
        assert toast_row["planned_tap"] is None

    # legend_reward.is_receipt stays True across all wait_reward_transition toast frames after step 104!
    probe_state = p.ProduceState.from_dict(result)
    for k in range(2, 8):
        probe_state.history = list(history[:k])
        assert legend_reward.is_receipt(probe_state, "静かな意志+")

    # Parked upgrade banner dismisses `トークタイを強化しました` and upgrades `トークタイム -> トークタイム+`.
    assert history[7]["recommendation"]["earned_upgrade"] == "トークタイム"
    assert [t[0] for t in run.taps] == ["静かな意志+", "トークタイを強化しました"]
    assert result["deck"].count("静かな意志+") == 1
    assert "トークタイム" not in result["deck"]
    assert "トークタイム+" in result["deck"]


def test_resume_campaign_20261217_144033_parked_upgrade_then_w7_schedule(tmp_path, monkeypatch):
    run_data, scenes, run_id = _archive_144033()
    if run_data is None:
        pytest.skip("requires archived 20261217-144033 run and evidence")

    assert "トークタイム" in run_data["deck"] and "トークタイム+" not in run_data["deck"]
    parked = _parked_talk_time_upgrade_view(scenes[774].ts + 1.5)
    w7_schedule = p.View(
        [
            _el("button", "中間まで 3週", (0.044, 0.019, 0.222, 0.092), "secondary"),
            _el("text", "審査基準", (0.785, 0.026, 0.120, 0.022)),
            _el("text", "300", (0.748, 0.067, 0.063, 0.020)),
            _el("text", "17/36", (0.448, 0.041, 0.156, 0.029)),
            _el("text", "550", (0.511, 0.072, 0.100, 0.031)),
            _el("text", "261", (0.254, 0.530, 0.107, 0.030)),
            _el("text", "295", (0.435, 0.530, 0.107, 0.030)),
            _el("text", "732", (0.656, 0.530, 0.107, 0.030)),
            _el("text", "/3000", (0.254, 0.562, 0.107, 0.022)),
            _el("text", "/3000", (0.420, 0.559, 0.137, 0.026)),
            _el("text", "/3000", (0.663, 0.562, 0.094, 0.022)),
            _el("text", "行動を選択してください", (0.348, 0.668, 0.307, 0.018)),
            _el("text", "Vo.レッスン", (0.174, 0.831, 0.198, 0.028)),
            _el("text", "Da.レッスン", (0.396, 0.831, 0.206, 0.028)),
            _el("text", "Vi.レッスン", (0.630, 0.829, 0.193, 0.030)),
        ],
        ts=parked.ts + 2.0,
    )

    import time as _time
    from gk.agent import terminal

    w7_schedule_fresh = deepcopy(w7_schedule)
    w7_schedule_fresh.ts = w7_schedule.ts + 5.0

    run = Replay(tmp_path, [(parked, None), (w7_schedule, None), (w7_schedule_fresh, None)], 2, None)
    run.args.update(scenario=run_data["scenario"], difficulty=run_data["difficulty"])
    monkeypatch.setattr(terminal, "time", SimpleNamespace(time=lambda: run.now, monotonic=_time.monotonic))
    result = run.play(monkeypatch, resume=run_data)

    assert "トークタイム" not in result["deck"]
    assert "トークタイム+" in result["deck"]
    assert result["week"] == 7
    assert result["stamina"] == 17
    assert result["stats"] == {"vo": 261, "da": 295, "vi": 732}
    w7_rec = result["history"][1]["recommendation"]
    assert [t[0] for t in run.taps] == ["トークタイを強化しました", w7_rec["action"]["label"]]


def test_reward_line_select_false_positives_and_blocked_controls():
    # (a) `を強化しました` overlapped by lingering `はつぼし手鏡（紫）` `選択して獲得` / `選択て獲得`
    # AND single `primary("戻す")` alongside passive announcement.
    for sel_phrase in ("好調関係のスキルカードを選択して獲得", "好調関係のスキルカードを選択て獲得"):
        v_upg = p.View(
            [
                _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
                _el("button", "戻す", (0.757, 0.348, 0.120, 0.040), "primary"),
                _el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)),
                _el("text", sel_phrase, (0.252, 0.379, 0.428, 0.018)),
                _el("text", "トークタイを強化しました", (0.200, 0.755, 0.600, 0.032)),
            ],
            ts=100.0,
        )
        st = p.ProduceState("sel-upg", week=6, deck=["トークタイム", "視線の基本"])
        rep = p.scout_scene(v_upg, st)
        assert rep["screen"] == "popup_reward"
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "トークタイを強化しました"
        assert st.deck == ["トークタイム+", "視線の基本"]

    # (b) P-item (`はつぼし手鏡（紫）`) & card (`先生でアイドル！`) with `選択` in description allow dismiss.
    pitem_sel = p.View(
        [
            _el("button", "中間まで 6週", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
            _el("button", "はつぼし手鏡（紫）", (0.106, 0.660, 0.791, 0.045), "primary"),
            _el("text", "授業終了時、", (0.111, 0.713, 0.300, 0.025)),
            _el("text", "好調関係のスキルカードを選択して獲得", (0.111, 0.742, 0.720, 0.025)),
            _el("text", "選択肢を追加", (0.111, 0.770, 0.300, 0.025)),
        ],
        ts=101.0,
    )
    st_item = p.ProduceState("item-sel", week=4, plan="センス", dry_run=False)
    rep_item = p.scout_scene(pitem_sel, st_item)
    assert rep_item["screen"] == "popup_reward"
    assert rep_item["planned_tap"] is not None
    assert rep_item["planned_tap"]["label"] == "はつぼし手鏡（紫）"
    assert "はつぼし手鏡（紫）" in st_item.items

    card_sel = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
            _el("tile", "先生でアイドル！", (0.350, 0.425, 0.304, 0.191), tile_class="card"),
            _el("text", "先生でアイドル！", (0.360, 0.618, 0.280, 0.025)),
            _el("button", "先生でアイドル！", (0.106, 0.660, 0.791, 0.045), "primary"),
            _el("text", "山札か捨札にあるスキルカードを1枚選択し、コストを消費せず使用", (0.110, 0.740, 0.780, 0.026)),
            _el("text", "重複不可 レッスン中1回", (0.110, 0.800, 0.400, 0.025)),
        ],
        ts=102.0,
    )
    st_card = p.ProduceState("card-sel", week=5, plan="センス", dry_run=False)
    rep_card = p.scout_scene(card_sel, st_card)
    assert rep_card["screen"] == "popup_reward"
    assert rep_card["planned_tap"] is not None
    assert rep_card["planned_tap"]["label"] == "先生でアイドル！"
    assert "先生でアイドル！" in st_card.deck

    # Picker prompts (`選択してください` text and `選択` button) MUST stay strictly blocked.
    for blocked_el in (
        _el("text", "選択してください", (0.20, 0.45, 0.60, 0.03)),
        _el("text", "スキルカードを選択してください", (0.20, 0.45, 0.60, 0.03)),
        _el("text", "1枚選択してください", (0.20, 0.45, 0.60, 0.03)),
        _el("button", "選択", (0.35, 0.85, 0.30, 0.06), "secondary"),
        _el("button", "選択してください", (0.35, 0.85, 0.30, 0.06), "secondary"),
    ):
        v_blocked = p.View(
            [
                _el("text", "好調関係のスキルカードを選択して獲得", (0.25, 0.38, 0.43, 0.02)),
                _el("text", "トークタイムを強化しました", (0.20, 0.75, 0.60, 0.03)),
                blocked_el,
            ],
            ts=103.0,
        )
        assert p._reward_line(v_blocked, {"parsed": {}, "recommendation": {"cues": ["を強化しました"]}}) is None


def test_shadowed_plus_card_reveal_and_repeatable_card_corroboration():
    # (c) `+` card reveal shadowed by `pitem_popup`: unprompted grants once; prompted `confirm_card` does NOT duplicate.
    shadowed_plus = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
            _el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)),
            _el("tile", "静かな意志", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
            _el("text", "静かな意志+", (0.413, 0.606, 0.172, 0.025)),
            _el("button", "静かな意志+", (0.106, 0.659, 0.789, 0.045), "primary"),
            _el("text", "レッスン開始時手札に入る", (0.113, 0.713, 0.413, 0.027)),
            _el("text", "集中+4", (0.244, 0.740, 0.130, 0.029)),
            _el("text", "好調3ターン", (0.244, 0.770, 0.196, 0.025)),
            _el("text", "レッスン中1回", (0.120, 0.799, 0.230, 0.025)),
        ],
        ts=200.0,
    )
    st_unprompted = p.ProduceState("unprompted-plus", week=6, plan="センス", dry_run=False, deck=["ステップの基本"])
    rep1 = p.scout_scene(shadowed_plus, st_unprompted)
    assert rep1["screen"] == "popup_reward"
    assert rep1["recommendation"]["acquired_card"] == "静かな意志+"
    assert rep1["planned_tap"] is not None and rep1["planned_tap"]["label"] == "静かな意志+"
    assert st_unprompted.deck.count("静かな意志+") == 1

    st_unprompted.history.append({**rep1, "week": 6, "ts": shadowed_plus.ts})
    rep2 = p.scout_scene(p.View(shadowed_plus.elements, ts=201.0), st_unprompted)
    assert rep2["recommendation"]["action"] == "wait_reward_transition"
    assert rep2["planned_tap"] is None
    assert st_unprompted.deck.count("静かな意志+") == 1

    # Prompted confirm_card + wait_reward_transition toast -> receipt_only, NO duplicate card grant.
    st_prompted = p.ProduceState(
        "prompted-plus",
        campaign_origin="origin",
        week=6,
        plan="センス",
        dry_run=False,
        deck=["ステップの基本", "静かな意志+"],
        prior_history=[
            {
                "week": 6,
                "ts": 190.0,
                "screen": "card_pick",
                "offer_deck": ["ステップの基本"],
                "recommendation": {"action": "confirm_card", "pick": "静かな意志+"},
                "planned_tap": {"label": "受け取る"},
            },
            {
                "week": 6,
                "ts": 195.0,
                "screen": "popup_reward",
                "recommendation": {"action": "wait_reward_transition", "cues": ["pitem_popup"]},
                "planned_tap": None,
            },
        ],
    )
    rep_prompted = p.scout_scene(shadowed_plus, st_prompted)
    assert rep_prompted["screen"] == "popup_reward"
    assert rep_prompted["recommendation"]["acquired_card"] == "静かな意志+"
    assert rep_prompted["recommendation"]["receipt_only"] is True
    assert rep_prompted["planned_tap"] is not None and rep_prompted["planned_tap"]["label"] == "静かな意志+"
    assert st_prompted.deck.count("静かな意志+") == 1

    # (d) Repeatable card (`軽い足取り+`) with `primary` banner corroborated by effect lines (no once/unique/exhaust).
    repeatable_base = [
        _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
        _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
        _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
        _el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)),
        _el("tile", "軽い足取り", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
        _el("text", "軽い足取り+", (0.413, 0.606, 0.172, 0.025)),
        _el("button", "軽い足取り+", (0.106, 0.659, 0.789, 0.045), "primary"),
    ]
    repeatable_ok = p.View(
        [
            *repeatable_base,
            _el("text", "パラメータ+9", (0.244, 0.720, 0.180, 0.028)),
            _el("text", "好調3ターン", (0.244, 0.755, 0.196, 0.025)),
        ],
        ts=210.0,
    )
    st_rep = p.ProduceState("repeatable-ok", week=6, plan="センス", dry_run=False, deck=["ステップの基本"])
    rep_rep = p.scout_scene(repeatable_ok, st_rep)
    assert rep_rep["screen"] == "popup_reward"
    assert rep_rep["recommendation"]["acquired_card"] == "軽い足取り+"
    assert rep_rep["planned_tap"] is not None and rep_rep["planned_tap"]["label"] == "軽い足取り+"
    assert st_rep.deck.count("軽い足取り+") == 1

    # Also accepted in `_single_card_reveal` when confirmed via `confirm_card`.
    st_single = p.ProduceState(
        "single-repeatable",
        campaign_origin="origin",
        week=6,
        plan="センス",
        dry_run=False,
        deck=["ステップの基本", "軽い足取り+"],
        history=[
            {
                "week": 6,
                "ts": 205.0,
                "screen": "card_pick",
                "offer_deck": ["ステップの基本"],
                "recommendation": {"action": "confirm_card", "pick": "軽い足取り+"},
                "planned_tap": {"label": "受け取る"},
            }
        ],
    )
    single_hit = p._single_card_reveal(repeatable_ok, st_single)
    assert single_hit is not None and single_hit[1] == "軽い足取り+"

    # Empty-effect or wrong-effect repeatable screen MUST be rejected.
    repeatable_empty = p.View(repeatable_base, ts=211.0)
    assert p._reward_line(repeatable_empty, {"parsed": {}, "recommendation": {"cues": ["card_popup"]}}) is None
    assert p._single_card_reveal(repeatable_empty, st_single) is None


def test_passive_card_change_ocr_variants_and_toast_overlap():
    # (e) `にチェジ` split lines & toast-overlapped `にチェンジ` deck sync without double-replace.
    v_cheji = p.View(
        [
            _el("button", "2週 中間まで", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.448, 0.050, 0.152, 0.030)),
            _el("tile", "思考の基本+", (0.367, 0.360, 0.269, 0.170), tile_class="card"),
            _el("button", "ひと呼吸+", (0.370, 0.606, 0.260, 0.040), "secondary"),
            _el("text", "思考の基本+をひと呼吸+にチェジ", (0.146, 0.757, 0.680, 0.030)),
            _el("text", "ました", (0.148, 0.789, 0.150, 0.030)),
        ],
        ts=300.0,
    )
    st_cheji = p.ProduceState("cheji", week=8, plan="センス", idol="葛城リーリヤ【Agitato】", deck=["思考の基本+", "視線の基本"])
    rep_cheji = p.scout_scene(v_cheji, st_cheji)
    assert rep_cheji["screen"] == "popup_reward"
    assert rep_cheji["recommendation"]["outgoing"] == "思考の基本+"
    assert rep_cheji["recommendation"]["replacement"] == "ひと呼吸+"
    assert rep_cheji["planned_tap"] is not None
    assert st_cheji.deck == ["ひと呼吸+", "視線の基本"]

    # Toast-overlapped `にチェンジ`: lingering `はつぼし手鏡（紫）` text makes Rust report `pitem_popup` cue instead of `にチェンジ`.
    v_overlap = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.448, 0.050, 0.152, 0.030)),
            _el("text", "授業終了時、", (0.228, 0.240, 0.126, 0.018)),
            _el("text", "好調関係のスキルカードを選択して獲得", (0.252, 0.260, 0.428, 0.018)),
            _el("tile", "ステップの基本", (0.367, 0.360, 0.269, 0.170), tile_class="card"),
            _el("text", "楽観的+", (0.413, 0.606, 0.172, 0.025)),
            _el("text", "ステップの基本を楽観的+にチェンジしました", (0.120, 0.757, 0.760, 0.030)),
        ],
        ts=310.0,
    )
    st_overlap = p.ProduceState(
        "change-overlap",
        week=6,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["ステップの基本", "ステップの基本", "視線の基本"],
    )
    rep_ov = p.scout_scene(v_overlap, st_overlap)
    assert rep_ov["screen"] == "popup_reward"
    assert rep_ov["recommendation"]["outgoing"] == "ステップの基本"
    assert rep_ov["recommendation"]["replacement"] == "楽観的+"
    assert rep_ov["planned_tap"] is not None
    assert st_overlap.deck == ["楽観的+", "ステップの基本", "視線の基本"]

    st_overlap.history.append({**rep_ov, "week": 6, "ts": v_overlap.ts})
    rep_ov2 = p.scout_scene(p.View(v_overlap.elements, ts=311.0), st_overlap)
    assert rep_ov2["recommendation"]["action"] == "wait_reward_transition"
    assert rep_ov2["planned_tap"] is None
    assert st_overlap.deck == ["楽観的+", "ステップの基本", "視線の基本"]


def test_passive_upgrade_and_delete_guarded_deck_sync():
    # (f) `が強化されました` & 2-copy passive upgrade with NO double-upgrade on repeated frames or after pay_upgrade.
    v_upg = p.View(
        [
            _el("button", "お出かけ", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "28/36", (0.450, 0.050, 0.150, 0.030)),
            _el("text", "「ステップの基本」が強化されました！", (0.150, 0.755, 0.700, 0.030)),
        ],
        ts=400.0,
    )
    st_2copy = p.ProduceState("2copy-upg", week=6, plan="センス", dry_run=False, deck=["ステップの基本", "ステップの基本", "視線の基本"])
    rep_u1 = p.scout_scene(v_upg, st_2copy)
    assert rep_u1["screen"] == "popup_reward"
    assert rep_u1["recommendation"]["earned_upgrade"] == "ステップの基本"
    assert rep_u1["planned_tap"] is not None
    assert st_2copy.deck == ["ステップの基本+", "ステップの基本", "視線の基本"]

    # Repeated frame without history append must NOT double-upgrade.
    p.scout_scene(p.View(v_upg.elements, ts=400.5), st_2copy)
    assert st_2copy.deck == ["ステップの基本+", "ステップの基本", "視線の基本"]

    # Repeated frame with history append also must NOT double-upgrade.
    st_2copy.history.append({**rep_u1, "week": 6, "ts": v_upg.ts})
    p.scout_scene(p.View(v_upg.elements, ts=401.0), st_2copy)
    assert st_2copy.deck == ["ステップの基本+", "ステップの基本", "視線の基本"]

    # Right after `pay_upgrade` or `confirm_upgrade` on a 2-copy deck, popup receipt must NOT upgrade the 2nd copy.
    for action in ("pay_upgrade", "confirm_upgrade"):
        st_paid = p.ProduceState(
            f"after-{action}",
            week=7,
            plan="センス",
            dry_run=False,
            deck=["ステップの基本+", "ステップの基本", "視線の基本"],
            history=[
                {
                    "week": 7,
                    "ts": 398.0,
                    "screen": "upgrade_pick",
                    "recommendation": {"action": action, "upgrade": "ステップの基本"},
                    "planned_tap": {"label": "強化"},
                }
            ],
        )
        rep_paid = p.scout_scene(p.View(v_upg.elements, ts=400.0), st_paid)
        assert rep_paid["planned_tap"] is not None
        assert "earned_upgrade" not in rep_paid["recommendation"]
        assert st_paid.deck == ["ステップの基本+", "ステップの基本", "視線の基本"]

    # (g) Guarded `を削除しました` / `が削除されました` passive deck sync (no double-delete on repeated frame or after confirm).
    v_del = p.View(
        [
            _el("button", "お出かけ", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "28/36", (0.450, 0.050, 0.150, 0.030)),
            _el("text", "「ステップの基本」を削除しました。", (0.150, 0.755, 0.700, 0.030)),
        ],
        ts=500.0,
    )
    st_del = p.ProduceState("passive-del", week=6, plan="センス", dry_run=False, deck=["ステップの基本", "ステップの基本", "眠気"])
    rep_d1 = p.scout_scene(v_del, st_del)
    assert rep_d1["screen"] == "popup_reward"
    assert rep_d1["recommendation"]["earned_delete"] == "ステップの基本"
    assert rep_d1["planned_tap"] is not None
    assert st_del.deck == ["ステップの基本", "眠気"]

    # Repeated frame (both direct and with history) must NOT delete the 2nd copy.
    p.scout_scene(p.View(v_del.elements, ts=500.5), st_del)
    assert st_del.deck == ["ステップの基本", "眠気"]
    st_del.history.append({**rep_d1, "week": 6, "ts": v_del.ts})
    p.scout_scene(p.View(v_del.elements, ts=501.0), st_del)
    assert st_del.deck == ["ステップの基本", "眠気"]

    # Right after `スキルカード削除確認` modal confirmation, popup receipt must NOT delete a 2nd copy.
    st_after_del = p.ProduceState(
        "after-del-confirm",
        week=7,
        plan="センス",
        dry_run=False,
        deck=["ステップの基本", "眠気"],
        history=[
            {
                "week": 7,
                "ts": 498.0,
                "screen": "setup_modal",
                "recommendation": {"action": "confirm_delete_payment", "modal": "スキルカード削除確認", "delete": "ステップの基本", "delete_cost": 100},
                "planned_tap": {"label": "削除"},
            }
        ],
    )
    rep_d_paid = p.scout_scene(p.View(v_del.elements, ts=500.0), st_after_del)
    assert rep_d_paid["planned_tap"] is not None
    assert "earned_delete" not in rep_d_paid["recommendation"]
    assert st_after_del.deck == ["ステップの基本", "眠気"]


def test_passive_acquire_announcement_guarded_deck_sync():
    # Card passive `Xを獲得しました` grants once when unprompted and ignores repeated frames / confirm_card receipts.
    v_acq = p.View(
        [
            _el("button", "お出かけ", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "28/36", (0.450, 0.050, 0.150, 0.030)),
            _el("text", "「楽観的」を獲得しました！", (0.150, 0.755, 0.700, 0.030)),
        ],
        ts=600.0,
    )
    st = p.ProduceState("acq", week=6, plan="センス", dry_run=False, deck=["ステップの基本"])
    rep1 = p.scout_scene(v_acq, st)
    assert rep1["screen"] == "popup_reward"
    assert rep1["recommendation"]["earned_acquire"] == "楽観的"
    assert rep1["planned_tap"] is not None
    assert st.deck == ["ステップの基本", "楽観的"]

    # Repeated frame (direct or via history) does NOT add a second copy.
    p.scout_scene(p.View(v_acq.elements, ts=600.5), st)
    assert st.deck == ["ステップの基本", "楽観的"]
    st.history.append({**rep1, "week": 6, "ts": v_acq.ts})
    p.scout_scene(p.View(v_acq.elements, ts=601.0), st)
    assert st.deck == ["ステップの基本", "楽観的"]

    # Prompted confirm_card receipt must NOT double-add.
    st_confirm = p.ProduceState(
        "acq-prompted",
        week=6,
        plan="センス",
        dry_run=False,
        deck=["ステップの基本", "楽観的"],
        history=[
            {
                "week": 6,
                "ts": 595.0,
                "screen": "card_pick",
                "offer_deck": ["ステップの基本"],
                "recommendation": {"action": "confirm_card", "pick": "楽観的"},
                "planned_tap": {"label": "受け取る"},
            }
        ],
    )
    rep_prompted = p.scout_scene(p.View(v_acq.elements, ts=600.0), st_confirm)
    assert rep_prompted["planned_tap"] is not None
    assert "earned_acquire" not in rep_prompted["recommendation"]
    assert st_confirm.deck == ["ステップの基本", "楽観的"]

    # Frame 2 of passive `Xを獲得しました` in `_scout_live_scene` must emit `wait_reward_transition`.
    st_live = p.ProduceState("acq-live", week=6, plan="センス", dry_run=False, deck=["ステップの基本"])
    guard = p.ProduceGuard()
    r1 = asyncio.run(p._scout_live_scene(SimpleNamespace(), v_acq, st_live, 4, guard))
    assert r1["planned_tap"] is not None
    assert r1["recommendation"]["earned_acquire"] == "楽観的"
    assert st_live.deck == ["ステップの基本", "楽観的"]
    st_live.history.append({**r1, "week": 6, "ts": v_acq.ts})
    r2 = asyncio.run(p._scout_live_scene(SimpleNamespace(), p.View(v_acq.elements, ts=601.0), st_live, 4, guard))
    assert r2["recommendation"] == {"action": "wait_reward_transition"}
    assert r2["planned_tap"] is None
    assert st_live.deck == ["ステップの基本", "楽観的"]


def test_audit_blocked_controls_split_select_and_nameless_toast_guard():
    # 1. `_single_card_reveal` blocks button("選択"), button("交換"), and OCR-split `選択して`+`ください`,
    # while allowing passive `好調関係のスキルカードを選択して獲得`.
    reveal_els = [
        _el("text", "授業", (0.10, 0.10, 0.20, 0.05)),
        _el("tile", "楽観的", (0.30, 0.20, 0.40, 0.20), tile_class="card"),
        _el("text", "楽観的+", (0.30, 0.45, 0.40, 0.05)),
        _el("button", "楽観的+", (0.30, 0.55, 0.40, 0.05), "primary"),
        _el("text", "重複不可", (0.30, 0.70, 0.40, 0.05)),
    ]

    def _reveal_state():
        return p.ProduceState(
            "single-guard",
            campaign_origin="origin",
            week=6,
            deck=["眠気", "楽観的+"],
            history=[
                {
                    "week": 6,
                    "ts": 1.0,
                    "screen": "card_pick",
                    "recommendation": {"action": "confirm_card", "pick": "楽観的+"},
                    "planned_tap": {"label": "受け取る"},
                    "offer_deck": ["眠気"],
                }
            ],
        )

    v_ok = p.View([*reveal_els, _el("text", "好調関係のスキルカードを選択して獲得", (0.20, 0.32, 0.60, 0.02))], ts=2.0)
    assert p._single_card_reveal(v_ok, _reveal_state()) is not None

    for blocker in (
        [_el("button", "選択", (0.35, 0.85, 0.30, 0.06), "secondary")],
        [_el("button", "交換", (0.35, 0.85, 0.30, 0.06), "secondary")],
        [_el("text", "スキルカードを選択して", (0.20, 0.46, 0.30, 0.025)), _el("text", "ください", (0.51, 0.46, 0.15, 0.025))],
        [_el("text", "スキルカードを選択して", (0.20, 0.46, 0.40, 0.025)), _el("text", "ください", (0.20, 0.49, 0.20, 0.025))],
        [_el("text", "スキルカードを選択して", (0.20, 0.45, 0.60, 0.025)), _el("text", "ください", (0.42, 0.48, 0.16, 0.025))],
    ):
        v_bad = p.View([*reveal_els, *blocker], ts=2.0)
        assert p._single_card_reveal(v_bad, _reveal_state()) is None

    # `_reward_line` also blocks OCR-split `選択して`+`ください` (horizontal, left-aligned, and center-aligned).
    for split_pair in (
        [_el("text", "スキルカードを選択して", (0.20, 0.46, 0.30, 0.025)), _el("text", "ください", (0.51, 0.46, 0.15, 0.025))],
        [_el("text", "スキルカードを選択して", (0.20, 0.46, 0.40, 0.025)), _el("text", "くださ", (0.20, 0.49, 0.20, 0.025))],
        [_el("text", "スキルカードを選択して", (0.20, 0.45, 0.60, 0.025)), _el("text", "ください", (0.42, 0.48, 0.16, 0.025))],
    ):
        v_split = p.View([*split_pair, _el("text", "トークタイムを強化しました", (0.20, 0.75, 0.60, 0.03))], ts=3.0)
        assert p._reward_line(v_split, {"parsed": {}, "recommendation": {"cues": ["を強化しました"]}}) is None

    # `card_change.passive_receipt` and `card_change._has_blocked_control_text` block button("購入する"),
    # button("交換"), button("選択"), and split `選択して`+`ください` (left-aligned and center-aligned).
    from gk.agent import card_change

    centered_split = [
        _el("text", "スキルカードを選択して", (0.20, 0.45, 0.60, 0.025)),
        _el("text", "ください", (0.42, 0.48, 0.16, 0.025)),
    ]
    assert card_change._has_blocked_control_text(p.View(centered_split, ts=10.0))

    change_base = [
        _el("tile", "ステップの基本", (0.367, 0.360, 0.269, 0.170), tile_class="card"),
        _el("text", "楽観的+", (0.413, 0.606, 0.172, 0.025)),
        _el("text", "ステップの基本を楽観的+にチェンジしました", (0.120, 0.757, 0.760, 0.030)),
    ]
    for blocker in (
        [_el("button", "購入する", (0.35, 0.85, 0.30, 0.06), "secondary")],
        [_el("button", "交換", (0.35, 0.85, 0.30, 0.06), "secondary")],
        [_el("button", "選択", (0.35, 0.85, 0.30, 0.06), "secondary")],
        [_el("text", "スキルカードを選択して", (0.20, 0.22, 0.40, 0.025)), _el("text", "ください", (0.20, 0.25, 0.20, 0.025))],
        centered_split,
    ):
        st_chg = p.ProduceState("chg-blk", week=6, plan="センス", idol="葛城リーリヤ【Agitato】", deck=["ステップの基本"])
        assert card_change.passive_receipt(st_chg, p.View([*change_base, *blocker], ts=10.0)) is None

    # 2. Nameless `pitem_popup` toast must NOT emit `wait_reward_transition` if a blocked control (e.g. `決定`) is present.
    for blocked_ctrl in (
        _el("button", "決定", (0.35, 0.85, 0.30, 0.06), "secondary"),
        _el("button", "選択", (0.35, 0.85, 0.30, 0.06), "secondary"),
        _el("text", "選択してください", (0.20, 0.48, 0.60, 0.03)),
    ):
        v_toast_blocked = p.View(
            [
                _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
                _el("button", "300 審査基準", (0.733, 0.029, 0.222, 0.092), "secondary"),
                _el("text", "17/36", (0.444, 0.050, 0.157, 0.029)),
                _el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)),
                _el("text", "集中+1", (0.300, 0.400, 0.130, 0.021)),
                blocked_ctrl,
            ],
            ts=20.0,
        )
        rep_tb = p.scout_scene(v_toast_blocked, p.ProduceState("toast-blk", week=6))
        assert rep_tb["screen"] == "popup_reward"
        assert (rep_tb.get("recommendation") or {}).get("action") != "wait_reward_transition"
        assert rep_tb["planned_tap"] is None


def test_buy_card_reveal_no_double_add_and_repeated_card_popup_without_history():
    # 3a. Post-`confirm_exchange` (`buy_card`) card_popup & shadowed pitem_popup reveal must NOT double-add.
    for shadowed in (False, True):
        els = [
            _el("button", "相談" if not shadowed else "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
            _el("tile", "楽観的", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
            _el("text", "楽観的+", (0.413, 0.606, 0.172, 0.025)),
            _el("button", "楽観的+", (0.106, 0.659, 0.789, 0.045), "primary"),
            _el("text", "元気+3", (0.244, 0.720, 0.130, 0.029)),
            _el("text", "レッスン中1回", (0.120, 0.799, 0.230, 0.025)),
        ]
        if shadowed:
            els.append(_el("text", "授業終了時、", (0.228, 0.359, 0.126, 0.018)))
        v = p.View(els, ts=100.0)
        st = p.ProduceState(
            f"buy-card-{shadowed}",
            week=8,
            plan="センス",
            dry_run=False,
            deck=["ステップの基本", "楽観的+"],
            history=[
                {
                    "week": 8,
                    "ts": 95.0,
                    "screen": "consult",
                    "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "楽観的+"}},
                    "planned_tap": {"label": "交換する"},
                }
            ],
        )
        rep = p.scout_scene(v, st)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"]["receipt_only"] is True
        assert rep["planned_tap"] is not None
        assert st.deck == ["ステップの基本", "楽観的+"]

    # 3b. Unprompted card_popup called twice WITHOUT `history.append` (even at dt==0 and dt>15) must NOT double-add.
    v_unp = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.450, 0.050, 0.150, 0.030)),
            _el("tile", "楽観的", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
            _el("text", "楽観的+", (0.413, 0.606, 0.172, 0.025)),
            _el("button", "楽観的+", (0.106, 0.659, 0.789, 0.045), "primary"),
            _el("text", "レッスン中1回", (0.120, 0.799, 0.230, 0.025)),
        ],
        ts=200.0,
    )
    st_unp = p.ProduceState("unp-no-hist", week=6, plan="センス", dry_run=False, deck=["ステップの基本"])
    p.scout_scene(v_unp, st_unp)
    p.scout_scene(p.View(v_unp.elements, ts=200.0), st_unp)
    p.scout_scene(p.View(v_unp.elements, ts=225.0), st_unp)
    assert st_unp.deck.count("楽観的+") == 1


def test_card_change_repeat_guard_dt0_gt15_and_quoted_receipt():
    from gk.agent import card_change

    # 5a. Quoted prefix in `card_change.receipt()` (`「X」を「Y」にチェンジしました`)
    st_q = p.ProduceState("quoted-chg", week=11, plan="センス", idol="葛城リーリヤ【Agitato】", deck=["ステップの基本", "視線の基本"])
    card_change.remember(st_q, p.View([], ts=1.0), {"action": "confirm_change", "change": "ステップの基本"})
    got_q = card_change.receipt(st_q, p.View([_el("text", "「ステップの基本」を「楽観的+」にチェンジしました！", (0.1, 0.7, 0.8, 0.05))], ts=2.0))
    assert got_q is not None and got_q[1]["replacement"] == "楽観的+"
    assert st_q.deck == ["楽観的+", "視線の基本"]

    # 5b. `passive_receipt` via `scout_scene` with 2-copy deck: repeated calls (no history append, dt==0, dt>15s) NEVER double-replace.
    v_chg = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "36/36", (0.448, 0.050, 0.152, 0.030)),
            _el("tile", "ステップの基本", (0.367, 0.360, 0.269, 0.170), tile_class="card"),
            _el("text", "楽観的+", (0.413, 0.606, 0.172, 0.025)),
            _el("text", "ステップの基本を楽観的+にチェンジしました", (0.120, 0.757, 0.760, 0.030)),
        ],
        ts=300.0,
    )
    st_2c = p.ProduceState("2c-chg", week=6, plan="センス", idol="葛城リーリヤ【Agitato】", dry_run=False, deck=["ステップの基本", "ステップの基本", "視線の基本"])
    r1 = p.scout_scene(v_chg, st_2c)
    assert r1["recommendation"]["outgoing"] == "ステップの基本"
    assert st_2c.deck == ["楽観的+", "ステップの基本", "視線の基本"]

    # Direct repeat without history.append (dt == 0 and dt > 15s)
    r_dt0 = p.scout_scene(p.View(v_chg.elements, ts=300.0), st_2c)
    r_dt20 = p.scout_scene(p.View(v_chg.elements, ts=320.0), st_2c)
    assert r_dt0["recommendation"]["action"] == "wait_reward_transition"
    assert r_dt20["recommendation"]["action"] == "wait_reward_transition"
    assert st_2c.deck == ["楽観的+", "ステップの基本", "視線の基本"]

    # History-appended repeat even with dt == 0 and dt > 15s
    st_2c.history.append({**r1, "week": 6, "ts": 300.0})
    st_2c._last_passive_change = None  # force history path
    r_h0 = p.scout_scene(p.View(v_chg.elements, ts=300.0), st_2c)
    r_h20 = p.scout_scene(p.View(v_chg.elements, ts=320.0), st_2c)
    assert r_h0["recommendation"]["action"] == "wait_reward_transition"
    assert r_h20["recommendation"]["action"] == "wait_reward_transition"
    assert st_2c.deck == ["楽観的+", "ステップの基本", "視線の基本"]


@pytest.mark.parametrize("item_name", [
    "パワーをくれるモノ",
    "もぐもぐ定食",
    "きっちりファン装備",
    "体力自慢の本気",
    "素敵なお仕事",
])
def test_change_pitem_descriptions_never_break_class_card_receipt_or_toast_wait(item_name):
    from gk.exam import produce_master

    raw_items = json.loads((ARCHIVE.parent / "master" / "items.json").read_text())
    lines = next(it["lines"] for it in raw_items if it["name"] == item_name)
    _ = produce_master  # keep offline master check explicit

    # 6a. Lingering P-item lines on `class_card_receipt` (`深呼吸`) must NOT trip `_has_card_action_announcement`.
    class_view = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
            _el("text", "授業終了時", (0.226, 0.358, 0.124, 0.022)),
            *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(lines)],
            _el("tile", "深呼吸", (0.344, 0.421, 0.315, 0.200), tile_class="card"),
            _el("text", "深呼吸", (0.443, 0.620, 0.117, 0.029)),
            _el("text", "深呼吸", (0.428, 0.668, 0.159, 0.028)),
            _el("text", "集中+2", (0.244, 0.713, 0.130, 0.029)),
        ],
        ts=200.0,
    )
    assert not p._has_card_action_announcement(class_view)
    st_cls = p.ProduceState(
        "class-pitem-change",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["アドリブ", "深呼吸"],
        prior_history=[
            {
                "week": 6,
                "ts": 100.0,
                "screen": "card_pick",
                "offer_deck": ["アドリブ"],
                "recommendation": {"action": "confirm_card", "pick": "深呼吸"},
                "planned_tap": {"label": "受け取る"},
            }
        ],
    )
    out_cls = p.scout_scene(class_view, st_cls)
    assert out_cls["screen"] == "popup_reward"
    assert out_cls["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "深呼吸"}
    assert out_cls["planned_tap"] is not None and out_cls["planned_tap"]["label"] == "深呼吸"

    # 6b. Nameless passive P-item trigger toast carrying the item's `チェンジ` description must wait, never tap.
    toast_view = p.View(
        [
            _el("button", "授業", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
            _el("text", "授業終了時、", (0.226, 0.358, 0.124, 0.022)),
            *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(lines)],
        ],
        ts=205.0,
    )
    out_toast = p.scout_scene(toast_view, p.ProduceState("toast-pitem-change", week=6))
    assert out_toast["screen"] == "popup_reward"
    assert out_toast["recommendation"]["action"] == "wait_reward_transition"
    assert out_toast["planned_tap"] is None


def test_bare_mogumogu_teishoku_without_class_end_toast_and_confirm_receipt():
    raw_items = json.loads((ARCHIVE.parent / "master" / "items.json").read_text())
    lines = next(it["lines"] for it in raw_items if it["name"] == "もぐもぐ定食")

    # Bare `もぐもぐ定食` trigger toast OUTSIDE `授業` (no `授業終了時`) must still wait, never tap.
    bare_toast = p.View(
        [
            _el("button", "中間まで", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
            *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(lines)],
        ],
        ts=210.0,
    )
    out_bare = p.scout_scene(bare_toast, p.ProduceState("toast-bare-mogu", week=6))
    assert out_bare["screen"] == "popup_reward"
    assert out_bare["recommendation"]["action"] == "wait_reward_transition"
    assert out_bare["planned_tap"] is None

    # `もぐもぐ定食` WITHOUT `授業終了時` overlapping `深呼吸` receipt must still advance `confirm_card`.
    for hdr in ("授業", "お出かけ"):
        cls_bare = p.View(
            [
                _el("button", hdr, (0.044, 0.029, 0.222, 0.092), "secondary"),
                _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
                _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
                *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(lines)],
                _el("tile", "深呼吸", (0.344, 0.421, 0.315, 0.200), tile_class="card"),
                _el("text", "深呼吸", (0.443, 0.620, 0.117, 0.029)),
                _el("text", "深呼吸", (0.428, 0.668, 0.159, 0.028)),
                _el("text", "集中+2", (0.244, 0.713, 0.130, 0.029)),
            ],
            ts=215.0,
        )
        st_cls = p.ProduceState(
            "cls-bare-mogu",
            week=6,
            idol="葛城リーリヤ【Agitato】",
            dry_run=False,
            deck=["アドリブ", "深呼吸"],
            prior_history=[
                {
                    "week": 6,
                    "ts": 100.0,
                    "screen": "card_pick",
                    "offer_deck": ["アドリブ"],
                    "recommendation": {"action": "confirm_card", "pick": "深呼吸"},
                    "planned_tap": {"label": "受け取る"},
                }
            ],
        )
        out_cls = p.scout_scene(cls_bare, st_cls)
        assert out_cls["screen"] == "popup_reward"
        assert out_cls["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "深呼吸"}
        assert out_cls["planned_tap"] is not None and out_cls["planned_tap"]["label"] == "深呼吸"


def test_supply_passive_trigger_toasts_and_genuine_gifts_and_muga_split():
    raw_items = json.loads((ARCHIVE.parent / "master" / "items.json").read_text())

    # 1. `獲得時` passive P-item toasts under 活動支給 / 差し入れ must wait, while real gift boxes still tap.
    for item_name in ("もぐもぐ定食", "お残しにんじん", "ピークタイムフラッグ"):
        lines = next(it["lines"] for it in raw_items if it["name"] == item_name)
        for hdr in ("活動支給", "差し入れ"):
            v = p.View(
                [
                    _el("button", hdr, (0.044, 0.029, 0.222, 0.092), "secondary"),
                    _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
                    _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
                    *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(lines)],
                ],
                ts=225.0,
            )
            out = p.scout_scene(v, p.ProduceState("supply-toast", week=6))
            assert out["screen"] == "popup_reward"
            assert out["recommendation"]["action"] == "wait_reward_transition"
            assert out["planned_tap"] is None

    for hdr in ("活動支給", "差し入れ"):
        for banner in ("Pドリンク獲得", "スキルカード獲得", "Pアイテム獲得"):
            v_gift = p.View(
                [
                    _el("button", hdr, (0.044, 0.029, 0.222, 0.092), "secondary"),
                    _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
                    _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
                    _el("text", banner, (0.250, 0.480, 0.500, 0.040)),
                ],
                ts=226.0,
            )
            out_gift = p.scout_scene(v_gift, p.ProduceState("supply-gift", week=6))
            assert out_gift["screen"] == "popup_reward"
            assert out_gift["planned_tap"] is not None
            assert out_gift["planned_tap"]["label"] == banner

    # 2. Split-line `初星ホエイプロテインを獲得` + `Pポイント+40` (`無我の境地`) never triggers passive P-point dismissal.
    muga_lines = ["授業・営業終了時、ダンスが700以上の場合、", "初星ホエイプロテインを獲得", "Pポイント+40", "（プロデュース中2回）"]
    assert not p._has_passive_word("初星ホエイプロテインを獲得Pポイント+40")
    assert p._has_passive_word("獲得Pポイント+40")
    for hdr in ("授業", "お出かけ", "活動支給", "差し入れ", "中間まで"):
        v_muga = p.View(
            [
                _el("button", hdr, (0.044, 0.029, 0.222, 0.092), "secondary"),
                _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
                _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
                *[_el("text", ln, (0.200, 0.380 + i * 0.022, 0.650, 0.020)) for i, ln in enumerate(muga_lines)],
            ],
            ts=220.0,
        )
        assert not any(p._has_passive_word(t) for t in p._announcement_texts(v_muga))
        assert p._reward_line(v_muga, {"parsed": {}, "recommendation": {"cues": ["pitem_popup"]}}) is None
        out_muga = p.scout_scene(v_muga, p.ProduceState("muga-toast", week=6))
        assert out_muga["screen"] == "popup_reward"
        assert out_muga["recommendation"]["action"] == "wait_reward_transition"
        assert out_muga["planned_tap"] is None


def test_confirmed_card_reveal_rejects_degraded_multi_option_and_allows_card_prose():
    def _state(pick_name: str) -> p.ProduceState:
        return p.ProduceState(
            "reveal-guard",
            campaign_origin="origin",
            week=6,
            idol="葛城リーリヤ【Agitato】",
            dry_run=False,
            deck=["アピールの基本", pick_name],
            prior_history=[
                {
                    "week": 6,
                    "ts": 100.0,
                    "screen": "card_pick",
                    "offer_deck": ["アピールの基本"],
                    "recommendation": {"action": "confirm_card", "pick": pick_name},
                    "planned_tap": {"label": "受け取る"},
                }
            ],
        )

    # 3a. Degraded 2-option `card_pick` (only 1 card tile detected) must stay `card_pick`.
    v_degraded = p.View(
        [
            _el("button", "中間まで", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("button", "300 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "39/45", (0.411, 0.050, 0.189, 0.029)),
            _el("text", "スキルカード獲得", (0.350, 0.220, 0.300, 0.030)),
            _el("tile", "深呼吸", (0.180, 0.420, 0.280, 0.200), tile_class="card"),
            _el("text", "深呼吸", (0.220, 0.630, 0.200, 0.030)),
            _el("text", "楽観的", (0.580, 0.630, 0.200, 0.030)),
            _el("text", "獲得", (0.420, 0.850, 0.160, 0.040)),
        ],
        ts=230.0,
    )
    assert p._confirmed_card_reveal_result(v_degraded, _state("深呼吸"), {"parsed": {}}) is None
    out_deg = p.scout_scene(v_degraded, _state("深呼吸"))
    assert out_deg["screen"] == "card_pick"

    # Also reject when cp.candidates contains > 1 unique card even without bottom controls.
    v_two_cands = p.View(
        [
            _el("button", "中間まで", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("tile", "深呼吸", (0.180, 0.420, 0.280, 0.200), tile_class="card"),
            _el("text", "深呼吸", (0.220, 0.630, 0.200, 0.030)),
        ],
        ts=231.0,
    )
    cp_two = p.CardPickScreen(
        candidates=[
            p.OfferCandidate("深呼吸", "深呼吸", 1.0, (0.32, 0.52), (0.18, 0.42, 0.28, 0.20), v_two_cands.elements[1]),
            p.OfferCandidate("楽観的", "楽観的", 1.0, (0.68, 0.52), (0.54, 0.42, 0.28, 0.20), v_two_cands.elements[1]),
        ]
    )
    assert p._confirmed_card_reveal_result(v_two_cands, _state("深呼吸"), {"parsed": {}}, cp=cp_two) is None

    # 3b. Legitimate single-card reveal whose own effect prose contains `パラメータ+13` (`飛躍`) still advances.
    v_hiyaku = p.View(
        [
            _el("button", "中間まで", (0.044, 0.029, 0.222, 0.092), "secondary"),
            _el("tile", "飛躍", (0.350, 0.220, 0.300, 0.200), tile_class="card"),
            _el("text", "飛躍", (0.350, 0.480, 0.300, 0.040)),
            _el("button", "飛躍", (0.300, 0.560, 0.400, 0.050), "primary"),
            _el("text", "好調+2", (0.350, 0.650, 0.300, 0.030)),
            _el("text", "パラメータ+13", (0.350, 0.700, 0.300, 0.030)),
            _el("text", "レッスン中1回", (0.350, 0.750, 0.300, 0.030)),
        ],
        ts=232.0,
    )
    res_hiyaku = p._confirmed_card_reveal_result(v_hiyaku, _state("飛躍"), {"parsed": {}})
    assert res_hiyaku is not None
    assert res_hiyaku["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "飛躍"}
    assert res_hiyaku["planned_tap"]["label"] == "飛躍"
