"""Sparse archived observations, real Produce loop and guards, inert local transport."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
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

    _pre_tap_thumb = None

    async def _wait_non_blank(self, *_a, **_kw):
        return None, None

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


def test_w6_blank_tile_receipt_requires_both_titles_and_confirmation():
    source = segment("135100")
    state = p.ProduceState.from_dict(source)
    state.history = source["history"][:17]
    view, _ = saved(CLASS + "23582")
    assert not view.all("tile")[0].text
    result = asyncio.run(p._scout_live_scene(SimpleNamespace(), view, state, 4, p.ProduceGuard()))
    assert result["screen"] == "popup_reward"
    assert result["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "楽観的+"}
    assert result["planned_tap"]["label"] == "楽観的+"
    assert state.deck == source["deck"]


@pytest.mark.parametrize("fault", ["missing tile name", "different tile", "stale receipt", "no confirmation"])
def test_w6_unverified_receipt_never_becomes_an_event_choice(fault):
    source = segment("135100")
    state = p.ProduceState.from_dict(source)
    state.history = source["history"][:17]
    view, _ = saved(CLASS + "21280")
    if fault == "missing tile name":
        view, _ = saved(CLASS + "23582")
        # A blank tile is verified by two matching titles (Wave 47E). Lose one to remove corroboration.
        assert not view.all("tile")[0].text
        view.elements.remove(view.find("楽観的+", ("text",)))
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


@pytest.mark.usefixtures("rebind_archived_memories")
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
        assert st_cls.deck == ["アドリブ", "深呼吸"]
        incomplete = deepcopy(cls_bare)
        incomplete.elements.remove(incomplete.find("深呼吸", ("text",)))
        assert p.scout_scene(incomplete, st_cls)["planned_tap"] is None
        st_cls.prior_history.clear()
        assert p.scout_scene(cls_bare, st_cls)["planned_tap"] is None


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


def _scene_119_view(ts: float = 1797526015.1737173) -> p.View:
    return p.View(
        [
            p.El("dialog", (0.0, 0.8896, 1.0, 0.1104), ""),
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "630", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("button", "P 100 70", (0.0815, 0.4823, 0.1926, 0.025), "secondary"),
            _el("button", "50", (0.2963, 0.4823, 0.1926, 0.025), "secondary"),
            _el("button", "100", (0.5111, 0.4823, 0.1926, 0.025), "secondary"),
            _el("button", "110", (0.7259, 0.4823, 0.1926, 0.025), "secondary"),
            p.El("icon", (0.1333, 0.5573, 0.0889, 0.0771), "SALE"),
            _el("button", "P 50 35", (0.0815, 0.6271, 0.1926, 0.025), "secondary"),
            _el("button", "50", (0.2907, 0.6271, 0.2037, 0.025), "secondary"),
            _el("button", "50", (0.5111, 0.6271, 0.1926, 0.025), "secondary"),
            _el("button", "100", (0.7259, 0.6271, 0.1926, 0.025), "secondary"),
            _el("button", "持っているスキルカードの強化や削除ができます。", (0.1296, 0.6813, 0.7407, 0.0375), "secondary"),
            _el("button", "強化 100", (0.0741, 0.7292, 0.413, 0.0563), "primary"),
            _el("button", "削除 100", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "あと1回", (0.0815, 0.8063, 0.1407, 0.025), "primary"),
            _el("button", "リフレッシュ", (0.0278, 0.8313, 0.2519, 0.0312), "secondary"),
            _el("button", "交換ずる", (0.3352, 0.8187, 0.3296, 0.0583), "primary"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
            _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
            _el("text", "22/36", (0.4519, 0.0396, 0.1481, 0.0292)),
            _el("text", "アイスコーヒー", (0.2852, 0.1354, 0.2778, 0.0302)),
            _el("text", "集中+3", (0.3426, 0.1708, 0.1315, 0.0312)),
            _el("text", "SALE", (0.1389, 0.4688, 0.0796, 0.0177)),
            _el("tile", "アイスコーヒ一", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="drink"),
            _el("tile", "ビタミンドリンク", (0.5185, 0.5208, 0.1778, 0.1), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5208, 0.1778, 0.1), tile_class="drink"),
            _el("tile", "アイスコーヒ一", (0.3037, 0.5208, 0.1778, 0.1), tile_class="drink"),
            _el("tile", "烏龍茶", (0.0907, 0.5208, 0.1759, 0.099), tile_class="drink"),
            _el("tile", "意地", (0.7333, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "気合十分！", (0.5185, 0.376, 0.1778, 0.1), tile_class="card"),
            _el("tile", "パンプアップ", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "立ち位置チェック", (0.3037, 0.376, 0.1778, 0.1), tile_class="card"),
        ],
        ts=ts,
    )


def _scene_123_view(ts: float = 1797526055.127163) -> p.View:
    return p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "-50", (0.2352, 0.075, 0.1519, 0.0292), "secondary"),
            _el("button", "P", (0.3907, 0.074, 0.2204, 0.0323), "dim"),
            p.El("icon", (0.1296, 0.5563, 0.087, 0.0781), "SALE"),
            _el("button", "50", (0.0833, 0.6271, 0.1926, 0.026), "dim"),
            _el("button", "アイスコーヒ", (0.1056, 0.6594, 0.7889, 0.0448), "secondary"),
            _el("button", "集中+3", (0.1019, 0.7031, 0.7981, 0.049), "secondary"),
            _el("button", "100", (0.7093, 0.749, 0.1926, 0.0208), "dim"),
            _el("button", "あと1回", (0.0815, 0.8063, 0.1407, 0.025), "dim"),
            _el("button", "リフレッシュ", (0.0259, 0.8313, 0.2537, 0.0312), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
            _el("text", "22/36", (0.45, 0.0385, 0.15, 0.0292)),
            _el("text", "580", (0.5111, 0.0719, 0.0981, 0.0302)),
            _el("text", "アイスコーヒー", (0.2852, 0.1354, 0.2778, 0.0302)),
            _el("text", "集中+3", (0.35, 0.174, 0.1222, 0.026)),
            _el("text", "SALE", (0.1389, 0.4688, 0.0759, 0.0187)),
            _el("text", "P", (0.0981, 0.4865, 0.0222, 0.0146)),
            _el("text", "100", (0.1259, 0.4865, 0.0574, 0.0156)),
            _el("text", "110", (0.8074, 0.4844, 0.063, 0.0198)),
            _el("text", "P", (0.0926, 0.6302, 0.0315, 0.0177)),
            _el("text", "100", (0.7981, 0.6281, 0.0741, 0.0229)),
            _el("text", "🌟", (0.1093, 0.749, 0.0333, 0.0187)),
            _el("text", "強化", (0.1667, 0.7438, 0.1519, 0.0292)),
            _el("text", "100", (0.3407, 0.7469, 0.0778, 0.0219)),
            _el("text", "削除", (0.6056, 0.7438, 0.1056, 0.0292)),
            _el("tile", "アイスコーヒ一", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5208, 0.1778, 0.099), tile_class="drink"),
            _el("tile", "意地", (0.7333, 0.3771, 0.1778, 0.099), tile_class="card"),
            _el("tile", "パンプアップ", (0.0907, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "烏龍茶", (0.0907, 0.5219, 0.1722, 0.0979), tile_class="drink"),
        ],
        ts=ts,
    )


def _archive_scene_by_image(run_id: str, image_file: str) -> tuple[p.View, dict] | None:
    ev_path = ARCHIVE / "evidence" / run_id / "events.jsonl"
    if not ev_path.is_file():
        return None
    for ln in ev_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        row = json.loads(ln)
        if row.get("event") == "scene" and (row.get("image") or {}).get("file") == image_file:
            return p._as_view(row["scene"]), row
    return None


def test_consult_drink_reveal_button_banner_20261217_164104_and_resume_replay(tmp_path, monkeypatch):
    from unittest.mock import patch
    from gk.agent import terminal

    # 1. Exact `20261217-164104` `scene-123` elements (`button(secondary, 'アイスコーヒ')` + `button(secondary, '集中+3')`,
    #    dimmed `交換する`/`終了`) match in `_consult_purchase_receipt` and `scout_scene`.
    confirm_ts = 1797526053.3348773
    prior_confirm = {
        "ts": confirm_ts,
        "step": 71,
        "screen": "consult",
        "week": 8,
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_drink",
                "target": "アイスコーヒー",
                "slot": [4, 6],
                "price": 50,
            }
        },
        "planned_tap": {"label": "交換"},
    }
    views_to_check = [_scene_123_view()]
    run_id = "20261217-164104-初-legend-葛城リーリヤ_Agitato_"
    for img_name in ("scene-123.png", "scene-124.png", "scene-125.png", "scene-126.png"):
        loaded = _archive_scene_by_image(run_id, img_name)
        if loaded is not None:
            views_to_check.append(loaded[0])

    for v in views_to_check:
        st = p.ProduceState(
            "w8-drink-receipt",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
            week=8,
            p_points=580,
            drinks=["初星ホエイプロテイン", "ビタミンドリンク", "アイスコーヒー"],
            prior_history=[deepcopy(prior_confirm)],
        )
        got = p._consult_purchase_receipt(v, st)
        assert got is not None
        assert got[0].text == "アイスコーヒ" and got[1] == "アイスコーヒー" and got[2] == "buy_drink"
        rep = p.scout_scene(v, st)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "drink": "アイスコーヒー"}
        assert rep["planned_tap"] is not None and rep["planned_tap"]["label"] == "アイスコーヒ"
        assert st.drinks == ["初星ホエイプロテイン", "ビタミンドリンク", "アイスコーヒー"]
        assert st.p_points == 580

    # 2. Self-contained synthetic `resume_campaign` replay on `scene-123` -> `scene-124` -> returned shop:
    #    verifies `_consult_purchase_receipt` resume replays `slot=[4, 6]` + `cancel_upgrade`, clears stale pending
    #    fields, taps `'アイスコーヒ'` once, and never double-adds or double-deducts.
    def _build_lineage_and_play(root_dir: Path, source_run_id: str, s1: p.View, s2: p.View, s_after: p.View):
        seen_states = []
        orig_scout = p.scout_scene

        def spy_scout(view, state, **kwargs):
            seen_states.append((list(state.consult_bought_slots), set(state.consult_skip_actions),
                                state.consult_pending_confirm, state.consult_upgrade_request))
            return orig_scout(view, state, **kwargs)

        monkeypatch.setattr(p, "scout_scene", spy_scout)
        r = FakeProduceRun(
            [s1, s2, s_after],
            args={
                "idol": "葛城リーリヤ【Agitato】",
                "scenario": "初",
                "difficulty": "legend",
                "resume_campaign": source_run_id,
                "dry_run": "0",
                "deals": "4",
                "max_steps": "2",
            },
            data_dir=root_dir,
        )
        with patch.object(terminal, "shop", return_value=([], None, [])):
            out = asyncio.run(p.produce_play(r))
        assert "reached max_steps=2" in out
        return r, seen_states

    syn_root = tmp_path / "syn_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_origin = "20261217-113652-初-legend-葛城リーリヤ_Agitato_"
    syn_parent = "20261217-164104-初-legend-葛城リーリヤ_Agitato_"
    base_st = p.ProduceState(
        run_id=syn_origin,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=8,
        p_points=630,
        drinks=["初星ホエイプロテイン", "ビタミンドリンク"],
        campaign_origin=syn_origin,
        terminal_version=1,
        started_at=1797507500.0,
        updated_at=1797525000.0,
        history=[{"ts": 1797507510.0, "step": 1, "week": 1, "screen": "week_schedule"}],
    )
    (syn_runs / f"{syn_origin}.json").write_text(json.dumps(base_st.to_dict()), encoding="utf-8")
    parent_st = p.ProduceState(
        run_id=syn_parent,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=8,
        p_points=580,
        drinks=["初星ホエイプロテイン", "ビタミンドリンク", "アイスコーヒー"],
        campaign_origin=syn_origin,
        campaign_parent=syn_origin,
        campaign_sources=[syn_origin],
        terminal_version=1,
        started_at=1797525664.0,
        updated_at=1797526061.0,
        history=[
            {
                "ts": confirm_ts - 10.0,
                "step": 67,
                "week": 8,
                "screen": "upgrade_pick",
                "recommendation": {"action": "cancel_upgrade"},
                "planned_tap": {"label": "キャンセル"},
            },
            deepcopy(prior_confirm),
        ],
    )
    (syn_runs / f"{syn_parent}.json").write_text(json.dumps(parent_st.to_dict()), encoding="utf-8")
    s123 = _scene_123_view(1797526055.127163)
    s124 = _scene_123_view(1797526056.8008444)
    s_shop = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "580", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3352, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=1797526060.0,
    )
    r_syn, seen_syn = _build_lineage_and_play(syn_root, syn_parent, s123, s124, s_shop)
    assert [t[0] for t in r_syn.taps] == ["アイスコーヒ", "終了"]
    assert seen_syn[0] == ([[4, 6]], {"upgrade"}, None, None)
    saved_syn_path = next(f for f in syn_runs.glob("*.json") if f.stem not in (syn_origin, syn_parent))
    saved_syn = json.loads(saved_syn_path.read_text(encoding="utf-8"))
    assert saved_syn["p_points"] == 580
    assert saved_syn["drinks"] == ["初星ホエイプロテイン", "ビタミンドリンク", "アイスコーヒー"]
    assert saved_syn["history"][0]["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "drink": "アイスコーヒー",
    }

    # 3. Exact archived `20261217-164104` `resume_campaign` replay when present in `CONFIG.data`.
    src_run = ARCHIVE / "runs" / f"{run_id}.json"
    if src_run.is_file() and (ARCHIVE / "evidence" / run_id / "events.jsonl").is_file():
        src_data = json.loads(src_run.read_text(encoding="utf-8"))
        if all((ARCHIVE / "runs" / f"{sid}.json").is_file() for sid in src_data["campaign_sources"]):
            arch_root = tmp_path / "arch_resume"
            arch_runs = p.runs_dir(arch_root)
            for sid in [*src_data["campaign_sources"], run_id]:
                src = ARCHIVE / "runs" / f"{sid}.json"
                (arch_runs / src.name).symlink_to(src.resolve())
            a123 = _archive_scene_by_image(run_id, "scene-123.png")[0]
            a124 = _archive_scene_by_image(run_id, "scene-124.png")[0]
            a_shop = p.View(list(s_shop.elements), ts=a124.ts + 2.0)
            r_arch, seen_arch = _build_lineage_and_play(arch_root, run_id, a123, a124, a_shop)
            assert [t[0] for t in r_arch.taps] == ["アイスコーヒ", "終了"]
            assert seen_arch[0][0] == [[4, 6]]
            assert seen_arch[0][2] is None and seen_arch[0][3] is None
            saved_arch_path = next(
                f for f in arch_runs.glob("*.json") if f.stem not in (*src_data["campaign_sources"], run_id)
            )
            saved_arch = json.loads(saved_arch_path.read_text(encoding="utf-8"))
            assert saved_arch["p_points"] == 580
            assert saved_arch["drinks"] == ["初星ホエイプロテイン", "ビタミンドリンク", "アイスコーヒー"]
            assert saved_arch["history"][0]["recommendation"]["receipt_only"] is True


def test_consult_receipt_warm_primary_bottle_collision_and_one_line_card_reveal_plus_historical():
    # 1. Warm `primary`-banner drink reveal + shelf bottle label collision (`初星水` at y=0.57 ignored).
    warm_drink = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "初星水", (0.09, 0.56, 0.17, 0.03)),
            _el("button", "初星水", (0.09, 0.56, 0.17, 0.03), "dim"),
            _el("button", "アイスコーヒ", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("button", "集中+3", (0.1019, 0.7031, 0.7981, 0.049), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
        ],
        ts=200.0,
    )
    st_drink = p.ProduceState(
        "warm-drink",
        week=8,
        p_points=580,
        drinks=["アイスコーヒー"],
        history=[
            {
                "week": 8,
                "ts": 195.0,
                "screen": "consult",
                "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": "buy_drink", "target": "アイスコーヒー"}},
                "planned_tap": {"label": "交換"},
            }
        ],
    )
    got_d = p._consult_purchase_receipt(warm_drink, st_drink)
    assert got_d is not None and got_d[0].text == "アイスコーヒ" and got_d[1] == "アイスコーヒー"

    # Another `primary` button besides the drink title must still reject.
    warm_drink_bad = deepcopy(warm_drink)
    warm_drink_bad.elements.append(_el("button", "強化 100", (0.0741, 0.7292, 0.413, 0.0563), "primary"))
    assert p._consult_purchase_receipt(warm_drink_bad, st_drink) is None

    # 2. 1-line `buy_card` reveal leaving dimmed `交換する` and `button(secondary)` effect box.
    one_line_card = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("tile", "アピールの基本", (0.3667, 0.4375, 0.2685, 0.1719), tile_class="card"),
            _el("button", "アピールの基本", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("button", "パラメータ+9", (0.1019, 0.7031, 0.7981, 0.049), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
        ],
        ts=210.0,
    )
    st_card = p.ProduceState(
        "one-line-card",
        week=8,
        p_points=580,
        deck=["アピールの基本"],
        history=[
            {
                "week": 8,
                "ts": 205.0,
                "screen": "consult",
                "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "アピールの基本"}},
                "planned_tap": {"label": "交換"},
            }
        ],
    )
    got_c = p._consult_purchase_receipt(one_line_card, st_card)
    assert got_c is not None and got_c[0].text == "アピールの基本" and got_c[1] == "アピールの基本" and got_c[2] == "buy_card"

    # Active (`primary`) `交換する` or `強化 100` must still reject the card reveal.
    active_exchange = deepcopy(one_line_card)
    active_exchange.find("交換する").state = "primary"
    assert p._consult_purchase_receipt(active_exchange, st_card) is None

    # 3. Historical replay checks across `20261215-*` archives when available.
    for run_id, img_name, item_kind, target in (
        ("20261215-055147-初-legend-葛城リーリヤ_Agitato_", "scene-000.png", "buy_drink", "厳選初星マキアート"),
        ("20261215-065826-初-legend-葛城リーリヤ_Agitato_", "scene-000.png", "buy_card", "魅惑の視線"),
        ("20261215-065826-初-legend-葛城リーリヤ_Agitato_", "scene-012.png", "buy_drink", "厳選初星マキアート"),
        ("20261215-072615-初-legend-葛城リーリヤ_Agitato_", "scene-010.png", "buy_card", "一発勝負+"),
    ):
        loaded = _archive_scene_by_image(run_id, img_name)
        if loaded is None:
            continue
        v_hist, row_hist = loaded
        wk = int(row_hist.get("week") or 17)
        st_hist = p.ProduceState(
            f"hist-{img_name}",
            week=wk,
            plan="センス",
            dry_run=False,
            deck=[target],
            drinks=[target],
            prior_history=[
                {
                    "week": wk,
                    "ts": v_hist.ts - 2.0,
                    "screen": "consult",
                    "recommendation": {"best": {"kind": "confirm_exchange", "item_kind": item_kind, "target": target}},
                    "planned_tap": {"label": "交換"},
                }
            ],
        )
        rep_hist = p.scout_scene(v_hist, st_hist)
        assert rep_hist["screen"] == "popup_reward"
        assert rep_hist["recommendation"]["receipt_only"] is True
        assert rep_hist["planned_tap"] is not None

    loaded_flash = _archive_scene_by_image("20261215-065349-初-legend-葛城リーリヤ_Agitato_", "scene-007.png")
    if loaded_flash is not None:
        v_flash, _ = loaded_flash
        st_flash = p.ProduceState(
            "hist-flash",
            week=17,
            plan="センス",
            dry_run=False,
            p_points=220,
            terminal_version=1,
            campaign_origin="orig",
            deck=["魅惑の視線"],
            prior_history=[
                {
                    "week": 17,
                    "ts": v_flash.ts - 1.75,
                    "screen": "consult",
                    "recommendation": {
                        "best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "魅惑の視線", "price": 100}
                    },
                    "planned_tap": {"label": "交換"},
                }
            ],
        )
        rep_flash = p.scout_scene(v_flash, st_flash)
        assert rep_flash["recommendation"] == {"action": "wait_shop_transition", "reason": "awaiting 相談 purchase reveal"}
        assert rep_flash["planned_tap"] is None
        assert st_flash.p_points == 220


def test_consult_tap_exchange_dakuten_and_transition_linger_guards(tmp_path, monkeypatch):
    from unittest.mock import patch
    from gk.agent import terminal

    # 1. Exact `20261217-164104` `scene-119`: `parse_consult_screen` maps `交換ずる` -> `confirm_el`.
    v119 = _scene_119_view()
    loaded_119 = _archive_scene_by_image("20261217-164104-初-legend-葛城リーリヤ_Agitato_", "scene-119.png")
    views_119 = [v119] + ([loaded_119[0]] if loaded_119 is not None else [])
    for v in views_119:
        cs = p.parse_consult_screen(v)
        assert cs.confirm_el is not None and cs.confirm_el.text == "交換ずる"
        assert cs.to_dict()["has_confirm"] is True
        assert cs.to_dict()["confirm_enabled"] is True

    # 2. `scene-119` 0.453s after `tap_exchange` returns `wait_shop_transition` without calling `terminal.shop`
    #    or tapping `強化 100`; expiry after > 6.0s clears `consult_pending_confirm`.
    st = p.ProduceState(
        "pending-confirm",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=8,
        p_points=630,
        terminal_version=1,
        campaign_origin="orig",
    )
    pending_ts = v119.ts - 0.453
    st.consult_pending_confirm = {
        "kind": "tap_exchange",
        "item_kind": "buy_drink",
        "target": "アイスコーヒー",
        "slot": [4, 6],
        "price": 50,
        "ts": pending_ts,
    }
    with patch.object(terminal, "shop", side_effect=AssertionError("must NOT re-simulate on pre-modal frame")):
        rep_wait = p.scout_scene(v119, st)
    assert rep_wait["screen"] == "consult"
    assert rep_wait["recommendation"] == {"action": "wait_shop_transition", "reason": "awaiting 相談 confirmation modal"}
    assert rep_wait["planned_tap"] is None
    assert st.consult_pending_confirm is not None and st.p_points == 630

    v119_expired = _scene_119_view(ts=pending_ts + 6.5)
    for e in v119_expired.elements:
        if e.text == "交換ずる":
            e.state = "dim"
    with patch.object(terminal, "shop", return_value=([], None, [])) as mocked_shop:
        rep_exp = p.scout_scene(v119_expired, st)
    assert st.consult_pending_confirm is None
    assert mocked_shop.call_count == 1
    assert rep_exp["recommendation"]["best"]["kind"] == "exit"
    assert rep_exp["planned_tap"] is not None and rep_exp["planned_tap"]["label"] == "終了"

    # 3. Pre-reveal `confirm_exchange` flash (`cs.p_points > st.p_points` within 4.0s) returns `wait_shop_transition`
    #    and preserves debited `st.p_points`.
    st_flash = p.ProduceState(
        "syn-flash",
        week=8,
        p_points=580,
        terminal_version=1,
        campaign_origin="orig",
        history=[
            {
                "week": 8,
                "ts": v119.ts - 1.5,
                "screen": "consult",
                "recommendation": {
                    "best": {"kind": "confirm_exchange", "item_kind": "buy_drink", "target": "アイスコーヒー", "price": 50}
                },
                "planned_tap": {"label": "交換"},
            }
        ],
    )
    with patch.object(terminal, "shop", side_effect=AssertionError("must NOT re-simulate on pre-reveal flash")):
        rep_flash = p.scout_scene(v119, st_flash)
    assert rep_flash["recommendation"] == {"action": "wait_shop_transition", "reason": "awaiting 相談 purchase reveal"}
    assert rep_flash["planned_tap"] is None
    assert st_flash.p_points == 580

    # 4. Post-`upgrade`/`delete`/`exit` linger within 2.5s returns `wait_shop_transition`, and clears after > 2.5s.
    shop_plain = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "580", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("button", "強化 100", (0.0741, 0.7292, 0.413, 0.0563), "primary"),
            _el("button", "削除 100", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=500.0,
    )
    for bkind in ("upgrade", "delete", "exit"):
        st_tr = p.ProduceState(
            f"tr-{bkind}",
            week=8,
            p_points=580,
            history=[
                {
                    "week": 8,
                    "ts": 499.0,
                    "screen": "consult",
                    "recommendation": {"best": {"kind": bkind, "target": "視線の基本", "price": 100}},
                    "planned_tap": {"label": "強化 100"},
                }
            ],
        )
        rep_tr = p.scout_scene(shop_plain, st_tr)
        assert rep_tr["recommendation"] == {
            "action": "wait_shop_transition",
            "reason": f"awaiting 相談 {bkind} transition",
        }
        assert rep_tr["planned_tap"] is None
        rep_tr_after = p.scout_scene(p.View(shop_plain.elements, ts=502.0), st_tr)
        assert rep_tr_after["recommendation"].get("action") != "wait_shop_transition"

    # 5. End-to-end `produce_play`: `wait_shop_transition` uses `UNKNOWN_HUD_MAX_RETRIES` (> 4 waits without stopping),
    #    and `bkind == "exit"` clears any stale `consult_pending_confirm`.
    now_box = [1000.0]
    monkeypatch.setattr(p, "time", SimpleNamespace(time=lambda: now_box[0]))

    async def _noop_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(p.asyncio, "sleep", _noop_sleep)

    tap_ex_view = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "630", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("text", "アイスコーヒー", (0.2852, 0.1354, 0.2778, 0.0302)),
            _el("tile", "アイスコーヒ一", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="drink"),
            _el("tile", "アイスコーヒ一", (0.3037, 0.5208, 0.1778, 0.1), tile_class="drink"),
            _el("button", "50", (0.2907, 0.6271, 0.2037, 0.025), "secondary"),
            _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "primary"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=1000.0,
    )
    confirm_modal = p.View(
        [
            p.El("dialog", (0.037, 0.469, 0.926, 0.438), "交換確認"),
            _el("button", "交換確認", (0.037, 0.469, 0.767, 0.049), "dim"),
            _el("text", "Pポイントを使用して交換しますか？", (0.067, 0.544, 0.561, 0.025)),
            _el("button", "キャンセル", (0.126, 0.875, 0.356, 0.062), "secondary"),
            _el("button", "交換", (0.518, 0.877, 0.356, 0.058), "primary"),
        ],
        ts=1005.0,
    )
    wait_frames = [_scene_119_view(ts=1000.5 + 0.5 * i) for i in range(5)]  # 5 settling waits > NO_PLANNED_TAP_MAX_STREAK(4)
    r_flow = FakeProduceRun(
        [tap_ex_view, *wait_frames, confirm_modal],
        args={"dry_run": "0", "plan": "センス", "max_steps": "7"},
        data_dir=tmp_path / "wait_transition_flow",
    )
    orig_scene = r_flow.scene

    async def advancing_scene(want=lambda v: True, what: str = "the screen", timeout: float = 12.0):
        v = await orig_scene(want, what, timeout)
        now_box[0] = v.ts
        return v

    r_flow.scene = advancing_scene
    out_flow = asyncio.run(p.produce_play(r_flow))
    assert "reached max_steps=7" in out_flow
    assert [t[0] for t in r_flow.taps] == ["交換する", "交換"]

    # When `tap_exchange` expires (>6.0s) and `exit` executes in `produce_play`, `consult_pending_confirm` is cleared.
    seen_pending = []
    orig_scout_clr = p.scout_scene

    def spy_pending(view, state, **kwargs):
        seen_pending.append(deepcopy(state.consult_pending_confirm))
        return orig_scout_clr(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", spy_pending)
    exit_only = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "630", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=1007.0,
    )
    r_clr = FakeProduceRun(
        [tap_ex_view, exit_only, p.View(list(exit_only.elements), ts=1010.0)],
        args={"dry_run": "0", "plan": "センス", "max_steps": "3"},
        data_dir=tmp_path / "clear_pending_on_exit",
    )
    orig_clr_scene = r_clr.scene

    async def advancing_clr(want=lambda v: True, what: str = "the screen", timeout: float = 12.0):
        v = await orig_clr_scene(want, what, timeout)
        now_box[0] = v.ts
        return v

    r_clr.scene = advancing_clr
    asyncio.run(p.produce_play(r_clr))
    assert seen_pending[1] is not None and seen_pending[1]["ts"] == 1000.0
    assert seen_pending[2] is None
    assert [t[0] for t in r_clr.taps] == ["交換する", "終了", "終了"]
    monkeypatch.setattr(p, "scout_scene", orig_scout_clr)

    # Contrast: `wait_shop` (not `wait_shop_transition`) still stops at `NO_PLANNED_TAP_MAX_STREAK = 4`.
    unverified_modal_frames = [
        p.View(list(confirm_modal.elements), ts=1100.0 + i) for i in range(p.NO_PLANNED_TAP_MAX_STREAK)
    ]
    r_stop = FakeProduceRun(
        unverified_modal_frames,
        args={"dry_run": "0", "plan": "センス", "max_steps": "6"},
        data_dir=tmp_path / "wait_shop_stops_at_4",
    )
    # Force `campaign_origin` via scout_scene so `confirm_modal` without `consult_pending_confirm` emits `wait_shop`.
    saved_probe = p.ProduceState("unverified", campaign_origin="orig", week=8, p_points=630)
    assert p.scout_scene(confirm_modal, saved_probe)["recommendation"]["action"] == "wait_shop"
    orig_scout = p.scout_scene

    def scout_with_origin(view, state, **kwargs):
        state.campaign_origin = "orig"
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", scout_with_origin)
    out_stop = asyncio.run(p.produce_play(r_stop))
    assert f"had no planned tap {p.NO_PLANNED_TAP_MAX_STREAK} times" in out_stop
    assert r_stop.taps == []


def test_resume_campaign_20261217_173200_paid_upgrade_pick_preview_to_consult(tmp_path, monkeypatch):
    """Full `resume_campaign` replay of `20261217-173200` parked paid `upgrade_pick` preview:
    restores `consult_upgrade_request` (`phase="preview"`) and `consult_bought_slots=[[4, 6]]`,
    passes live `ProduceGuard` on `preview_upgrade` and `pay_upgrade` modal, suppresses popup double-upgrade,
    and returns to `相談` with `p_points=480`, `consult_upgrade_count=1`, and `魅惑のパフォーマンス+` in `deck`.
    """
    from gk.agent import terminal, upgrade_receipt

    target_id = "20261217-173200-初-legend-葛城リーリヤ_Agitato_"
    run_file = ARCHIVE / "runs" / f"{target_id}.json"
    ev_file = ARCHIVE / "evidence" / target_id / "events.jsonl"
    if not run_file.is_file() or not ev_file.is_file():
        pytest.skip("requires archived 20261217-173200 run and evidence")

    run_data = json.loads(run_file.read_text(encoding="utf-8"))
    for key in [*run_data["campaign_sources"], target_id]:
        src = ARCHIVE / "runs" / f"{key}.json"
        if not src.is_file():
            pytest.skip(f"missing lineage segment {key}")
        (p.runs_dir(tmp_path) / src.name).write_bytes(src.read_bytes())

    step5_row = next(
        row for row in map(json.loads, ev_file.read_text(encoding="utf-8").splitlines())
        if row.get("event") == "scene" and row.get("step") == 5
    )
    first_preview = p._as_view(step5_row["scene"])
    assert upgrade_receipt._preview_prices(first_preview, p.parse_upgrade_pick(first_preview).confirm_el) == [100]
    second_preview = deepcopy(first_preview)
    second_preview.ts = first_preview.ts + 1.2

    # Step 2: `20261213-172035` Step 11-shaped `スキルカード強化` payment confirmation modal for `魅惑のパフォーマンス`.
    payment_modal = p.View(
        [
            _el("button", "☃強化", (0.0, 0.0219, 0.3963, 0.0437), "dim"),
            _el("button", "強化確認", (0.0481, 0.2073, 0.2074, 0.0385), "dim"),
            _el("button", "カスタマイズ確認", (0.0463, 0.249, 0.2093, 0.0385), "dim"),
            _el("button", "スキルカード強化", (0.037, 0.2479, 0.7667, 0.049), "dim"),
            _el("button", "キャンセル", (0.1278, 0.876, 0.3537, 0.0625), "secondary"),
            _el("button", "強化", (0.5204, 0.8781, 0.3556, 0.0583), "primary"),
            _el("text", "Pポイントを使用してスキルカードを強化しますか?", (0.0722, 0.325, 0.787, 0.0208)),
            _el("text", "魅惑のパフォーマンス", (0.2815, 0.3802, 0.4148, 0.0281)),
            _el("text", "魅惑のパフォーマンス+", (0.2833, 0.5896, 0.4426, 0.0271)),
            _el("text", "580", (0.4315, 0.7833, 0.087, 0.026)),
            _el("text", "→", (0.5556, 0.7875, 0.0407, 0.0177)),
            _el("text", "480", (0.6463, 0.7844, 0.0796, 0.0229)),
            _el("tile", "魅惑のパフォーマンス", (0.0944, 0.5896, 0.1778, 0.1), tile_class="card"),
            _el("tile", "魅惑のパフォーマンス", (0.0944, 0.3802, 0.1796, 0.1), tile_class="card"),
            _el("tile", "魅惑のパフォーマンス", (0.05, 0.0854, 0.2, 0.1125), tile_class="card"),
        ],
        ts=second_preview.ts + 1.5,
    )
    # Step 3: `魅惑のパフォーマンスを強化しました` popup (must NOT double-upgrade!).
    upgrade_popup = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "300 審查基準", (0.7352, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "魅惑のパフォーマンスを強化しました", (0.1648, 0.7594, 0.5963, 0.026)),
        ],
        ts=payment_modal.ts + 1.5,
    )
    # Step 4: Returned `相談` hub at `p_points=480`.
    returned_consult = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "300 審查基準", (0.7352, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1722, 0.2313, 0.6593, 0.0208)),
            _el("tile", "パンプアップ+", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("button", "P 30", (0.0815, 0.4823, 0.1926, 0.025), "secondary"),
            _el("button", "強化 150", (0.0741, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "削除 100", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=upgrade_popup.ts + 1.5,
    )

    seen_snapshots = []
    orig_scout = p.scout_scene

    def spy_scout(view, state, **kwargs):
        seen_snapshots.append((
            state.p_points,
            state.consult_upgrade_count,
            list(state.consult_bought_slots),
            deepcopy(state.consult_upgrade_request),
            list(state.deck),
        ))
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", spy_scout)

    run = FakeProduceRun(
        [first_preview, second_preview, payment_modal, upgrade_popup, returned_consult],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": target_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "4",
        },
        data_dir=tmp_path,
    )
    monkeypatch.setattr(terminal, "shop", lambda *a, **kw: ([], {}, []))
    out = asyncio.run(p.produce_play(run))
    assert "reached max_steps=4" in out
    assert [t[0] for t in run.taps[:3]] == ["強化", "強化", "魅惑のパフォーマンスを強化しました"]

    # Step 1 entered `scout_scene` with restored preview request + replayed `consult_bought_slots=[[4, 6]]`.
    assert seen_snapshots[0][0] == 580
    assert seen_snapshots[0][1] == 0
    assert seen_snapshots[0][2] == [[4, 6]]
    assert seen_snapshots[0][3]["phase"] == "preview"
    assert seen_snapshots[0][3]["target"] == "魅惑のパフォーマンス"

    # Step 4 returned `相談` with updated balance/counter/deck and preserved `consult_bought_slots`.
    assert seen_snapshots[3][0] == 480
    assert seen_snapshots[3][1] == 1
    assert seen_snapshots[3][2] == [[4, 6]]
    assert seen_snapshots[3][3] is None
    assert seen_snapshots[3][4].count("魅惑のパフォーマンス+") == 1
    assert "魅惑のパフォーマンス" not in seen_snapshots[3][4]

    saved_runs = [
        json.loads(f.read_text(encoding="utf-8"))
        for f in p.runs_dir(tmp_path).glob("*.json")
        if f.stem not in (*run_data["campaign_sources"], target_id)
    ]
    assert len(saved_runs) == 1
    saved = saved_runs[0]
    assert saved["p_points"] == 480
    assert saved["consult_upgrade_count"] == 1
    assert saved["deck"].count("魅惑のパフォーマンス+") == 1
    assert "魅惑のパフォーマンス" not in saved["deck"]
    assert saved["history"][0]["recommendation"] == {"upgrade": "魅惑のパフォーマンス", "action": "preview_upgrade", "price": 100}
    assert saved["history"][1]["recommendation"] == {"upgrade": "魅惑のパフォーマンス", "action": "pay_upgrade", "price": 100}
    assert "earned_upgrade" not in saved["history"][2]["recommendation"]
    assert saved["history"][2]["recommendation"].get("upgrade_receipt") == "魅惑のパフォーマンス"
    assert saved["history"][3]["screen"] == "consult"


def test_resume_campaign_paid_upgrade_pick_interrupted_debit_prompt_fails_closed(tmp_path):
    """An interrupted `スキルカード強化` debit prompt on resume must fail closed without tapping."""
    origin_id = "20261217-170000-初-legend-葛城リーリヤ_Agitato_"
    origin = p.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="guard_blocked",
        week=8,
        p_points=580,
        deck=["ステップの基本", "魅惑のパフォーマンス"],
        campaign_origin=origin_id,
        started_at=100.0,
        updated_at=200.0,
        history=[
            {
                "ts": 150.0,
                "week": 8,
                "p_points": 580,
                "screen": "consult",
                "recommendation": {"best": {"kind": "upgrade", "target": "魅惑のパフォーマンス", "price": 100}},
                "planned_tap": {"label": "強化 100"},
            },
            {
                "ts": 160.0,
                "week": 8,
                "p_points": 580,
                "screen": "upgrade_pick",
                "recommendation": {"action": "select_upgrade", "upgrade": "魅惑のパフォーマンス", "price": 100},
                "planned_tap": {"label": "魅惑のパフォーマンス"},
            },
        ],
    )
    (p.runs_dir(tmp_path) / f"{origin_id}.json").write_text(json.dumps(origin.to_dict()), encoding="utf-8")

    interrupted_modal = p.View(
        [
            _el("button", "強化", (0.0, 0.0219, 0.3963, 0.0437), "dim"),
            _el("button", "スキルカード強化", (0.037, 0.2479, 0.7667, 0.049), "dim"),
            _el("button", "キャンセル", (0.1278, 0.876, 0.3537, 0.0625), "secondary"),
            _el("button", "強化", (0.5204, 0.8781, 0.3556, 0.0583), "primary"),
            _el("text", "Pポイントを使用してスキルカードを強化しますか?", (0.0722, 0.325, 0.787, 0.0208)),
            _el("text", "魅惑のパフォーマンス", (0.2815, 0.3802, 0.4148, 0.0281)),
            _el("text", "魅惑のパフォーマンス+", (0.2833, 0.5896, 0.4426, 0.0271)),
            _el("text", "580", (0.4315, 0.7833, 0.087, 0.026)),
            _el("text", "→", (0.5556, 0.7875, 0.0407, 0.0177)),
            _el("text", "480", (0.6463, 0.7844, 0.0796, 0.0229)),
        ],
        ts=210.0,
    )
    run = FakeProduceRun(
        [interrupted_modal, deepcopy(interrupted_modal)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "3",
        },
        data_dir=tmp_path,
    )
    out = asyncio.run(p.produce_play(run))
    assert out.startswith("stopped safely: unverified paid upgrade_pick")
    assert run.taps == []


def test_resume_campaign_paid_upgrade_pick_tile_phase_and_mismatch_fail_closed(tmp_path):
    """Tile-phase recovery restores `consult_upgrade_request` (`phase="tile"`), while mismatched prices fail closed."""
    origin_id = "20261217-170500-初-legend-葛城リーリヤ_Agitato_"
    origin = p.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=8,
        p_points=580,
        deck=["ステップの基本", "魅惑のパフォーマンス"],
        campaign_origin=origin_id,
        started_at=100.0,
        updated_at=200.0,
        history=[
            {
                "ts": 150.0,
                "week": 8,
                "p_points": 580,
                "screen": "consult",
                "recommendation": {"best": {"kind": "upgrade", "target": "魅惑のパフォーマンス", "price": 100}},
                "planned_tap": {"label": "強化 100"},
            },
        ],
    )
    ok_dir = tmp_path / "ok"
    bad_dir = tmp_path / "bad"
    for d in (ok_dir, bad_dir):
        (p.runs_dir(d) / f"{origin_id}.json").write_text(json.dumps(origin.to_dict()), encoding="utf-8")

    tile_view_1 = p.View(
        [
            _el("button", "強化", (0.0, 0.0219, 0.3944, 0.0437), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "+ 強化", (0.5185, 0.875, 0.3556, 0.0625), "dim"),
            _el("button", "P", (0.602, 0.925, 0.040, 0.025), "dim"),
            _el("text", "100", (0.648, 0.923, 0.120, 0.029)),
            _el("text", "スキルカードが選択されていません", (0.2315, 0.175, 0.5407, 0.024)),
            _el("tile", "魅惑のパフォーマンス", (0.7241, 0.5437, 0.1648, 0.0938), tile_class="card"),
            _el("tile", "ステップの基本", (0.1111, 0.5448, 0.1667, 0.0938), tile_class="card"),
        ],
        ts=210.0,
    )
    tile_view_2 = deepcopy(tile_view_1)
    tile_view_2.ts = 211.0

    run_ok = FakeProduceRun(
        [tile_view_1, tile_view_2],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=ok_dir,
    )
    out_ok = asyncio.run(p.produce_play(run_ok))
    assert "reached max_steps=1" in out_ok
    assert [t[0] for t in run_ok.taps] == ["魅惑のパフォーマンス"]

    # Price mismatch (`150` vs `100`) on tile phase MUST fail closed with zero taps.
    bad_price = p.View(
        [
            _el("text", "150", e.box) if e.text == "100" else e
            for e in tile_view_1.elements
        ],
        ts=212.0,
    )
    run_bad = FakeProduceRun(
        [bad_price, p.View(list(bad_price.elements), ts=213.0)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=bad_dir,
    )
    out_bad = asyncio.run(p.produce_play(run_bad))
    assert out_bad.startswith("stopped safely: unverified paid upgrade_pick")
    assert run_bad.taps == []


def test_consult_post_payment_stale_hud_and_dimmed_shop_announcement_20261217_185707():
    from unittest.mock import patch
    from gk.agent import terminal

    run_id = "20261217-185707-初-legend-葛城リーリヤ_Agitato_"
    pay_ts = 1797533835.3303127
    base_history = [
        {
            "step": 3,
            "week": 8,
            "ts": pay_ts,
            "p_points": 580,
            "screen": "upgrade_pick",
            "recommendation": {"upgrade": "魅惑のパフォーマンス", "action": "pay_upgrade", "price": 100},
            "planned_tap": {"label": "強化", "point": [0.69815, 0.90625]},
        },
        {
            "step": 4,
            "week": 8,
            "ts": pay_ts + 1.1955,
            "p_points": 480,
            "screen": "upgrade_pick",
            "recommendation": {"action": "wait_upgrade", "target": None},
            "planned_tap": None,
        },
    ]

    syn_step5 = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "強化 100", (0.0741, 0.7292, 0.413, 0.0563), "dim"),
            _el("button", "削除 100", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3352, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
            _el("text", "22/36", (0.4481, 0.0396, 0.1519, 0.0292)),
            _el("text", "580", (0.5093, 0.0719, 0.1019, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.6648, 0.024)),
            _el("tile", "パンプアップ", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "立ち位置チェック", (0.3037, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "気合十分！", (0.5185, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "意地", (0.7333, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "烏龍茶", (0.0907, 0.5208, 0.1759, 0.1), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5208, 0.1778, 0.1), tile_class="drink"),
        ],
        ts=pay_ts + 2.72,
    )
    syn_step6 = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "-100", (0.2352, 0.075, 0.1519, 0.0292), "dim"),
            _el("button", "P", (0.3907, 0.074, 0.2204, 0.0323), "dim"),
            _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
            _el("text", "22/36", (0.4481, 0.0396, 0.1519, 0.0292)),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024)),
            _el("text", "魅惑のパフォーマンス+", (0.3481, 0.625, 0.3056, 0.0208)),
            _el("text", "持っているスキルカードの強化や削除ができます。", (0.1537, 0.6875, 0.6741, 0.025)),
            _el("text", "魅惑のパフォーマンスを強化しました", (0.163, 0.7604, 0.6333, 0.024)),
            _el("tile", "", (0.3407, 0.4177, 0.3185, 0.2021), tile_class="card"),
            _el("tile", "パンプアップ", (0.0889, 0.3771, 0.1778, 0.1), tile_class="card"),
            _el("tile", "らしさ", (0.7333, 0.3771, 0.1778, 0.099), tile_class="card"),
            _el("tile", "烏龍茶", (0.0907, 0.5229, 0.1704, 0.0979), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5219, 0.1778, 0.099), tile_class="drink"),
        ],
        ts=pay_ts + 3.91,
    )
    syn_step7 = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "50 35", (0.0815, 0.6271, 0.1926, 0.025), "dim"),
            _el("button", "持っているスキルカードの強化や削除ができます。", (0.1296, 0.6813, 0.7407, 0.0375), "dim"),
            _el("text", "22/36", (0.4463, 0.0385, 0.1537, 0.0312)),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024)),
            _el("text", "魅惑のパフォーマンス+", (0.3481, 0.625, 0.3056, 0.0208)),
            _el("text", "魅惑のパフォーマンスを強化しました", (0.163, 0.7604, 0.6333, 0.024)),
            _el("tile", "", (0.3407, 0.4177, 0.3185, 0.2021), tile_class="card"),
            _el("tile", "意地", (0.7333, 0.3771, 0.1778, 0.099), tile_class="card"),
            _el("tile", "パンプアップ", (0.0889, 0.376, 0.1778, 0.1), tile_class="card"),
            _el("tile", "烏龍茶", (0.0907, 0.5219, 0.1704, 0.0979), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5219, 0.1778, 0.099), tile_class="drink"),
        ],
        ts=pay_ts + 4.90,
    )

    step5_views = [syn_step5]
    step6_views = [syn_step6]
    step7_views = [syn_step7]
    ev_path = ARCHIVE / "evidence" / run_id / "events.jsonl"
    if ev_path.is_file():
        by_step = {}
        for ln in ev_path.read_text(encoding="utf-8").splitlines():
            row = json.loads(ln)
            if row.get("event") == "scene" and row.get("step") in (5, 6, 7):
                by_step[row["step"]] = p._as_view(row["scene"])
        if 5 in by_step:
            step5_views.append(by_step[5])
        if 6 in by_step:
            step6_views.append(by_step[6])
        if 7 in by_step:
            step7_views.append(by_step[7])

    # 1. Step 5 (`consult` dimmed transition with pre-debit `580` within `6.0s` of `pay_upgrade`):
    #    returns `wait_shop_transition` and preserves `st.p_points == 480`.
    for v5 in step5_views:
        st5 = p.ProduceState(
            "replay-step5",
            week=8,
            p_points=480,
            consult_upgrade_count=1,
            campaign_origin="20261217-113652-初-legend-葛城リーリヤ_Agitato_",
            deck=["ステップの基本", "魅惑のパフォーマンス+"],
            history=deepcopy(base_history),
        )
        with patch.object(terminal, "shop", side_effect=AssertionError("must NOT re-simulate on post-payment transition")):
            rep5 = p.scout_scene(v5, st5)
        assert rep5["screen"] == "consult"
        assert rep5["recommendation"] == {
            "action": "wait_shop_transition",
            "reason": "awaiting 相談 post-payment overlay",
        }
        assert rep5["planned_tap"] is None
        assert st5.p_points == 480

    # Also covers `confirm_delete_payment` (`delete_pick` and `setup_modal`) within `6.0s`, even if `exit_btn` is absent.
    v5_no_exit = p.View([e for e in syn_step5.elements if e.text != "終了"], ts=pay_ts + 5.5)
    for del_screen in ("delete_pick", "setup_modal"):
        st_del_wait = p.ProduceState(
            f"replay-del-{del_screen}",
            week=8,
            p_points=480,
            campaign_origin="orig",
            history=[
                {
                    "step": 3,
                    "week": 8,
                    "ts": pay_ts,
                    "screen": del_screen,
                    "recommendation": {"action": "confirm_delete_payment", "modal": "スキルカード削除確認", "delete": "視線の基本"},
                    "planned_tap": {"label": "削除"},
                }
            ],
        )
        rep_del_wait = p.scout_scene(v5_no_exit, st_del_wait)
        assert rep_del_wait["recommendation"] == {
            "action": "wait_shop_transition",
            "reason": "awaiting 相談 post-payment overlay",
        }
        assert rep_del_wait["planned_tap"] is None
        assert st_del_wait.p_points == 480

    # 2. Steps 6 & 7 (`魅惑のパフォーマンスを強化しました` over dimmed `相談` backdrop with 5 tiles):
    #    dismisses announcement, passes `ProduceGuard`, attaches `upgrade_receipt`, never double-upgrades.
    for v6 in step6_views:
        guard = p.ProduceGuard()
        st6 = p.ProduceState(
            "replay-step6",
            week=8,
            p_points=480,
            consult_upgrade_count=1,
            campaign_origin="20261217-113652-初-legend-葛城リーリヤ_Agitato_",
            deck=["ステップの基本", "魅惑のパフォーマンス", "魅惑のパフォーマンス+"],
            history=deepcopy(base_history),
        )
        rep6 = p.scout_scene(v6, st6, guard=guard)
        assert rep6["screen"] == "popup_reward"
        assert rep6["recommendation"]["action"] == "dismiss_popup"
        assert rep6["recommendation"].get("upgrade_receipt") == "魅惑のパフォーマンス"
        assert "earned_upgrade" not in rep6["recommendation"]
        assert st6.deck.count("魅惑のパフォーマンス+") == 1
        assert st6.deck.count("魅惑のパフォーマンス") == 1
        assert rep6["planned_tap"] is not None
        assert rep6["planned_tap"]["label"] == "魅惑のパフォーマンスを強化しました"
        assert guard.check_tap(v6, rep6["planned_tap"]["label"], rep6["planned_tap"]["reason"])["decision"] == "allow"

        # Step 7 repeated announcement frame also dismisses without double-upgrading.
        for v7 in step7_views:
            st7 = deepcopy(st6)
            st7.history.append({**rep6, "week": 8, "ts": v6.ts})
            rep7 = p.scout_scene(v7, st7, guard=guard)
            assert rep7["screen"] == "popup_reward"
            assert rep7["recommendation"]["action"] == "dismiss_popup"
            assert rep7["recommendation"].get("upgrade_receipt") == "魅惑のパフォーマンス"
            assert "earned_upgrade" not in rep7["recommendation"]
            assert st7.deck.count("魅惑のパフォーマンス+") == 1
            assert rep7["planned_tap"] is not None
            assert rep7["planned_tap"]["label"] == "魅惑のパフォーマンスを強化しました"
            assert guard.check_tap(v7, rep7["planned_tap"]["label"], rep7["planned_tap"]["reason"])["decision"] == "allow"

    # 3. `を削除しました` over dimmed `相談` (dim `交換する` & `削除`, prompt, 4 shelf tiles flanking center card):
    #    taps the delete announcement without blocking or double-deleting.
    del_backdrop_v = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3352, 0.0625), "dim"),
            _el("button", "削除", (0.513, 0.7292, 0.413, 0.0563), "dim"),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024)),
            _el("text", "視線の基本を削除しました", (0.163, 0.7604, 0.6333, 0.024)),
            _el("tile", "", (0.3407, 0.4177, 0.3185, 0.2021), tile_class="card"),
            _el("tile", "パンプアップ", (0.0889, 0.3771, 0.1778, 0.1), tile_class="card"),
            _el("tile", "らしさ", (0.7333, 0.3771, 0.1778, 0.099), tile_class="card"),
            _el("tile", "烏龍茶", (0.0907, 0.5229, 0.1704, 0.0979), tile_class="drink"),
            _el("tile", "初星ホエイプロテイン", (0.7333, 0.5219, 0.1778, 0.099), tile_class="drink"),
        ],
        ts=pay_ts + 4.0,
    )
    assert p._is_dimmed_consult_announcement_backdrop(del_backdrop_v) is True
    assert p._is_blocked_reward_view(del_backdrop_v) is False
    st_del_popup = p.ProduceState(
        "del-backdrop",
        week=8,
        p_points=480,
        deck=["ステップの基本", "視線の基本"],
        history=[
            {
                "step": 3,
                "week": 8,
                "ts": pay_ts,
                "screen": "setup_modal",
                "recommendation": {
                    "action": "confirm_delete_payment",
                    "modal": "スキルカード削除確認",
                    "delete": "視線の基本",
                    "delete_cost": 100,
                },
                "planned_tap": {"label": "削除"},
            }
        ],
    )
    del_guard = p.ProduceGuard()
    rep_del = p.scout_scene(del_backdrop_v, st_del_popup, guard=del_guard)
    assert rep_del["screen"] == "popup_reward"
    assert rep_del["recommendation"]["action"] == "dismiss_popup"
    assert rep_del["recommendation"].get("delete_receipt") == "視線の基本"
    assert "earned_delete" not in rep_del["recommendation"]
    assert st_del_popup.deck == ["ステップの基本", "視線の基本"]
    assert rep_del["planned_tap"] is not None
    assert rep_del["planned_tap"]["label"] == "視線の基本を削除しました"
    assert del_guard.check_tap(del_backdrop_v, rep_del["planned_tap"]["label"], rep_del["planned_tap"]["reason"])["decision"] == "allow"

    # 4. Negative tests: active `相談`, `primary` button, missing announcement, active `交換する`, or multi-card picker stay blocked.
    neg_active_consult = deepcopy(syn_step6)
    neg_active_consult.find("相談").state = "secondary"
    assert p._is_dimmed_consult_announcement_backdrop(neg_active_consult) is False
    assert p._is_blocked_reward_view(neg_active_consult) is True
    assert p._reward_line(neg_active_consult, {"parsed": {}, "recommendation": {"cues": ["を強化しました"]}}) is None

    neg_primary_btn = deepcopy(del_backdrop_v)
    neg_primary_btn.find("交換する").state = "primary"
    assert p._is_dimmed_consult_announcement_backdrop(neg_primary_btn) is False
    assert p._is_blocked_reward_view(neg_primary_btn) is True
    assert p._reward_line(neg_primary_btn, {"parsed": {}, "recommendation": {"cues": ["を削除しました"]}}) is None

    neg_no_announce = p.View(
        [e for e in del_backdrop_v.elements if "削除しました" not in e.text],
        ts=pay_ts + 4.5,
    )
    assert p._is_dimmed_consult_announcement_backdrop(neg_no_announce) is False
    assert p._is_blocked_reward_view(neg_no_announce) is True
    assert p._reward_line(neg_no_announce, {"parsed": {}, "recommendation": {"cues": []}}) is None

    neg_active_exchange = deepcopy(del_backdrop_v)
    neg_active_exchange.find("交換する").state = "secondary"
    assert p._is_blocked_reward_view(neg_active_exchange) is True
    assert p._reward_line(neg_active_exchange, {"parsed": {}, "recommendation": {"cues": ["を削除しました"]}}) is None

    neg_multi_center = deepcopy(syn_step6)
    neg_multi_center.elements.append(_el("tile", "立ち位置チェック", (0.35, 0.25, 0.28, 0.16), tile_class="card"))
    assert p._reward_line(neg_multi_center, {"parsed": {}, "recommendation": {"cues": ["を強化しました"]}}) is None


def test_verified_delete_receipt_merged_panel_plus_card():
    """`_verified_delete_receipt` accepts a merged `button` modal panel for a `+` target
    when the panel text starts with `勢い任せ+` and the embedded tile icon reads `勢い任せ`.
    """
    target = "勢い任せ+"
    state = p.ProduceState(
        "merged-plus",
        week=8,
        p_points=480,
        consult_delete_count=0,
        deck=["ステップの基本", target],
        consult_delete_request={"kind": "delete", "target": target, "price": 100},
    )
    modal = p.View(
        [
            _el("button", "削除", (0.0, 0.0219, 0.3944, 0.0437), "dim"),
            _el("icon", "カスタマイズ確認", (0.0537, 0.1323, 0.1944, 0.1052)),
            _el("button", "スキルカード削除", (0.037, 0.4562, 0.7685, 0.05), "dim"),
            _el("button", "勢い任せ+ パラメータ+9 好調状態の場合、集中+4", (0.0778, 0.6083, 0.8463, 0.1406), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5222, 0.8771, 0.3519, 0.0583), "primary"),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", (0.0685, 0.5312, 0.7926, 0.025)),
            _el("text", "480", (0.4315, 0.7833, 0.087, 0.026)),
            _el("text", "→", (0.5574, 0.7875, 0.0389, 0.0177)),
            _el("text", "380", (0.6463, 0.7854, 0.0796, 0.0229)),
            _el("tile", "勢い任せ", (0.0944, 0.6177, 0.1796, 0.1), tile_class="card"),
        ],
        ts=5000.0,
    )
    assert p._verified_delete_receipt(modal, target, state, "削除") == 100

    # Negative guards: un-upgraded panel text, mismatched tile icon, or wrong balance MUST return None.
    no_plus_panel = deepcopy(modal)
    no_plus_panel.elements[3].text = "勢い任せ パラメータ+9"
    assert p._verified_delete_receipt(no_plus_panel, target, state, "削除") is None

    wrong_icon = deepcopy(modal)
    wrong_icon.elements[-1].text = "視線の基本"
    assert p._verified_delete_receipt(wrong_icon, target, state, "削除") is None

    wrong_balance = deepcopy(modal)
    wrong_balance.find("380").text = "350"
    assert p._verified_delete_receipt(wrong_balance, target, state, "削除") is None


def test_resume_campaign_20261217_191600_paid_delete_pick_preview_to_consult(tmp_path, monkeypatch):
    """Full `resume_campaign` replay of `20261217-191600` parked paid `delete_pick` preview:
    restores `consult_delete_request` + `pending_delete`, confirms `勢い任せ+` through live
    `ProduceGuard` and merged `スキルカード削除` modal receipt, dismisses `勢い任せ+を削除しました`
    without double-delete, and returns to `相談` with `p_points=380`, `consult_delete_count=1`,
    and `勢い任せ+` removed from `deck`.
    """
    from gk.agent import terminal, upgrade_receipt

    target_id = "20261217-191600-初-legend-葛城リーリヤ_Agitato_"
    run_file = ARCHIVE / "runs" / f"{target_id}.json"
    ev_file = ARCHIVE / "evidence" / target_id / "events.jsonl"
    if not run_file.is_file() or not ev_file.is_file():
        pytest.skip("requires archived 20261217-191600 run and evidence")

    run_data = json.loads(run_file.read_text(encoding="utf-8"))
    for key in [*run_data["campaign_sources"], target_id]:
        src = ARCHIVE / "runs" / f"{key}.json"
        if not src.is_file():
            pytest.skip(f"missing lineage segment {key}")
        (p.runs_dir(tmp_path) / src.name).write_bytes(src.read_bytes())

    step7_row = next(
        row for row in map(json.loads, ev_file.read_text(encoding="utf-8").splitlines())
        if row.get("event") == "scene" and row.get("step") == 7
    )
    first_preview = p._as_view(step7_row["scene"])
    assert upgrade_receipt._preview_prices(first_preview, p.parse_delete_pick(first_preview).confirm_el) == [100]
    second_preview = deepcopy(first_preview)
    second_preview.ts = first_preview.ts + 1.2

    # Step 2: `スキルカード削除` modal with merged `button` card panel for `勢い任せ+` and tile `勢い任せ`.
    delete_modal = p.View(
        [
            _el("button", "削除", (0.0, 0.0219, 0.3944, 0.0437), "dim"),
            _el("icon", "カスタマイズ確認", (0.0537, 0.1323, 0.1944, 0.1052)),
            _el("button", "スキルカード削除", (0.037, 0.4562, 0.7685, 0.05), "dim"),
            _el("button", "勢い任せ+ パラメータ+9 好調状態の場合、集中+4", (0.0778, 0.6083, 0.8463, 0.1406), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5222, 0.8771, 0.3519, 0.0583), "primary"),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", (0.0685, 0.5312, 0.7926, 0.025)),
            _el("text", "480", (0.4315, 0.7833, 0.087, 0.026)),
            _el("text", "→", (0.5574, 0.7875, 0.0389, 0.0177)),
            _el("text", "380", (0.6463, 0.7854, 0.0796, 0.0229)),
            _el("tile", "勢い任せ", (0.0944, 0.6177, 0.1796, 0.1), tile_class="card"),
        ],
        ts=second_preview.ts + 1.5,
    )
    # Step 3: `勢い任せ+を削除しました` popup over dimmed `相談` backdrop.
    delete_popup = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "300 審查基準", (0.7352, 0.0187, 0.2222, 0.0917), "dim"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3352, 0.0625), "dim"),
            _el("button", "削除", (0.513, 0.7292, 0.413, 0.0563), "dim"),
            _el("text", "380", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024)),
            _el("text", "勢い任せ+を削除しました", (0.163, 0.7604, 0.6333, 0.024)),
            _el("tile", "", (0.3407, 0.4177, 0.3185, 0.2021), tile_class="card"),
            _el("tile", "パンプアップ+", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
        ],
        ts=delete_modal.ts + 1.5,
    )
    # Step 4: Returned `相談` hub at `p_points=380`.
    returned_consult = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "300 審查基準", (0.7352, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "380", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1722, 0.2313, 0.6593, 0.0208)),
            _el("tile", "パンプアップ+", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("button", "P 30", (0.0815, 0.4823, 0.1926, 0.025), "secondary"),
            _el("button", "強化 150", (0.0741, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "削除 125", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
            _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=delete_popup.ts + 1.5,
    )

    seen_snapshots = []
    orig_scout = p.scout_scene

    def spy_scout(view, state, **kwargs):
        seen_snapshots.append((
            state.p_points,
            state.consult_delete_count,
            deepcopy(state.consult_delete_request),
            deepcopy(state.pending_delete),
            list(state.deck),
        ))
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", spy_scout)

    run = FakeProduceRun(
        [first_preview, second_preview, delete_modal, delete_popup, returned_consult],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": target_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "4",
        },
        data_dir=tmp_path,
    )
    monkeypatch.setattr(terminal, "shop", lambda *a, **kw: ([], {}, []))
    out = asyncio.run(p.produce_play(run))
    assert "reached max_steps=4" in out
    assert [t[0] for t in run.taps[:3]] == ["削除", "削除", "勢い任せ+を削除しました"]

    assert seen_snapshots[0][0] == 480
    assert seen_snapshots[0][1] == 0
    assert seen_snapshots[0][2]["target"] == "勢い任せ+"
    assert seen_snapshots[0][3] == ("勢い任せ+", "preview", first_preview.ts)

    assert seen_snapshots[3][0] == 380
    assert seen_snapshots[3][1] == 1
    assert seen_snapshots[3][2] is None
    assert "勢い任せ+" not in seen_snapshots[3][4]

    saved_runs = [
        json.loads(f.read_text(encoding="utf-8"))
        for f in p.runs_dir(tmp_path).glob("*.json")
        if f.stem not in (*run_data["campaign_sources"], target_id)
    ]
    assert len(saved_runs) == 1
    saved = saved_runs[0]
    assert saved["p_points"] == 380
    assert saved["consult_delete_count"] == 1
    assert "勢い任せ+" not in saved["deck"]
    assert saved["history"][0]["recommendation"] == {"action": "confirm_delete", "delete": "勢い任せ+"}
    assert saved["history"][1]["recommendation"] == {
        "action": "confirm_delete_payment",
        "modal": "スキルカード削除確認",
        "delete_cost": 100,
        "delete": "勢い任せ+",
    }
    assert "earned_delete" not in saved["history"][2]["recommendation"]
    assert saved["history"][2]["recommendation"].get("delete_receipt") == "勢い任せ+"
    assert saved["history"][3]["screen"] == "consult"


def test_resume_campaign_paid_delete_pick_mismatch_fails_closed_and_prompt_uses_shop_cancel(tmp_path):
    """Mismatched/unverified paid `delete_pick` fails closed without tapping, while an interrupted
    `スキルカードを削除しますか` payment prompt still routes to `shop_cancel.recover`.
    """
    from gk.agent import shop_cancel

    origin_id = "20261217-191000-初-legend-葛城リーリヤ_Agitato_"
    origin = p.ProduceState(
        run_id=origin_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="guard_blocked",
        week=8,
        p_points=480,
        deck=["ステップの基本", "勢い任せ+"],
        campaign_origin=origin_id,
        started_at=100.0,
        updated_at=200.0,
        history=[
            {
                "ts": 150.0,
                "week": 8,
                "p_points": 480,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": "勢い任せ+", "price": 100, "delta_vs_base": 478.875}},
                "planned_tap": {"label": "区 削除 100"},
            },
            {
                "ts": 160.0,
                "week": 8,
                "p_points": 480,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": "勢い任せ+", "price": 100},
                "planned_tap": {"label": "勢い任せ"},
            },
        ],
    )
    bad_dir = tmp_path / "bad"
    (p.runs_dir(bad_dir) / f"{origin_id}.json").write_text(json.dumps(origin.to_dict()), encoding="utf-8")

    # Wrong selected card (`ステップの基本` instead of `勢い任せ+`) -> fail closed cleanly!
    mismatched_preview = p.View(
        [
            _el("button", "区削除", (0.0, 0.0219, 0.3944, 0.0437), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5222, 0.8771, 0.3519, 0.0583), "primary"),
            _el("button", "P 100", (0.6, 0.925, 0.1926, 0.025), "dim"),
            _el("text", "ステップの基本", (0.263, 0.0813, 0.1981, 0.0292)),
            _el("tile", "ステップの基本", (0.05, 0.0854, 0.2, 0.1125), tile_class="card"),
            _el("tile", "勢い任せ", (0.7241, 0.3104, 0.1648, 0.0938), tile_class="card"),
        ],
        ts=210.0,
    )
    run_bad = FakeProduceRun(
        [mismatched_preview, p.View(list(mismatched_preview.elements), ts=211.0)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "2",
        },
        data_dir=bad_dir,
    )
    out_bad = asyncio.run(p.produce_play(run_bad))
    assert out_bad.startswith("stopped safely: unverified paid delete_pick")
    assert run_bad.taps == []

    # Interrupted `スキルカードを削除しますか` payment prompt STILL routes to `shop_cancel.recover`.
    cancel_id = "20261217-191100-初-legend-葛城リーリヤ_Agitato_"
    cancel_origin = p.ProduceState(
        run_id=cancel_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=8,
        p_points=480,
        deck=["ステップの基本", "勢い任せ+"],
        campaign_origin=cancel_id,
        started_at=100.0,
        updated_at=200.0,
        history=[
            {
                "ts": 150.0,
                "week": 8,
                "p_points": 480,
                "screen": "consult",
                "recommendation": {"best": {"kind": "delete", "target": "ステップの基本", "price": 100}},
                "planned_tap": {"label": "削除 100"},
            },
            {
                "ts": 160.0,
                "week": 8,
                "p_points": 480,
                "screen": "delete_pick",
                "recommendation": {"action": "select_delete", "delete": "ステップの基本"},
                "planned_tap": {"label": "ステップの基本"},
            },
            {
                "ts": 170.0,
                "week": 8,
                "p_points": 480,
                "screen": "delete_pick",
                "recommendation": {"action": "confirm_delete", "delete": "ステップの基本"},
                "planned_tap": {"label": "削除"},
            },
            {
                "ts": 180.0,
                "week": 8,
                "p_points": 480,
                "screen": "setup_modal",
                "recommendation": {"action": "stop_unverified_delete"},
                "planned_tap": None,
            },
        ],
    )
    cancel_dir = tmp_path / "cancel"
    (p.runs_dir(cancel_dir) / f"{cancel_id}.json").write_text(json.dumps(cancel_origin.to_dict()), encoding="utf-8")

    prompt_modal = p.View(
        [
            _el("button", "削除", (0.0, 0.0219, 0.3944, 0.0437), "dim"),
            _el("button", "スキルカード削除", (0.037, 0.4562, 0.7685, 0.05), "dim"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5222, 0.8771, 0.3519, 0.0583), "primary"),
            _el("text", "Pポイントを使用してスキルカードを削除しますか?", (0.0685, 0.5312, 0.7926, 0.025)),
            _el("text", "480", (0.4315, 0.7833, 0.087, 0.026)),
            _el("text", "→", (0.5574, 0.7875, 0.0389, 0.0177)),
            _el("text", "380", (0.6463, 0.7854, 0.0796, 0.0229)),
            _el("tile", "ステップの基本", (0.0944, 0.6177, 0.1796, 0.1), tile_class="card"),
        ],
        ts=210.0,
    )
    picker_return = p.View(
        [
            _el("button", "区削除", (0.0, 0.0219, 0.3944, 0.0437), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5222, 0.8771, 0.3519, 0.0583), "dim"),
            _el("tile", "ステップの基本", (0.7241, 0.3104, 0.1648, 0.0938), tile_class="card"),
        ],
        ts=212.0,
    )
    shop_return = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "480", (0.5074, 0.0719, 0.1037, 0.0312)),
            _el("text", "Pポイントと交換するものを選んでください", (0.1722, 0.2313, 0.6593, 0.0208)),
            _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=213.0,
    )
    # In dry_run=True, `shop_cancel.recover` runs without tapping and returns the dry_run cancellation message.
    restored_check = deepcopy(cancel_origin)
    restored_check.prior_history = list(cancel_origin.history)
    assert shop_cancel.payment(prompt_modal, restored_check) is not None
    second_prompt = deepcopy(prompt_modal)
    second_prompt.ts = 211.0
    run_cancel = FakeProduceRun(
        [prompt_modal, second_prompt, picker_return, shop_return],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": cancel_id,
            "dry_run": "1",
            "max_steps": "1",
        },
        data_dir=cancel_dir,
    )
    out_cancel = asyncio.run(p.produce_play(run_cancel))
    assert out_cancel == "dry_run: matching unverified deletion, no cancellation sent"
    assert run_cancel.taps == []

    # Unverified `スキルカードを削除しますか` prompt also routes to `shop_cancel.recover` (not `_recover_paid_delete_pick`)
    # and fails closed safely without tapping.
    run_unverified_prompt = FakeProduceRun(
        [prompt_modal, second_prompt],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": origin_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=bad_dir,
    )
    out_unverified_prompt = asyncio.run(p.produce_play(run_unverified_prompt))
    assert out_unverified_prompt.startswith("stopped safely: shop cancellation failed")
    assert run_unverified_prompt.taps == []

    # Tile-phase paid `delete_pick` (last tap was `consult` `delete`) restores `consult_delete_request`
    # and taps the target card tile on Step 1.
    tile_id = "20261217-191200-初-legend-葛城リーリヤ_Agitato_"
    tile_origin = p.ProduceState(
        run_id=tile_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=8,
        p_points=480,
        deck=["ステップの基本", "勢い任せ+"],
        campaign_origin=tile_id,
        started_at=100.0,
        updated_at=200.0,
        history=[origin.history[0]],
    )
    tile_dir = tmp_path / "tile"
    (p.runs_dir(tile_dir) / f"{tile_id}.json").write_text(json.dumps(tile_origin.to_dict()), encoding="utf-8")
    tile_pick_1 = p.View(
        [
            _el("button", "区削除", (0.0, 0.0219, 0.3944, 0.0437), "secondary"),
            _el("button", "キャンセル", (0.1259, 0.875, 0.3556, 0.0625), "secondary"),
            _el("button", "削除", (0.5185, 0.875, 0.3556, 0.0625), "dim"),
            _el("button", "P 100", (0.6, 0.925, 0.1926, 0.025), "dim"),
            _el("text", "スキルカードが選択されていません", (0.2296, 0.174, 0.5426, 0.026)),
            _el("tile", "勢い任せ", (0.7241, 0.3104, 0.1648, 0.0938), tile_class="card"),
            _el("tile", "ステップの基本", (0.113, 0.3104, 0.1648, 0.0938), tile_class="card"),
            _el("badge", "", (0.8481, 0.3469, 0.0204, 0.0115)),
        ],
        ts=210.0,
    )
    tile_pick_2 = deepcopy(tile_pick_1)
    tile_pick_2.ts = 211.0
    run_tile = FakeProduceRun(
        [tile_pick_1, tile_pick_2],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": tile_id,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=tile_dir,
    )
    out_tile = asyncio.run(p.produce_play(run_tile))
    assert "reached max_steps=1" in out_tile
    assert [t[0] for t in run_tile.taps] == ["勢い任せ"]


def test_200741_rollover_consult_delete_after_reopen_and_parked_recovery(tmp_path, monkeypatch):
    """Sealed-checkpoint rollback of unreceipted `20261217-200741` `confirm_delete_payment` after
    `日付変更` title reopen (both via `day_reset.recover` and parked `opening == "consult"`),
    preserving earlier bought consult slots, while failing closed on committed deletes or tampered hashes.
    """
    import hashlib
    from gk.agent import terminal

    def _build_fixture(base: Path, *, with_reopen_seg: bool = False, bad_sha: bool = False):
        parent_id = "20261217-191600-初-legend-葛城リーリヤ_Agitato_"
        seg_id = "20261217-200741-初-legend-葛城リーリヤ_Agitato_"
        reopen_id = "20261217-201000-初-legend-葛城リーリヤ_Agitato_"
        pre_deck = ["ステップの基本", "勢い任せ+", "トークタイム"]
        post_deck = ["ステップの基本", "トークタイム"]

        bought_ev = {
            "step": 0,
            "ts": 90.0,
            "week": 8,
            "screen": "consult",
            "p_points": 510,
            "recommendation": {"best": {"kind": "confirm_exchange", "slot": [2, 4], "price": 30}},
            "planned_tap": {"label": "交換する", "point": [0.5, 0.84], "reason": "buy card"},
        }
        parent_doc = {
            "run_id": parent_id,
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
            "p_points": 480,
            "consult_delete_count": 0,
            "stats": {"vo": 353, "da": 690, "vi": 784},
            "deck": list(pre_deck),
            "items": ["天性の才能"],
            "drinks": ["初星ホエイプロテイン"],
            "campaign_origin": parent_id,
            "started_at": 80.0,
            "updated_at": 95.0,
            "history": [bought_ev],
        }
        step1_ev = {
            "step": 1,
            "ts": 101.0,
            "week": 8,
            "screen": "delete_pick",
            "p_points": 480,
            "recommendation": {"action": "confirm_delete", "delete": "勢い任せ+"},
            "planned_tap": {"label": "削除", "point": [0.698, 0.906], "reason": "confirm selected deletion preview 勢い任せ+"},
        }
        step2_ev = {
            "step": 2,
            "ts": 102.0,
            "week": 8,
            "screen": "setup_modal",
            "p_points": 480,
            "recommendation": {
                "action": "confirm_delete_payment",
                "modal": "スキルカード削除確認",
                "delete_cost": 100,
                "delete": "勢い任せ+",
            },
            "planned_tap": {"label": "削除", "point": [0.698, 0.906], "reason": "confirm matched shop deletion 勢い任せ+"},
        }
        step3_ev = {
            "step": 3,
            "ts": 103.0,
            "week": 8,
            "screen": "consult",
            "p_points": 380,
            "recommendation": {"action": "wait_shop_transition"},
            "planned_tap": None,
        }
        step4_ev = {
            "step": 4,
            "ts": 104.0,
            "week": 8,
            "screen": "unknown",
            "p_points": 380,
            "recommendation": None,
            "planned_tap": None,
        }
        seg_doc = {
            "run_id": seg_id,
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
            "consult_delete_count": 1,
            "stats": {"vo": 353, "da": 690, "vi": 784},
            "deck": list(post_deck),
            "items": ["天性の才能"],
            "drinks": ["初星ホエイプロテイン"],
            "campaign_origin": parent_id,
            "campaign_parent": parent_id,
            "campaign_sources": [parent_id],
            "started_at": 100.0,
            "updated_at": 110.0,
            "history": [step1_ev, step2_ev, step3_ev, step4_ev],
        }
        runs = p.runs_dir(base)
        (runs / f"{parent_id}.json").write_text(json.dumps(parent_doc, ensure_ascii=False), encoding="utf-8")
        seg_bytes = json.dumps(seg_doc, ensure_ascii=False).encode("utf-8")
        (runs / f"{seg_id}.json").write_bytes(seg_bytes)

        ev_dir = base / "produce" / "evidence" / seg_id
        ev_dir.mkdir(parents=True, exist_ok=True)
        run_sha = "0" * 64 if bad_sha else hashlib.sha256(seg_bytes).hexdigest()
        snap_before = {"p_points": 480, "consult_delete_count": 0, "deck": list(pre_deck)}
        snap_after = {"p_points": 380, "consult_delete_count": 1, "deck": list(post_deck)}
        ev_rows = [
            {"seq": 1, "event": "start", "run_id": seg_id, "mode": "full", "version": 1},
            {"seq": 2, "event": "checkpoint", "step": 0, "snapshot": snap_before},
            {"seq": 3, "event": "checkpoint", "step": 1, "snapshot": snap_before},
            {"seq": 4, "event": "checkpoint", "step": 2, "snapshot": snap_after},
            {"seq": 5, "event": "end", "run_id": seg_id, "run_sha256": run_sha},
        ]
        (ev_dir / "events.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in ev_rows) + "\n",
            encoding="utf-8",
        )

        target = seg_id
        if with_reopen_seg:
            reopen_doc = dict(seg_doc)
            reopen_doc["run_id"] = reopen_id
            reopen_doc["campaign_parent"] = seg_id
            reopen_doc["campaign_sources"] = [parent_id, seg_id]
            reopen_doc["started_at"] = 120.0
            reopen_doc["updated_at"] = 125.0
            reopen_doc["history"] = [
                {
                    "step": 1,
                    "ts": 121.0,
                    "week": 8,
                    "screen": "lobby",
                    "p_points": 380,
                    "recommendation": {"action": "reopen"},
                    "planned_tap": {"label": "プロデュース再開", "point": [0.79, 0.82], "reason": "reopen"},
                }
            ]
            (runs / f"{reopen_id}.json").write_text(json.dumps(reopen_doc, ensure_ascii=False), encoding="utf-8")
            target = reopen_id
        return target, seg_id

    def _consult_hub_view(ts: float, p_points: int, delete_cost: int) -> p.View:
        return p.View(
            [
                _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "300 審查基準", (0.7352, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("text", str(p_points), (0.5074, 0.0719, 0.1037, 0.0312)),
                _el("text", "Pポイントと交換するものを選んでください", (0.1722, 0.2313, 0.6593, 0.0208)),
                _el("tile", "パンプアップ+", (0.0889, 0.376, 0.1778, 0.099), tile_class="card"),
                _el("button", "P 30", (0.0815, 0.4823, 0.1926, 0.025), "secondary"),
                _el("button", "強化 100", (0.0741, 0.7292, 0.413, 0.0563), "secondary"),
                _el("button", f"削除 {delete_cost}", (0.513, 0.7292, 0.413, 0.0563), "secondary"),
                _el("button", "交換する", (0.3352, 0.8187, 0.3315, 0.0583), "dim"),
                _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
            ],
            ts=ts,
        )

    monkeypatch.setattr(terminal, "shop", lambda *a, **kw: ([], {}, []))
    monkeypatch.setattr(asyncio, "sleep", lambda _: asyncio.sleep(0) if False else None)

    async def _fast_sleep(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    # 1. Direct `day_reset.recover` flow: `日付変更` -> `title` -> `login` -> `お知らせ 閉じる` -> `相談` (`480 P`, `削除 100`).
    d1 = tmp_path / "case1"
    target1, _ = _build_fixture(d1)
    reset_1 = p.View(
        [
            _el("dialog", "+", (0.037, 0.7365, 0.9278, 0.1708)),
            _el("button", "日付変更", (0.037, 0.7365, 0.7667, 0.049), "dim"),
            _el("button", "日付が変わりました。", (0.037, 0.7906, 0.9278, 0.1167), "secondary"),
            _el("button", "×タイトルへ", (0.3241, 0.876, 0.3537, 0.0625), "secondary"),
        ],
        ts=200.0,
    )
    reset_2 = deepcopy(reset_1)
    reset_2.ts = 201.0
    title_1 = p.View(
        [
            _el("text", "VER.3.7.1", (0.1, 0.9, 0.3, 0.03)),
            _el("text", "BANDAI NAMCO", (0.1, 0.94, 0.5, 0.03)),
            _el("text", "TAP TO START", (0.25, 0.75, 0.5, 0.05)),
        ],
        ts=202.0,
    )
    title_2 = deepcopy(title_1)
    title_2.ts = 203.0
    login_1 = p.View(
        [
            _el("text", "LOGIN BONUS", (0.2, 0.12, 0.6, 0.05)),
            _el("text", "ログインボーナス", (0.2, 0.18, 0.6, 0.05)),
        ],
        ts=204.0,
    )
    login_2 = deepcopy(login_1)
    login_2.ts = 205.0
    notice_1 = p.View(
        [
            _el("dialog", "+", (0.05, 0.2, 0.9, 0.6)),
            _el("text", "お知らせ", (0.1, 0.22, 0.8, 0.05)),
            _el("button", "閉じる", (0.3, 0.82, 0.4, 0.06), "secondary"),
        ],
        ts=206.0,
    )
    notice_2 = deepcopy(notice_1)
    notice_2.ts = 207.0
    consult_1 = _consult_hub_view(208.0, 480, 100)

    seen_1 = []
    orig_scout = p.scout_scene

    def _spy(view, state, **kwargs):
        seen_1.append((state.p_points, state.consult_delete_count, list(state.deck), list(state.consult_bought_slots)))
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", _spy)
    run1 = FakeProduceRun(
        [reset_1, reset_2, title_1, title_2, login_1, login_2, notice_1, notice_2, consult_1],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": target1,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=d1,
    )
    out1 = asyncio.run(p.produce_play(run1))
    assert "reached max_steps=1" in out1
    assert seen_1[0][0] == 480
    assert seen_1[0][1] == 0
    assert "勢い任せ+" in seen_1[0][2]
    assert [2, 4] in seen_1[0][3]

    # 2. Parked `opening == "consult"` when `prior_history` ends with reopen + unreceipted delete.
    d2 = tmp_path / "case2"
    target2, _ = _build_fixture(d2, with_reopen_seg=True)
    seen_1.clear()
    run2 = FakeProduceRun(
        [_consult_hub_view(300.0, 480, 100), _consult_hub_view(301.0, 480, 100)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": target2,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=d2,
    )
    out2 = asyncio.run(p.produce_play(run2))
    assert "reached max_steps=1" in out2
    assert seen_1[0][0] == 480
    assert seen_1[0][1] == 0
    assert "勢い任せ+" in seen_1[0][2]
    assert [2, 4] in seen_1[0][3]

    # 3. Negative tests:
    # (a) When live `相談` shows `p_points=380` / `削除 125` (delete DID commit), does NOT roll back.
    d3 = tmp_path / "case3"
    target3, _ = _build_fixture(d3, with_reopen_seg=True)
    st3 = p.ProduceState(run_id="neg3", idol="葛城リーリヤ【Agitato】", plan="センス")
    p.campaign_state.restore(d3, st3, expected_id=target3)
    st3._reopened_from_title = True
    assert p._reconcile_unreceipted_consult_delete_after_reopen(d3, st3, _consult_hub_view(400.0, 380, 125)) is False
    assert st3.p_points == 380 and st3.consult_delete_count == 1 and "勢い任せ+" not in st3.deck

    # (b) When `run_sha256` fails, does NOT roll back and parked `opening == "consult"` fails closed.
    d4 = tmp_path / "case4"
    target4, _ = _build_fixture(d4, with_reopen_seg=True, bad_sha=True)
    st4 = p.ProduceState(run_id="neg4", idol="葛城リーリヤ【Agitato】", plan="センス")
    p.campaign_state.restore(d4, st4, expected_id=target4)
    st4._reopened_from_title = True
    assert p._reconcile_unreceipted_consult_delete_after_reopen(d4, st4, _consult_hub_view(410.0, 480, 100)) is False
    assert st4.p_points == 380 and st4.consult_delete_count == 1
    run4 = FakeProduceRun(
        [_consult_hub_view(420.0, 480, 100), _consult_hub_view(421.0, 480, 100)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": target4,
            "dry_run": "0",
            "max_steps": "1",
        },
        data_dir=d4,
    )
    out4 = asyncio.run(p.produce_play(run4))
    assert out4.startswith("stopped safely: untouched shop verification failed")
    assert run4.taps == []


def test_single_card_reveal_thrilling_post_lesson_and_banner_icon_matching():
    """Week 14 20261217-223846 seq 1702: post-lesson スリリング reveal + banner icon glyph (`因...`) + upgrade checks."""
    # a) Exact Week 14 スリリング reveal over `Vo.レッスン SP` (`event_choice` -> `popup_reward`).
    thrilling_view = p.View(
        [
            _el("button", "Vo.レッスン SP", (0.044, 0.029, 0.250, 0.092), "secondary"),
            _el("button", "700 審査基準", (0.735, 0.029, 0.222, 0.092), "secondary"),
            _el("text", "22/36", (0.444, 0.050, 0.140, 0.029)),
            _el("tile", "スリリング", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
            _el("button", "スリリング", (0.380, 0.612, 0.240, 0.036), "secondary"),
            _el("button", "因スリリング", (0.106, 0.659, 0.789, 0.045), "primary"),
            _el("text", "好調5ターン", (0.300, 0.715, 0.400, 0.028)),
            _el("text", "スキルカード使用数追加+1", (0.250, 0.745, 0.500, 0.028)),
            _el("text", "スキルカードを引く", (0.300, 0.775, 0.400, 0.028)),
            _el("text", "眠気を山札のランダムな位置に生成", (0.200, 0.805, 0.600, 0.025)),
            _el("text", "レッスン中1回", (0.350, 0.832, 0.300, 0.025)),
        ],
        ts=10.0,
    )
    assert p.inspect_produce_screen(thrilling_view).kind == "popup_reward"
    st = p.ProduceState(
        "w14-thrilling",
        campaign_origin="origin",
        week=14,
        deck=["眠気", "スリリング"],
        history=[
            {
                "week": 14,
                "ts": 5.0,
                "screen": "card_pick",
                "recommendation": {"action": "confirm_card", "pick": "スリリング"},
                "planned_tap": {"label": "受け取る"},
                "offer_deck": ["眠気"],
            }
        ],
    )
    hit = p._single_card_reveal(thrilling_view, st)
    assert hit == (thrilling_view.find("因スリリング", ("button",)), "スリリング")

    guard = p.ProduceGuard()
    report = asyncio.run(p._scout_live_scene(SimpleNamespace(), thrilling_view, st, 8, guard))
    assert report["screen"] == "popup_reward"
    assert report["recommendation"] == {
        "action": "dismiss_popup",
        "acquired_card": "スリリング",
        "receipt_only": True,
        "cues": ["card_popup"],
    }
    tap = report["planned_tap"]
    assert tap is not None and tap["label"] == "スリリング"
    assert p._anchored_tap(thrilling_view, tap)
    assert guard.check_tap(thrilling_view, tap["label"], tap["reason"])["decision"] == "allow"

    # b) Upgraded card reveal with leading icon glyph (`card='楽観的'`, `label='楽観的+'`, `title='因楽観的+'`) accepted;
    # mismatched upgrade suffix (`label='楽観的'`, `title='因楽観的+'`) rejected.
    upgraded_els = [
        _el("button", "Da.レッスン", (0.044, 0.029, 0.222, 0.092), "secondary"),
        _el("tile", "楽観的", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
        _el("text", "楽観的+", (0.413, 0.612, 0.172, 0.025)),
        _el("button", "因楽観的+", (0.106, 0.659, 0.789, 0.045), "primary"),
        _el("text", "好調4ターン", (0.350, 0.720, 0.300, 0.028)),
        _el("text", "好調状態の場合、集中+1", (0.250, 0.752, 0.500, 0.028)),
    ]
    st_up = p.ProduceState(
        "w14-up",
        campaign_origin="origin",
        week=14,
        deck=["眠気", "楽観的+"],
        history=[
            {
                "week": 14,
                "ts": 5.0,
                "screen": "card_pick",
                "recommendation": {"action": "confirm_card", "pick": "楽観的+"},
                "planned_tap": {"label": "受け取る"},
                "offer_deck": ["眠気"],
            }
        ],
    )
    up_hit = p._single_card_reveal(p.View(upgraded_els, ts=10.0), st_up)
    assert up_hit is not None and up_hit[1] == "楽観的+" and up_hit[0].text == "因楽観的+"

    mismatched_els = [
        _el("text", "楽観的", e.box) if e.text == "楽観的+" else e
        for e in upgraded_els
    ]
    st_base = p.ProduceState(
        "w14-mismatch",
        campaign_origin="origin",
        week=14,
        deck=["眠気", "楽観的"],
        history=[
            {
                "week": 14,
                "ts": 5.0,
                "screen": "card_pick",
                "recommendation": {"action": "confirm_card", "pick": "楽観的"},
                "planned_tap": {"label": "受け取る"},
                "offer_deck": ["眠気"],
            }
        ],
    )
    assert p._single_card_reveal(p.View(mismatched_els, ts=10.0), st_base) is None


def test_single_card_reveal_rejects_missing_header_blocked_controls_or_missing_receipt():
    base_els = [
        _el("tile", "スリリング", (0.367, 0.438, 0.269, 0.170), tile_class="card"),
        _el("button", "スリリング", (0.380, 0.612, 0.240, 0.036), "secondary"),
        _el("button", "因スリリング", (0.106, 0.659, 0.789, 0.045), "primary"),
        _el("text", "レッスン中1回", (0.350, 0.830, 0.300, 0.025)),
    ]

    def _state(*, with_receipt: bool = True):
        history = (
            [
                {
                    "week": 14,
                    "ts": 5.0,
                    "screen": "card_pick",
                    "recommendation": {"action": "confirm_card", "pick": "スリリング"},
                    "planned_tap": {"label": "受け取る"},
                    "offer_deck": ["眠気"],
                }
            ]
            if with_receipt
            else []
        )
        return p.ProduceState("w14-neg", campaign_origin="origin", week=14, deck=["眠気", "スリリング"], history=history)

    # 1. Missing top-left produce header (`レッスン中1回` at y=0.83 alone must NOT count).
    assert p._single_card_reveal(p.View(base_els, ts=10.0), _state()) is None

    # 2. Blocked controls (`選択` / `交換`) with valid top-left header.
    with_header = [_el("button", "Vo.レッスン SP", (0.044, 0.029, 0.250, 0.092), "secondary"), *base_els]
    assert p._single_card_reveal(p.View(with_header, ts=10.0), _state()) is not None
    for blocker in (
        _el("button", "選択", (0.350, 0.880, 0.300, 0.050), "secondary"),
        _el("button", "交換", (0.350, 0.880, 0.300, 0.050), "secondary"),
    ):
        assert p._single_card_reveal(p.View([*with_header, blocker], ts=10.0), _state()) is None

    # 3. Missing prior `confirm_card` receipt.
    assert p._single_card_reveal(p.View(with_header, ts=10.0), _state(with_receipt=False)) is None


def test_passive_pitem_acquire_toast_not_misclassified_as_drink_pick():
    """Exact Run #1 W2 `seq=726` (`scene-229.png`): passive `Pアイテム獲得時` toast must not be `drink_pick`."""
    seq_726 = p.View(
        [
            _el("button", "中間まで 8週", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("icon", "210", (0.213, 0.1719, 0.1481, 0.1052)),
            _el("icon", "192", (0.4333, 0.1719, 0.1481, 0.1052)),
            _el("icon", "302", (0.6815, 0.1854, 0.1185, 0.0896)),
            _el(
                "button",
                "Pアイテム獲得時、ビジュアル 上昇+11（プロデュース中6 回)",
                (0.037, 0.3417, 0.6315, 0.0938),
                "secondary",
            ),
            _el("button", "広", (0.0556, 0.7083, 0.3926, 0.0333), "dim"),
            _el("text", "31/36", (0.4481, 0.05, 0.1537, 0.0292)),
            _el("text", "80", (0.5407, 0.0823, 0.0685, 0.0292)),
            _el("text", "C", (0.6889, 0.1906, 0.0667, 0.0365)),
            _el("text", "/3000", (0.2315, 0.274, 0.1093, 0.0219)),
            _el("text", "/3000", (0.4519, 0.274, 0.1093, 0.0219)),
            _el("text", "/3000", (0.6667, 0.2729, 0.1204, 0.025)),
            _el("text", "……ふふ、明日は筋肉痛で動けないね。", (0.1222, 0.7656, 0.6333, 0.024)),
            _el("text", "+'", (0.8889, 0.9333, 0.037, 0.0177)),
        ],
        ts=1797878239.074624,
    )
    info = p.inspect_produce_screen(seq_726)
    assert info.kind == "unknown", info
    rep = p.scout_scene(seq_726, p.ProduceState("w2-pitem-toast", week=2))
    assert rep["screen"] == "unknown", rep
    assert rep["planned_tap"] is None

    for toast in (
        "Pドリンク獲得時、ボーカル上昇+7",
        "スキルカード獲得時、ダンス上昇+5",
        "メンタルスキルカード獲得 時、 ビジュアル上昇+2",
    ):
        v = p.View(
            [
                _el("button", "中間まで 8週", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", toast, (0.037, 0.3417, 0.6315, 0.0938), "secondary"),
                _el("button", "広", (0.0556, 0.7083, 0.3926, 0.0333), "dim"),
                _el("text", "31/36", (0.4481, 0.05, 0.1537, 0.0292)),
                _el("text", "80", (0.5407, 0.0823, 0.0685, 0.0292)),
            ],
            ts=1797878240.0,
        )
        assert p.inspect_produce_screen(v).kind == "unknown", toast
        rep_t = p.scout_scene(v, p.ProduceState("w2-toast", week=2))
        assert rep_t["screen"] == "unknown", rep_t
        assert rep_t["planned_tap"] is None


def test_consult_acquired_card_reveal_text_banner_over_dimmed_shop_bar():
    """Exact Run #1 W8 `seq=1765` (`前途洋々`): 2-line card reveal with `text` gold banner."""
    seq_1765 = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "-35", (0.2352, 0.075, 0.1519, 0.0292), "secondary"),
            _el("button", "カスタマイズ確認", (0.0667, 0.3031, 0.2074, 0.0385), "secondary"),
            _el("button", "75", (0.0833, 0.6271, 0.1907, 0.026), "dim"),
            _el("text", "+", (0.1278, 0.6771, 0.0148, 0.0083)),
            _el("text", "パラメータ+8", (0.1426, 0.7135, 0.2593, 0.025)),
            _el("text", "元気+7", (0.2389, 0.7396, 0.1333, 0.0292)),
            _el("text", "前途洋々", (0.4463, 0.6667, 0.1537, 0.0281)),
            _el("button", "あと1回", (0.0815, 0.8063, 0.1407, 0.025), "dim"),
            _el("button", "リフレッシュ", (0.0259, 0.8313, 0.2537, 0.0312), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
            _el("text", "32/36", (0.4481, 0.0396, 0.1519, 0.0292)),
            _el("text", "75", (0.5352, 0.0708, 0.0759, 0.0333)),
            _el("text", "前途洋々", (0.2815, 0.1344, 0.1667, 0.0312)),
            _el("text", "パラメータ+8", (0.313, 0.1719, 0.2593, 0.0271)),
            _el("text", "元気+7", (0.4056, 0.201, 0.1333, 0.0292)),
            _el("text", "強化確認", (0.1056, 0.2656, 0.1278, 0.026)),
            _el("text", "前途洋々", (0.4333, 0.6125, 0.1315, 0.026)),
            _el("tile", "ノートの端の決意", (0.7333, 0.376, 0.1759, 0.099), tile_class="card"),
            _el("tile", "前途洋々", (0.0667, 0.1385, 0.2056, 0.1146), tile_class="card"),
            _el("tile", "ルイボスティ一", (0.7315, 0.5219, 0.1796, 0.099), tile_class="drink"),
            _el("tile", "前途洋々", (0.3556, 0.4292, 0.2907, 0.1854), tile_class="card"),
            _el("tile", "ブーストエキス", (0.0907, 0.5229, 0.1648, 0.0969), tile_class="drink"),
            _el("tile", "前途洋々", (0.087, 0.376, 0.1796, 0.1), tile_class="card"),
        ],
        ts=1797883106.8092027,
    )
    st = p.ProduceState(
        "w8-consult-text-banner",
        week=8,
        plan="ロジック",
        dry_run=False,
        p_points=75,
        deck=["笑顔の基本", "前途洋々"],
        history=[
            {
                "week": 8,
                "ts": 1797883088.545352,
                "screen": "consult",
                "recommendation": {
                    "best": {"kind": "confirm_exchange", "item_kind": "buy_card", "target": "前途洋々", "price": 35}
                },
                "planned_tap": {"label": "交換"},
            }
        ],
    )

    got = p._consult_purchase_receipt(seq_1765, st)
    assert got is not None
    banner, card_name, item_kind = got
    assert card_name == "前途洋々" and item_kind == "buy_card"
    # Must target the gold banner (`y≈0.68075`), not the card-bottom label (`y≈0.6255`).
    assert banner.box == (0.4463, 0.6667, 0.1537, 0.0281)

    rep = p.scout_scene(seq_1765, st)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "前途洋々",
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "前途洋々"
    assert abs(rep["planned_tap"]["point"][1] - 0.68075) < 1e-4
    assert st.deck.count("前途洋々") == 1

    # Active `相談` shop screen (no oversized reveal tile, active `交換する`/`終了`) must NOT match.
    active_shop = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "75", (0.5352, 0.0708, 0.0759, 0.0333)),
            _el("text", "前途洋々", (0.2815, 0.1344, 0.1667, 0.0312)),
            _el("text", "パラメータ+8", (0.313, 0.1719, 0.2593, 0.0271)),
            _el("text", "元気+7", (0.4056, 0.201, 0.1333, 0.0292)),
            _el("tile", "前途洋々", (0.087, 0.376, 0.1796, 0.1), tile_class="card"),
            _el("tile", "ノートの端の決意", (0.7333, 0.376, 0.1759, 0.099), tile_class="card"),
            _el("button", "リフレッシュ", (0.0259, 0.8313, 0.2537, 0.0312), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "primary"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=1797883107.5,
    )
    assert p._consult_purchase_receipt(active_shop, st) is None
    assert p.inspect_produce_screen(active_shop).kind == "consult"

    # Active `primary` `交換する` even with the reveal elements present must still reject.
    active_confirm_overlay = deepcopy(seq_1765)
    active_confirm_overlay.find("交換する").state = "primary"
    assert p._consult_purchase_receipt(active_confirm_overlay, st) is None

    # `交換確認` confirm-purchase modal must NOT be misclassified as `popup_reward`.
    exchange_confirm = p.View(
        [
            _el("dialog", "交換確認", (0.08, 0.28, 0.84, 0.44)),
            _el("text", "Pポイントを消費してスキルカードと交換しますか？", (0.14, 0.45, 0.72, 0.04)),
            _el("text", "前途洋々", (0.4463, 0.6667, 0.1537, 0.0281)),
            _el("text", "パラメータ+8", (0.1426, 0.7135, 0.2593, 0.025)),
            _el("text", "元気+7", (0.2389, 0.7396, 0.1333, 0.0292)),
            _el("button", "キャンセル", (0.12, 0.82, 0.34, 0.06), "secondary"),
            _el("button", "交換する", (0.54, 0.82, 0.34, 0.06), "primary"),
        ],
        ts=1797883108.0,
    )
    assert p._consult_purchase_receipt(exchange_confirm, st) is None
    assert p.inspect_produce_screen(exchange_confirm).kind == "consult"

    # Missing prior `confirm_exchange` history must reject.
    st_no_hist = p.ProduceState("w8-no-hist", week=8, p_points=75, deck=["前途洋々"])
    assert p._consult_purchase_receipt(seq_1765, st_no_hist) is None


def test_w4_vi_lesson_ssr_card_reveal_icon_banner_dismiss_and_guard_20261221_224658():
    """Exact Run #2 W4 `Vi.レッスン` SSR reveal (`seq=961`/`965`, `輝くキミへ`) must classify as
    `popup_reward` (`dismiss_popup`, `receipt_only=True`) and pass `ProduceGuard.check_tap`,
    while genuine `event_choice` screens remain `event_choice`."""
    from gk.agent.produce_guard import ProduceGuard

    seq_961 = p.View(
        [
            _el("button", "獲得ガイド", (0.7444, 0.326, 0.1778, 0.0312), "dim"),
            _el("button", "輝くキミへ", (0.35, 0.5969, 0.3019, 0.051), "secondary"),
            _el("button", "因 輝くキミへ", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("text", "Vi.レッスン", (0.0778, 0.0281, 0.1537, 0.0208)),
            _el("text", "45145", (0.4315, 0.0365, 0.1796, 0.0323)),
            _el("text", "審查基準", (0.7833, 0.0271, 0.1204, 0.0208)),
            _el("text", "80", (0.537, 0.0729, 0.0722, 0.0281)),
            _el("text", "300", (0.7481, 0.0667, 0.063, 0.0187)),
            _el("text", "の30%", (0.1574, 0.5177, 0.1, 0.0229)),
            _el("text", "重複不", (0.1574, 0.5469, 0.0944, 0.0219)),
            _el("text", "国", (0.3574, 0.5531, 0.0352, 0.0177)),
            _el("text", "やる気消費4", (0.1833, 0.7135, 0.1981, 0.025)),
            _el("text", "スキルカード使用数追加+1", (0.1907, 0.7427, 0.4759, 0.024)),
            _el("text", "以降、スキルカード使用時、", (0.1426, 0.7688, 0.4648, 0.026)),
            _el("text", "好印象の", (0.6778, 0.7688, 0.1463, 0.025)),
            _el("text", "30％分パラメータ上昇", (0.1185, 0.799, 0.35, 0.024)),
            _el("text", "重複不可レッスン中1回", (0.1148, 0.826, 0.3722, 0.025)),
            _el("tile", "輝くキ三へ", (0.3444, 0.4208, 0.313, 0.1969), tile_class="card"),
        ],
        ts=1797893500.8652432,
    )

    info = p.inspect_produce_screen(seq_961)
    assert info.kind == "popup_reward"
    assert "card_popup" in info.cues
    assert info.acquired_card == "輝くキミへ"
    assert p.classify_produce_screen(seq_961) == "popup_reward"

    offer_deck = ["笑顔の基本", "本番前夜"]
    st = p.ProduceState(
        "20261221-224658-初-legend-葛城リーリヤ_白線_",
        week=4,
        p_points=80,
        deck=[*offer_deck, "輝くキミへ"],
        campaign_origin="20261221-222818-初-legend-葛城リーリヤ_白線_",
        history=[
            {
                "ts": 1797893496.0,
                "week": 4,
                "screen": "card_pick",
                "recommendation": {"action": "confirm_card", "pick": "輝くキミへ"},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.85], "reason": "confirm card"},
                "offer_deck": offer_deck,
            }
        ],
    )

    rep = p.scout_scene(seq_961, st)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["receipt_only"] is True
    assert rep["recommendation"]["acquired_card"] == "輝くキミへ"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "輝くキミへ"
    assert st.deck.count("輝くキミへ") == 1

    guard = ProduceGuard()
    check = guard.check_tap(seq_961, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert check["decision"] == "allow"

    # `_confirmed_card_reveal_result` fallback also accepts the `因 輝くキミへ` primary banner.
    fallback = p._confirmed_card_reveal_result(seq_961, st, {})
    assert fallback is not None
    assert fallback["screen"] == "popup_reward"
    assert fallback["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "輝くキミへ",
    }

    # Genuine `event_choice` screen with single-line `審查基準` HUD stays `event_choice`.
    real_event = p.View(
        [
            _el("text", "Vi.レッスン", (0.0778, 0.0281, 0.1537, 0.0208)),
            _el("text", "45145", (0.4315, 0.0365, 0.1796, 0.0323)),
            _el("text", "審查基準", (0.7833, 0.0271, 0.1204, 0.0208)),
            _el("text", "80", (0.537, 0.0729, 0.0722, 0.0281)),
            _el("button", "もっと練習しよう", (0.0741, 0.52, 0.8519, 0.0583), "secondary"),
            _el("button", "少し休憩しよう", (0.0741, 0.60, 0.8519, 0.0583), "primary"),
            _el("button", "早送り", (0.7889, 0.9187, 0.1741, 0.0375), "secondary"),
        ],
        ts=1797893505.0,
    )
    assert p.classify_produce_screen(real_event) == "event_choice"


def test_w17_consult_tall_card_reveal_occluded_controls_and_resume_20261222_011049(tmp_path, monkeypatch):
    """Exact Run #2 W17 `相談` tall acquired-card reveal (`seq=654`/`655`, `キセキの魔法`) where the
    7-line effect box covers `リフレッシュ`/`交換する` and clips `終了` to a `text` element must
    classify as `popup_reward` (`dismiss_popup`, `receipt_only=True`), pass `ProduceGuard.check_tap`,
    and recover cleanly on `resume_campaign` with `confirm_exchange` in `prior_history`."""
    from unittest.mock import patch
    from gk.agent import terminal
    from gk.agent.produce_guard import ProduceGuard

    def _seq_654_view(ts: float = 1797902070.5709734) -> p.View:
        return p.View(
            [
                _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "カスタマイズ確認", (0.0667, 0.3031, 0.2074, 0.0385), "secondary"),
                _el("icon", "SALE", (0.1389, 0.4, 0.0852, 0.0865)),
                _el("button", "P", (0.0833, 0.6271, 0.0815, 0.026), "dim"),
                _el("button", "70", (0.1648, 0.6271, 0.1093, 0.026), "dim"),
                _el("icon", "SALE 1007", (0.1222, 0.5635, 0.0926, 0.0854)),
                _el("button", "キセキの魔法", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("icon", "2枚以上の場合、", (0.1167, 0.75, 0.2444, 0.101)),
                _el("text", "39/45", (0.4463, 0.0396, 0.1519, 0.0292)),
                _el("text", "160", (0.513, 0.074, 0.0944, 0.0271)),
                _el("text", "キセキの魔法", (0.2852, 0.1365, 0.2407, 0.0281)),
                _el("text", "-4", (0.8796, 0.1406, 0.0481, 0.0198)),
                _el("text", "体力消費4", (0.3444, 0.175, 0.1481, 0.0219)),
                _el("text", "好印象が10以上の場合、使用可", (0.3426, 0.201, 0.437, 0.0208)),
                _el("text", "好印象の400％分パラメータ上昇", (0.3556, 0.226, 0.5037, 0.0208)),
                _el("text", "除外以外にあるトラブルカードが", (0.3111, 0.25, 0.5556, 0.024)),
                _el("text", "強化確認", (0.1074, 0.2656, 0.1259, 0.025)),
                _el("text", "2枚以上の場合、", (0.2833, 0.275, 0.2222, 0.024)),
                _el("text", "好印象の400％分パラ", (0.5222, 0.2771, 0.3537, 0.0208)),
                _el("text", "メータ上昇", (0.2852, 0.3021, 0.1574, 0.0219)),
                _el("text", "重複不可レッスン中1回", (0.2852, 0.3281, 0.3352, 0.0208)),
                _el("text", "P", (0.0963, 0.4865, 0.0241, 0.0146)),
                _el("text", "100", (0.1259, 0.4865, 0.0574, 0.0156)),
                _el("text", "110", (0.8148, 0.4844, 0.0556, 0.0187)),
                _el("text", "キセキの魔法", (0.3981, 0.6219, 0.2074, 0.025)),
                _el("text", "5", (0.8352, 0.6344, 0.0167, 0.0094)),
                _el("text", "体力消費4", (0.1833, 0.7135, 0.1648, 0.025)),
                _el("text", "好印象が10以上の場合、使用可", (0.1796, 0.7406, 0.487, 0.025)),
                _el("text", "好印象の400％分パラメータ上昇", (0.1907, 0.7708, 0.563, 0.024)),
                _el("text", "除外以外にあるＴトラブルカードが", (0.1463, 0.8, 0.6111, 0.0208)),
                _el("text", "好印象の400％分パラメータ", (0.4315, 0.826, 0.4444, 0.025)),
                _el("text", "終了", (0.887, 0.8292, 0.0889, 0.0354)),
                _el("text", "上昇", (0.1148, 0.8531, 0.0796, 0.0271)),
                _el("text", "重複不可レッスン中1回", (0.1185, 0.8844, 0.3667, 0.0208)),
                _el("tile", "キセキの魔法", (0.3407, 0.4177, 0.3185, 0.201), tile_class="card"),
                _el("tile", "キセキの魔法", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="card"),
                _el("tile", "本番前夜", (0.7352, 0.376, 0.1759, 0.1), tile_class="card"),
                _el("tile", "リスタート", (0.0907, 0.376, 0.1759, 0.1), tile_class="card"),
                _el("tile", "らしさ", (0.6741, 0.5177, 0.237, 0.1031), tile_class="drink"),
                _el("tile", "特製ハツボシエキス", (0.0889, 0.5219, 0.1667, 0.0969), tile_class="drink"),
            ],
            ts=ts,
        )

    confirm_ts = 1797902035.927931
    prior_confirm = {
        "ts": confirm_ts,
        "step": 45,
        "screen": "consult",
        "week": 17,
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_card",
                "target": "キセキの魔法",
                "slot": [6, 4],
                "price": 100,
            },
            "options": [],
        },
        "planned_tap": {
            "label": "交换",
            "point": [0.69815, 0.90625],
            "reason": "confirm 相談 P-point exchange (キセキの魔法)",
        },
    }

    seq_654 = _seq_654_view()
    st = p.ProduceState(
        "w17-tall-card-reveal",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=17,
        p_points=160,
        deck=["笑顔の基本", "キセキの魔法"],
        prior_history=[deepcopy(prior_confirm)],
    )

    got = p._consult_purchase_receipt(seq_654, st)
    assert got is not None
    banner, card_name, item_kind = got
    assert banner.text == "キセキの魔法"
    assert banner.box == (0.1056, 0.6594, 0.7889, 0.0448)
    assert card_name == "キセキの魔法"
    assert item_kind == "buy_card"

    rep = p.scout_scene(seq_654, st)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "キセキの魔法",
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "キセキの魔法"
    assert st.deck.count("キセキの魔法") == 1
    assert st.p_points == 160

    guard = ProduceGuard()
    check = guard.check_tap(seq_654, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert check["decision"] == "allow"

    # Without prior `confirm_exchange` history, must reject and remain `unknown`.
    st_no_hist = p.ProduceState(
        "w17-no-hist",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=17,
        p_points=160,
        deck=["笑顔の基本", "キセキの魔法"],
    )
    assert p._consult_purchase_receipt(seq_654, st_no_hist) is None
    assert p.scout_scene(seq_654, st_no_hist)["screen"] == "unknown"

    # Without `相談` header, `unknown` scene must not route into `_consult_purchase_receipt_result`.
    no_header = p.View([e for e in seq_654.elements if e.text not in ("相談", "強化確認")], ts=seq_654.ts)
    assert p.classify_produce_screen(no_header) == "unknown"
    assert p.scout_scene(no_header, st)["screen"] == "unknown"

    # Self-contained `resume_campaign` replay on two consecutive `seq=654` frames -> returned `相談` shop.
    syn_root = tmp_path / "w17_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_origin = "20261221-222818-初-legend-葛城リーリヤ_白線_"
    syn_parent = "20261222-011049-初-legend-葛城リーリヤ_白線_"
    base_st = p.ProduceState(
        run_id=syn_origin,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=1,
        p_points=260,
        deck=["笑顔の基本"],
        campaign_origin=syn_origin,
        terminal_version=1,
        started_at=1797890000.0,
        updated_at=1797901000.0,
        history=[{"ts": 1797890010.0, "step": 1, "week": 1, "screen": "week_schedule"}],
    )
    (syn_runs / f"{syn_origin}.json").write_text(json.dumps(base_st.to_dict()), encoding="utf-8")
    parent_st = p.ProduceState(
        run_id=syn_parent,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=17,
        p_points=160,
        deck=["笑顔の基本", "キセキの魔法"],
        campaign_origin=syn_origin,
        campaign_parent=syn_origin,
        campaign_sources=[syn_origin],
        terminal_version=1,
        started_at=1797901849.876,
        updated_at=1797902073.807,
        history=[deepcopy(prior_confirm)],
    )
    (syn_runs / f"{syn_parent}.json").write_text(json.dumps(parent_st.to_dict()), encoding="utf-8")

    s1 = _seq_654_view(1797902070.5709734)
    s2 = _seq_654_view(1797902072.1000000)
    s_shop = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "160", (0.3889, 0.0729, 0.2222, 0.0333), "dim"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3352, 0.0625), "dim"),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), "secondary"),
        ],
        ts=1797902075.0,
    )
    seen_states = []
    orig_scout = p.scout_scene

    def spy_scout(view, state, **kwargs):
        seen_states.append((list(state.consult_bought_slots), state.deck.count("キセキの魔法"), state.p_points))
        return orig_scout(view, state, **kwargs)

    monkeypatch.setattr(p, "scout_scene", spy_scout)
    r = FakeProduceRun(
        [s1, s2, s_shop],
        args={
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_parent,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "2",
        },
        data_dir=syn_root,
    )
    with patch.object(terminal, "shop", return_value=([], None, [])):
        out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=2" in out
    assert [t[0] for t in r.taps] == ["キセキの魔法", "終了"]
    assert seen_states[0] == ([[6, 4]], 1, 160)


def test_w1_jugyo_card_popup_icon_title_banner_dismiss_and_resume_20261222_020756(tmp_path):
    """Exact Run #3 W1 `授業` `私がスター` `card_popup` (`seq=508`, plus `seq=502`/`505` hyphen OCR)
    where the floating card's title strip is classified as `icon` instead of `text`/`button` must
    plan a dismiss tap on the detected primary banner, pass `ProduceGuard.check_tap`, preserve all
    modal/action/dialog safety guards, and recover cleanly on `resume_campaign`."""
    from gk.agent import campaign_state
    from gk.agent.produce_guard import ProduceGuard

    def _seq_508_view(ts: float = 1797905498.8003368, *, banner_text: str = "私がスター") -> p.View:
        return p.View(
            [
                _el("button", "授業 三", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("icon", "私がスター", (0.4093, 0.5396, 0.1722, 0.1094)),
                _el("button", banner_text, (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("text", "40/45", (0.4537, 0.05, 0.1444, 0.0292)),
                _el("text", "80", (0.5389, 0.0833, 0.0722, 0.0292)),
                _el("text", "好印象消費2", (0.1815, 0.7135, 0.1981, 0.025)),
                _el("text", "ターン追加+1", (0.1907, 0.7396, 0.2778, 0.0281)),
                _el("text", "スド使用数追加+1", (0.1907, 0.7698, 0.4759, 0.024)),
                _el("text", "重複不可レッスン中1回", (0.1167, 0.799, 0.3722, 0.024)),
                _el("tile", "私がスター", (0.3407, 0.4177, 0.3185, 0.2021), tile_class="card"),
            ],
            ts=ts,
        )

    seq_508 = _seq_508_view()
    info = p.inspect_produce_screen(seq_508)
    assert info.kind == "popup_reward"
    assert "card_popup" in info.cues
    assert info.acquired_card == "私がスター"

    offer_deck = ["笑顔の基本", "手拍子+", "オトメゴコロ+"]
    prior_confirm = {
        "ts": 1797905494.0,
        "step": 84,
        "week": 1,
        "screen": "card_pick",
        "recommendation": {"pick": "私がスター", "action": "confirm_card"},
        "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547], "reason": "confirm selected skill card (私がスター)"},
        "offer_deck": offer_deck,
    }
    st = p.ProduceState(
        run_id="20261222-020756-初-legend-葛城リーリヤ_白線_",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        week=1,
        p_points=80,
        deck=[*offer_deck, "私がスター"],
        campaign_origin="20261222-020756-初-legend-葛城リーリヤ_白線_",
        history=[deepcopy(prior_confirm)],
    )

    rep = p.scout_scene(seq_508, st)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "cues": ["card_popup"],
        "acquired_card": "私がスター",
        "receipt_only": True,
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "私がスター"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert st.deck.count("私がスター") == 1

    guard = ProduceGuard()
    check = guard.check_tap(seq_508, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert check["decision"] == "allow"

    # OCR prolonged-sound hyphen (`私がスタ-`) on the banner (`seq=502`) also matches cleanly.
    seq_502 = _seq_508_view(ts=1797905496.636604, banner_text="私がスタ-")
    rep_502 = p.scout_scene(seq_502, st)
    assert rep_502["planned_tap"] is not None
    assert rep_502["planned_tap"]["label"] == "私がスタ-"
    assert guard.check_tap(seq_502, rep_502["planned_tap"]["label"], rep_502["planned_tap"]["reason"])["decision"] == "allow"

    # Modal/action/spend buttons or missing below-banner effects must still block the banner fallback.
    for blocker_text in ("決定", "キャンセル", "受け取る", "選択", "交換する"):
        blocked = p.View(
            [*seq_508.elements, _el("button", blocker_text, (0.35, 0.88, 0.30, 0.05), "secondary")],
            ts=seq_508.ts,
        )
        assert p._reward_line(blocked, rep) is None
    no_effects = p.View(
        [e for e in seq_508.elements if e.centre[1] <= 0.70],
        ts=seq_508.ts,
    )
    assert p._single_card_popup_match(no_effects, rep) is None

    # Self-contained `resume_campaign` replay via `campaign_state.restore` + `produce_play`.
    syn_root = tmp_path / "w1_card_popup_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261222-020756-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=1,
        p_points=80,
        deck=[*offer_deck, "私がスター"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1797905276.50663,
        updated_at=1797905500.5134766,
        history=[deepcopy(prior_confirm)],
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    restored = p.ProduceState(
        run_id="resume-check",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        dry_run=False,
    )
    campaign_state.restore(syn_root, restored, expected_id=syn_id)
    rep_resumed = p.scout_scene(seq_508, restored)
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "私がスター"
    assert restored.deck.count("私がスター") == 1
    assert guard.check_tap(seq_508, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    r = FakeProduceRun(
        [_seq_508_view(1797905505.0)],
        args={
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["私がスター"]


def test_card_pick_drink_reveal_overlay_over_support_toast_20261222_022700(tmp_path):
    """Exact Run #3 W7 `seq=3479` (`ブーストエキス`): P-drink reveal overlay over dimmed `card_pick` + support toast.

    When a support passive triggered by skill-card acquisition grants a P-drink (`元気効果のスキルカード獲得時、
    ビジュアルが200以上の場合`), the support toast remains visible above the tap-to-dismiss P-drink reveal
    banner (`硚ブーストエキス` / `ザブーストエキス`). The early `スキルカード獲得時` transition wait must not
    shadow `_card_pick_drink_overlay` when a verified drink banner + effect lines are present.
    """
    from gk.agent import campaign_state
    from gk.agent.produce_guard import ProduceGuard

    def _seq_3479_view(ts: float = 1797907515.0180345, banner_text: str = "硚ブーストエキス") -> p.View:
        return p.View(
            [
                _el("icon", "340", (0.4833, 0.0375, 0.1278, 0.0667)),
                p.El("button", (0.4444, 0.4698, 0.113, 0.1281), "ooSt", "secondary", True),
                _el("button", banner_text, (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("button", "あと2回", (0.7796, 0.8146, 0.137, 0.025), "dim"),
                _el("button", "ード除去", (0.0778, 0.8365, 0.2037, 0.0385), "dim"),
                _el("button", "受け取る", (0.3222, 0.825, 0.3556, 0.0615), "dim"),
                _el("button", "再抽選", (0.7741, 0.8385, 0.1519, 0.0365), "secondary"),
                _el("button", "国", (0.5852, 0.9167, 0.1111, 0.0625), "dim"),
                _el("text", "Vi.レッスン", (0.0778, 0.0281, 0.1537, 0.0208)),
                _el("text", "45/45", (0.4241, 0.0354, 0.1889, 0.0354)),
                _el("text", "審查基準", (0.7833, 0.0271, 0.1204, 0.0208)),
                _el("text", "69", (0.1241, 0.0552, 0.0722, 0.0271)),
                _el("text", "300", (0.7481, 0.0667, 0.063, 0.0187)),
                _el("text", "元気効果のスキルカード獲得時、ビジュアルが200以上", (0.2778, 0.349, 0.6056, 0.0177)),
                _el("text", "の場合", (0.2278, 0.3688, 0.0833, 0.0177)),
                _el("text", "パラメータ上昇量増加30％(3ターン)", (0.1852, 0.7135, 0.5815, 0.024)),
                _el("text", "消費体力減少3ターン", (0.1815, 0.7396, 0.3278, 0.0271)),
                _el("text", "固定体力消費2", (0.1833, 0.7708, 0.2296, 0.024)),
                _el("text", "あと1回", (0.1185, 0.8135, 0.1296, 0.026)),
                _el("badge", "", (0.5204, 0.5385, 0.0167, 0.0083)),
                _el("badge", "", (0.4481, 0.5635, 0.0241, 0.0115)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 1. In-run replay for both `seq=3479` (`硚ブーストエキス`) and live `/api/scene` (`ザブーストエキス`).
    for banner_text in ("硚ブーストエキス", "ザブーストエキス"):
        v = _seq_3479_view(banner_text=banner_text)
        st = p.ProduceState(
            "w7-boost-drink-overlay",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=7,
            p_points=260,
            drinks=["ブーストエキス", "厳選初星ティー", "厳選初星ティー"],
            campaign_origin="20261222-020756-初-legend-葛城リーリヤ_白線_",
        )
        rep = p.scout_scene(v, st)
        assert rep["screen"] == "popup_reward"
        assert rep["parsed"] == {"drink": "ブーストエキス"}
        assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "ブーストエキス"}
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == banner_text
        assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
        assert st.drinks == ["ブーストエキス", "厳選初星ティー", "厳選初星ティー"]
        check = guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
        assert check["decision"] == "allow"

    # 2. Negative safety checks:
    #    a) Modal/confirm/spend buttons must block `_card_pick_drink_overlay` and fall back to wait.
    base_v = _seq_3479_view(banner_text="ザブーストエキス")
    st_neg = p.ProduceState("w7-boost-neg", idol="葛城リーリヤ【白線】", plan="ロジック", week=7)
    for blocker_text in ("決定", "キャンセル", "交換する", "購入", "使う", "捨てる", "再抽選する"):
        blocked = p.View(
            [*base_v.elements, _el("button", blocker_text, (0.35, 0.88, 0.30, 0.05), "secondary")],
            ts=base_v.ts,
        )
        assert p._card_pick_drink_overlay(blocked, p.parse_card_offers(blocked)) is None
        rep_b = p.scout_scene(blocked, st_neg)
        assert rep_b["planned_tap"] is None
        assert (rep_b.get("recommendation") or {}).get("action") != "dismiss_popup"

    #    b) Missing below-banner effect lines must block the overlay dismiss.
    no_effects = p.View([e for e in base_v.elements if not (0.70 <= e.centre[1] <= 0.80)], ts=base_v.ts)
    rep_ne = p.scout_scene(no_effects, st_neg)
    assert rep_ne["screen"] == "popup_reward"
    assert rep_ne["recommendation"] == {"action": "wait_reward_transition"}
    assert rep_ne["planned_tap"] is None

    #    c) Pure support-passive toast without a drink reveal banner must still wait.
    toast_only = p.View(
        [e for e in base_v.elements if e.text != "ザブーストエキス" and not (0.70 <= e.centre[1] <= 0.80)],
        ts=base_v.ts,
    )
    rep_to = p.scout_scene(toast_only, st_neg)
    assert rep_to["screen"] == "popup_reward"
    assert rep_to["recommendation"] == {"action": "wait_reward_transition"}
    assert rep_to["planned_tap"] is None

    # 3. Self-contained `resume_campaign` replay via `campaign_state.restore` + `scout_scene` + `produce_play`.
    syn_root = tmp_path / "w7_boost_drink_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261222-022700-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=7,
        p_points=260,
        drinks=["ブーストエキス", "厳選初星ティー", "厳選初星ティー"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1797906420.0,
        updated_at=1797907516.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    restored = p.ProduceState(
        run_id="resume-check",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        dry_run=False,
    )
    campaign_state.restore(syn_root, restored, expected_id=syn_id)
    v_live = _seq_3479_view(ts=1797907520.0, banner_text="ザブーストエキス")
    rep_resumed = p.scout_scene(v_live, restored)
    assert rep_resumed["screen"] == "popup_reward"
    assert rep_resumed["recommendation"] == {"action": "dismiss_popup", "drink": "ブーストエキス"}
    assert rep_resumed["planned_tap"] is not None
    assert rep_resumed["planned_tap"]["label"] == "ザブーストエキス"
    assert guard.check_tap(v_live, rep_resumed["planned_tap"]["label"], rep_resumed["planned_tap"]["reason"])["decision"] == "allow"

    r = FakeProduceRun(
        [_seq_3479_view(ts=1797907525.0, banner_text="ザブーストエキス")],
        args={
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out_resume = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out_resume
    assert [t[0] for t in r.taps] == ["ザブーストエキス"]


def test_odekake_pdrink_reveal_primary_banner_20261222_223934_step191(tmp_path):
    """Live regression (`20261222-223934-初-legend-葛城リーリヤ_白線_` week 3 `おでかけ`, step 191):
    After confirming P-drink `特製ハツボシエキス` (`受け取る`, step 186), the P-drink reveal overlay
    shows a single wide primary banner `特製ハツボシエキス` at `y=0.6594` with wrapped 3-fragment
    effect text below (`次に使用する` + `アクティブスキルカードの効果` + `をもう1回発動(1回・1ターン)`).
    It must classify as `popup_reward` (`drink_popup`), match in `supply.drink_effects`, plan an
    allowed tap on `特製ハツボシエキス`, and resume cleanly via `resume_campaign`."""
    guard = p.ProduceGuard()

    def _step_191_view(ts: float = 1797979865.8757207, last_line: str = "消費体力增加1タン") -> p.View:
        return p.View(
            [
                _el("button", "おでかけ", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "特製ハツボシエキス", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("text", "45/45", (0.4481, 0.049, 0.1519, 0.0292)),
                _el("text", "40", (0.5407, 0.0854, 0.0667, 0.025)),
                _el("text", "次に使用する", (0.1093, 0.7115, 0.2222, 0.0271)),
                _el("text", "アクティブスキルカードの効果", (0.3778, 0.7135, 0.4815, 0.024)),
                _el("text", "をもう1回発動(1回・1ターン)", (0.1167, 0.7406, 0.4833, 0.024)),
                _el("text", "固定体力消費2", (0.1833, 0.7698, 0.2296, 0.025)),
                _el("text", last_line, (0.1759, 0.7948, 0.3352, 0.0302)),
                _el("text", "国", (0.7426, 0.9146, 0.0685, 0.0396)),
            ],
            ts=ts,
        )

    for last_line in ("消費体力增加1タン", "消费体力增加1タン"):
        v = _step_191_view(last_line=last_line)
        info = p.inspect_produce_screen(v, guard=guard)
        assert info.kind == "popup_reward"
        assert "drink_popup" in info.cues

        st = p.ProduceState(
            run_id="w3-pdrink-reveal-191",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            week=3,
            drinks=["ブーストエキス", "特製ハツボシエキス"],
        )
        rep = p.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "特製ハツボシエキス"}
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "特製ハツボシエキス"
        assert rep["planned_tap"]["point"] == pytest.approx([0.1056 + 0.7889 / 2, 0.6594 + 0.0448 / 2], abs=1e-4)
        assert st.drinks.count("特製ハツボシエキス") == 1
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Negative safety: missing effect text below banner must block `_standalone_drink_reveal`.
    v_no_effects = p.View([e for e in _step_191_view().elements if e.centre[1] <= 0.70], ts=1797979865.8757207)
    assert p._standalone_drink_reveal(v_no_effects) is None

    # Self-contained `resume_campaign` replay onto step 191.
    syn_root = tmp_path / "w3_pdrink_reveal_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261222-223934-初-legend-葛城リーリヤ_白線_"
    prior_confirm = {
        "ts": 1797979859.6237862,
        "step": 186,
        "week": 3,
        "screen": "drink_pick",
        "recommendation": {
            "pick": "特製ハツボシエキス",
            "action": "confirm_drink",
            "resulting_drinks": ["ブーストエキス", "特製ハツボシエキス"],
        },
        "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547], "reason": "confirm selected P-drink (特製ハツボシエキス)"},
    }
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=3,
        p_points=40,
        drinks=["ブーストエキス", "特製ハツボシエキス"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1797979500.0,
        updated_at=1797979867.0,
        history=[deepcopy(prior_confirm)],
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [_step_191_view(ts=1797979870.0)],
        args={
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["特製ハツボシエキス"]


def test_card_pick_drink_reveal_garbled_effect_w16_step606(tmp_path):
    """Exact Run #4 W16 `Da.レッスン SP` step 606 (`初星ホエイプロテイン`):
    A support passive (`アクティブスキルカード獲得時、...`) displays the P-drink reveal overlay
    on top of the dimmed `card_pick` screen (`力ード除去` dim, `受け取る` dim, `再抽選` secondary),
    with 0 visible skill-card tiles and garbled effect OCR (`スド使用数追加+1`) emitted either as
    an attached `primary` button (step 606) or as `text` (live `/api/scene` seq=44233).
    The exact wide primary P-drink banner must be recognized, allowed by `ProduceGuard`,
    and dismissed cleanly both in-run and via `resume_campaign`.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _step_606_view(ts: float = 1797982669.239267, *, effect_as_button: bool = True) -> p.View:
        effect_el = (
            _el("button", "スド使用数追加+1", (0.1611, 0.7042, 0.7389, 0.0458), "primary")
            if effect_as_button
            else _el("text", "スド使用数追加+1", (0.1611, 0.7042, 0.7389, 0.0458))
        )
        return p.View(
            [
                _el("button", "Da.レッスン asP", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "初星ホエイプロテイン", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                effect_el,
                _el("button", "力ード除去", (0.0759, 0.8365, 0.2093, 0.0385), "dim"),
                _el("button", "受け取る", (0.3222, 0.825, 0.3556, 0.0615), "dim"),
                _el("button", "再抽選", (0.7722, 0.8385, 0.1537, 0.0365), "secondary"),
                _el("text", "45/45", (0.4537, 0.0406, 0.1426, 0.0281)),
                _el("text", "610", (0.513, 0.074, 0.0963, 0.0271)),
                _el("text", "アクティブスキルカ", (0.2296, 0.3583, 0.3148, 0.0302)),
                _el("text", "得時、ビジ", (0.1667, 0.3875, 0.1796, 0.0292)),
                _el("text", "200以上", (0.7833, 0.449, 0.1037, 0.0187)),
                _el("text", "あと1回", (0.1185, 0.8135, 0.1296, 0.026)),
                _el("text", "あと1回", (0.7833, 0.8125, 0.1315, 0.0292)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 1. Both exact step 606 (effect box as primary button) and live seq=44233 (effect as text).
    for effect_as_button in (True, False):
        v = _step_606_view(effect_as_button=effect_as_button)
        st = p.ProduceState(
            run_id="w16-step606-protein-overlay",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=16,
            p_points=610,
            drinks=["厳選初星ブレンド", "ホットコーヒー"],
            campaign_origin="20261222-223934-初-legend-葛城リーリヤ_白線_",
        )
        rep = p.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["parsed"] == {"drink": "初星ホエイプロテイン"}
        assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "初星ホエイプロテイン"}
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "初星ホエイプロテイン"
        assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
        assert "初星ホエイプロテイン" in st.drinks
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Negative safety checks: danger/confirm buttons and unrelated primary buttons still block.
    base_v = _step_606_view(effect_as_button=True)
    for blocker_text in ("決定", "キャンセル", "交換する", "購入", "使う", "捨てる", "再抽選する"):
        blocked = p.View(
            [*base_v.elements, _el("button", blocker_text, (0.35, 0.88, 0.30, 0.05), "secondary")],
            ts=base_v.ts,
        )
        assert p._card_pick_drink_overlay(blocked, p.parse_card_offers(blocked)) is None
    unrelated_primary = p.View(
        [*base_v.elements, _el("button", "次へ", (0.35, 0.50, 0.30, 0.05), "primary")],
        ts=base_v.ts,
    )
    assert p._card_pick_drink_overlay(unrelated_primary, p.parse_card_offers(unrelated_primary)) is None

    # 3. Self-contained `resume_campaign` replay onto parked step 606.
    syn_root = tmp_path / "w16_step606_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261222-230221-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=16,
        stamina=45,
        max_stamina=45,
        p_points=610,
        stats={"vo": 754, "da": 813, "vi": 2109},
        deck=["止められない想い+", "前途洋々"],
        drinks=["厳選初星ブレンド", "ホットコーヒー"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1797981000.0,
        updated_at=1797982670.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [_step_606_view(ts=1797982680.0, effect_as_button=True)],
        args={
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["初星ホエイプロテイン"]


def test_consult_acquired_card_reveal_blank_tile_and_icon_prefix_w8_step7(tmp_path):
    """Exact Run #5 W8 `相談` step 7 (`ファンシーチャーム+`, `640 -> 530 P`):
    Post-purchase card-acquired overlay over `相談` with `X終了` dimmed, `交換する` degraded to `text`,
    centered large card reveal tile having blank OCR (`text=''`), and wide primary banner
    (`ファンシーチャーム+` in step 7, `+ ファンシーチャーム+` in steps 4-6).
    Must be recognized by `_consult_purchase_receipt`, allowed by `ProduceGuard`,
    and recovered cleanly via `resume_campaign`.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _step_7_view(ts: float = 1797999606.1736352, *, banner_text: str = "ファンシーチャーム+") -> p.View:
        return p.View(
            [
                _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "P 110", (0.0833, 0.4823, 0.1463, 0.026), "dim"),
                _el("icon", "SALE", (0.1315, 0.5552, 0.087, 0.0792)),
                _el("button", "50 3", (0.0815, 0.6271, 0.1926, 0.025), "dim"),
                _el("button", banner_text, (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("button", "X終了", (0.7852, 0.8167, 0.2148, 0.0625), "dim"),
                _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
                _el("text", "43/45", (0.4519, 0.0385, 0.1481, 0.0312)),
                _el("text", "530", (0.5093, 0.0719, 0.1, 0.0312)),
                _el("text", "ファンシーチャーム+", (0.287, 0.1365, 0.3815, 0.0271)),
                _el("text", "好印象+5", (0.413, 0.174, 0.1593, 0.025)),
                _el("text", "以降、", (0.313, 0.2021, 0.1278, 0.026)),
                _el("text", "M", (0.4704, 0.2073, 0.0407, 0.0156)),
                _el("text", "メンタルスキルカード使", (0.5074, 0.2031, 0.3833, 0.024)),
                _el("text", "用時、", (0.2796, 0.2281, 0.0963, 0.0302)),
                _el("text", "好印象+1", (0.4444, 0.2292, 0.1648, 0.0281)),
                _el("text", "カスタマイズ確認", (0.0741, 0.2667, 0.1944, 0.024)),
                _el("text", "重複不可レッスン中1回", (0.2815, 0.2583, 0.3741, 0.025)),
                _el("text", "SALE", (0.1389, 0.4688, 0.0759, 0.0177)),
                _el("text", "100", (0.8, 0.4844, 0.0704, 0.0198)),
                _el("text", "ファンシーチャーム+", (0.3685, 0.6083, 0.2685, 0.025)),
                _el("text", "75", (0.8148, 0.6292, 0.0444, 0.0208)),
                _el("text", "に", (0.1926, 0.7094, 0.0537, 0.0302)),
                _el("text", "好印象+5", (0.2426, 0.7115, 0.1611, 0.0281)),
                _el("text", "以降、", (0.1407, 0.7396, 0.1611, 0.0281)),
                _el("text", "Mメンタルスキルカード使用", (0.2815, 0.7406, 0.4741, 0.026)),
                _el("text", "時、", (0.113, 0.7677, 0.0759, 0.0281)),
                _el("text", "好印象+1", (0.1833, 0.7688, 0.2185, 0.025)),
                _el("text", "重複不可レッスン中1回", (0.1167, 0.799, 0.3722, 0.024)),
                _el("text", "リフレッシュ", (0.0278, 0.8323, 0.2426, 0.0312)),
                _el("text", "交換する", (0.4426, 0.8313, 0.1722, 0.0323)),
                _el("tile", "ファンシーチャーム", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="card"),
                _el("tile", "", (0.363, 0.4344, 0.2759, 0.174), tile_class="card"),
                _el("tile", "気合十分！", (0.7333, 0.3771, 0.1778, 0.099), tile_class="card"),
                _el("tile", "本番前夜", (0.0907, 0.376, 0.1759, 0.099), tile_class="card"),
                _el("tile", "烏龍茶", (0.0907, 0.5219, 0.1685, 0.0979), tile_class="drink"),
                _el("tile", "パワフル漢方ドリンク", (0.7296, 0.5219, 0.1815, 0.099), tile_class="drink"),
            ],
            ts=ts,
        )

    confirm_history = [
        {
            "week": 8,
            "ts": 1797999600.0204332,
            "screen": "consult",
            "p_points": 640,
            "recommendation": {
                "best": {
                    "kind": "confirm_exchange",
                    "item_kind": "buy_card",
                    "target": "ファンシーチャーム+",
                    "slot": [6, 4],
                    "price": 110,
                }
            },
            "planned_tap": {"label": "交換", "point": [0.65, 0.65], "reason": "confirm 相談 P-point exchange (ファンシーチャーム+)"},
        }
    ]
    guard = ProduceGuard()

    # 1. Both exact step 7 (`ファンシーチャーム+`) and steps 4-6 (`+ ファンシーチャーム+`) dismiss cleanly.
    for banner_text in ("ファンシーチャーム+", "+ ファンシーチャーム+"):
        v = _step_7_view(banner_text=banner_text)
        st = p.ProduceState(
            run_id="w8-step7-fancy-charm",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            week=8,
            p_points=530,
            deck=["笑顔の基本", "ファンシーチャーム+"],
            history=deepcopy(confirm_history),
        )
        rep = p.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "ファンシーチャーム+",
        }
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == banner_text
        assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
        assert st.deck.count("ファンシーチャーム+") == 1
        assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Negative safety checks: active primary `交換する` or mismatched non-empty center tile must reject.
    st_neg = p.ProduceState(
        run_id="w8-step7-neg",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=8,
        p_points=530,
        deck=["笑顔の基本", "ファンシーチャーム+"],
        history=deepcopy(confirm_history),
    )
    active_confirm = _step_7_view()
    active_confirm = p.View(
        [*active_confirm.elements, _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), "primary")],
        ts=active_confirm.ts,
    )
    assert p._consult_purchase_receipt(active_confirm, st_neg) is None

    wrong_tile = _step_7_view()
    center_tile = next(t for t in wrong_tile.all("tile") if t.tile_class == "card" and t.box[2] >= 0.22)
    center_tile.text = "本番前夜"
    assert p._consult_purchase_receipt(wrong_tile, st_neg) is None

    # 3. Self-contained `resume_campaign` replay onto parked step 7 (`交換する` is `text`, not `button`).
    syn_root = tmp_path / "w8_step7_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261223-041923-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=8,
        stamina=43,
        max_stamina=45,
        p_points=530,
        stats={"vo": 350, "da": 420, "vi": 680},
        deck=["笑顔の基本", "ファンシーチャーム+"],
        drinks=["烏龍茶"],
        history=deepcopy(confirm_history),
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1797999000.0,
        updated_at=1797999607.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [
            _step_7_view(ts=1797999610.0),
            _step_7_view(ts=1797999612.0),
        ],
        args={
            "idol": "",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["ファンシーチャーム+"]


def test_w10_post_midterm_pdrink_reveal_attached_effect_strip_run16_step60(tmp_path):
    """Exact Live Run #16 W10 post-midterm P-drink acquisition reveal (`初星ホエイプロテイン`,
    overlaid on passive P-item toasts + post-midterm dialogue):
    The white effect strip directly below the wide primary drink banner is emitted as a
    secondary `button` with dropped katakana OCR (`スカド使用数追加+1` for `スキルカード使用数追加+1`).
    Must classify as `popup_reward` (`drink_popup`), match `_standalone_drink_reveal`,
    record the drink in `st.drinks`, pass `ProduceGuard.check_tap`, and recover via `resume_campaign`,
    while failing closed on real `event_choice`, overflow/picker prompts, mutated effects, and danger dialogs.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _run16_w10_view(
        ts: float = 1798312622.370603,
        *,
        effect_text: str = "スカド使用数追加+1",
        effect_kind: str = "button",
        effect_state: str = "secondary",
    ) -> p.View:
        return p.View(
            [
                _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "中間試験", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "初星ホエイプロテイン", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el(effect_kind, effect_text, (0.1019, 0.7031, 0.7981, 0.0469), effect_state),
                _el("text", "29/45", (0.4463, 0.051, 0.1519, 0.0281)),
                _el("text", "70", (0.537, 0.0833, 0.0741, 0.0312)),
                _el("text", "メンタルスキルカー", (0.2352, 0.3573, 0.2889, 0.0281)),
                _el("text", "時、", (0.1685, 0.3906, 0.0722, 0.024)),
                _el("text", "ビジュア", (0.2241, 0.3906, 0.137, 0.0219)),
                _el("text", "……はい。これからも、", (0.1148, 0.7635, 0.3815, 0.0271)),
                _el("text", "よろしくお願いします……！", (0.1037, 0.7906, 0.4759, 0.0271)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 1. Positive: exact Run #16 W10 scene classifies as popup_reward (drink_popup) and plans allowed tap.
    v = _run16_w10_view()
    info = p.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "drink_popup" in info.cues

    st = p.ProduceState(
        run_id="run16-w10-whey-reveal",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=10,
        stamina=29,
        max_stamina=45,
        p_points=70,
        drinks=[],
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "初星ホエイプロテイン"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "初星ホエイプロテイン"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "初星ホエイプロテイン"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert st.drinks == ["初星ホエイプロテイン"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Fail-closed negatives:
    # 2a. Missing effect strip below banner must block `_standalone_drink_reveal`.
    v_no_effect = p.View([e for e in v.elements if e.text != "スカド使用数追加+1"], ts=v.ts)
    assert p._standalone_drink_reveal(v_no_effect) is None

    # 2b. Mutated digit (+2 vs +1) or different kanji must block `_standalone_drink_reveal`.
    assert p._standalone_drink_reveal(_run16_w10_view(effect_text="スカド使用数追加+2")) is None
    assert p._standalone_drink_reveal(_run16_w10_view(effect_text="スカド消費数追加+1")) is None

    # 2c. Real event_choice with choice buttons must stay event_choice and never match drink reveal.
    v_event = p.View(
        [
            *_run16_w10_view(effect_text="別の選択肢を選ぶ").elements,
            _el("button", "早送り", (0.82, 0.90, 0.14, 0.05), "secondary"),
        ],
        ts=v.ts,
    )
    assert p.inspect_produce_screen(v_event, guard=guard).kind == "event_choice"
    assert p._standalone_drink_reveal(v_event) is None

    # 2d. Drink overflow / picker prompts must never match `_standalone_drink_reveal`.
    for prompt in ("保持しておくドリンクを選択", "Pドリンク所持上限", "選んでください", "受け取る"):
        v_ov = p.View([*v.elements, _el("text", prompt, (0.15, 0.22, 0.70, 0.04))], ts=v.ts)
        assert p._standalone_drink_reveal(v_ov) is None

    # 2e. Danger dialog must classify as danger and never match `_standalone_drink_reveal`.
    v_danger = p.View([*v.elements, _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50))], ts=v.ts)
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._standalone_drink_reveal(v_danger) is None

    # 3. Self-contained `resume_campaign` replay onto parked Run #16 W10 step 60.
    syn_root = tmp_path / "run16_w10_whey_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261226-190643-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=10,
        stamina=29,
        max_stamina=45,
        p_points=70,
        stats={"vo": 253, "da": 841, "vi": 906},
        deck=["完全無欠", "国民的アイドル+"],
        drinks=[],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1798310000.0,
        updated_at=1798312608.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [_run16_w10_view(ts=1798312622.370603)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["初星ホエイプロテイン"]


def test_w14_post_lesson_text_banner_pdrink_reveal_traditional_kanji_run16_step167(tmp_path):
    """Exact Live Run #16 W14 post-lesson P-drink acquisition reveal (`スタミナ爆発ドリンク`,
    step 167):
    - Stamina fraction (`45/45`) was dropped by OCR, leaving top-left `Vo.レッスン 日 心 SP`
      and top-right `審查基准 950`.
    - Drink banner `スタミナ爆発ドリンク` was emitted as centered `kind="text"` (`w=0.3926`),
      not a wide `primary` button.
    - First effect line used traditional kanji `絕好調1ターン` (`絕` U+7D55 vs `絶` U+7D76).
    Must classify as `popup_reward` (`drink_popup`), match `_standalone_drink_reveal`,
    plan `dismiss_popup` on `スタミナ爆発ドリンク`, record the drink in `st.drinks`, pass
    `ProduceGuard.check_tap == "allow"`, and recover via `resume_campaign`, while failing
    closed on missing/mutated effects, overflow/picker/consult prompts, event choices, and
    danger dialogs.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _run16_w14_view(
        ts: float = 1798318317.8096504,
        *,
        effect1: str = "絕好調1ターン",
        effect2: str = "元気+9",
    ) -> p.View:
        return p.View(
            [
                _el("button", "Vo.レッスン 日 心 SP", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
                _el("button", "審查基准 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("text", effect1, (0.1759, 0.7104, 0.237, 0.0312)),
                _el("text", effect2, (0.1778, 0.7396, 0.1278, 0.0302)),
                _el("text", "スタミナ爆発ドリンク", (0.3093, 0.6635, 0.3926, 0.0344)),
                _el("button", "Q", (0.1241, 0.7771, 0.1519, 0.0187), "secondary"),
                _el("button", "三", (0.8519, 0.9167, 0.1111, 0.0625), "dim"),
                _el("text", "410", (0.5093, 0.0729, 0.1019, 0.0302)),
                _el("text", "80", (0.8074, 0.5833, 0.0741, 0.0281)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 1. Positive: exact Run #16 W14 scene classifies as popup_reward (drink_popup) and plans allowed tap.
    v = _run16_w14_view()
    info = p.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "drink_popup" in info.cues

    st = p.ProduceState(
        run_id="run16-w14-stamina-drink-reveal",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=14,
        stamina=42,
        max_stamina=45,
        p_points=330,
        drinks=["初星ホエイプロテイン"],
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "スタミナ爆発ドリンク"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "スタミナ爆発ドリンク"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "スタミナ爆発ドリンク"
    assert rep["planned_tap"]["point"] == pytest.approx([0.5056, 0.6807], abs=1e-4)
    assert st.drinks == ["初星ホエイプロテイン", "スタミナ爆発ドリンク"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Fail-closed negatives:
    # 2a. Missing or mutated effect lines must block `_standalone_drink_reveal`.
    v_no_effect = p.View([e for e in v.elements if e.text not in ("絕好調1ターン", "元気+9")], ts=v.ts)
    assert p._standalone_drink_reveal(v_no_effect) is None
    assert p._standalone_drink_reveal(_run16_w14_view(effect1="絕好調2ターン")) is None
    assert p._standalone_drink_reveal(_run16_w14_view(effect2="元気+5")) is None

    # 2b. Drink overflow / picker / consult prompts must never match `_standalone_drink_reveal`.
    for prompt in (
        "保持しておくドリンクを選択",
        "Pドリンク所持上限",
        "選んでください",
        "受け取る",
        "交換",
    ):
        v_ov = p.View([*v.elements, _el("text", prompt, (0.15, 0.22, 0.70, 0.04))], ts=v.ts)
        assert p._standalone_drink_reveal(v_ov) is None

    # 2c. Real event_choice with choice buttons must stay event_choice and never match drink reveal.
    v_event = p.View(
        [
            _el("button", "Vo.レッスン 日 心 SP", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
            _el("button", "審查基准 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "スタミナ爆発ドリンクをもらう", (0.10, 0.60, 0.80, 0.06), "secondary"),
            _el("button", "別の選択肢を選ぶ", (0.10, 0.70, 0.80, 0.06), "secondary"),
            _el("button", "早送り", (0.82, 0.90, 0.14, 0.05), "secondary"),
        ],
        ts=v.ts,
    )
    assert p.inspect_produce_screen(v_event, guard=guard).kind == "event_choice"
    assert p._standalone_drink_reveal(v_event) is None

    # 2d. Danger dialog must classify as danger and never match `_standalone_drink_reveal`.
    v_danger = p.View([*v.elements, _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50))], ts=v.ts)
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._standalone_drink_reveal(v_danger) is None

    # 3. Self-contained `resume_campaign` replay onto parked Run #16 W14 step 167.
    syn_root = tmp_path / "run16_w14_stamina_drink_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261226-203711-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=14,
        stamina=42,
        max_stamina=45,
        p_points=330,
        stats={"vo": 846, "da": 1217, "vi": 1521},
        deck=["完全無欠", "国民的アイドル+"],
        drinks=["初星ホエイプロテイン"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1798316000.0,
        updated_at=1798318277.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [_run16_w14_view(ts=1798318317.8096504)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["スタミナ爆発ドリンク"]


def test_w15_card_change_receipt_kanji_katakana_lookalike_run16_step54(tmp_path, monkeypatch):
    """Wave 57I: Run #16 W15 step 54 (`演出計画を願いのカにチェンジしました`, `力` -> katakana `カ`)
    must advance safely and record canonical `願いの力` on both live-in-session (`receipt`) and
    post-restore (`passive_receipt`) paths, while staying strictly fail-closed on mismatches/ambiguity."""
    from gk.agent import card_change
    from gk.agent.produce_guard import ProduceGuard
    from gk.exam import rulelang

    def _run16_w15_change_view(
        *,
        bubble: str = "演出計画を願いのカにチェンジしました",
        card_label: str = "願いの力",
        ts: float = 1798321431.3894563,
        extra: tuple = (),
    ) -> p.View:
        return p.View(
            [
                _el("button", "授業", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 950", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("text", "45/45", (0.4574, 0.0521, 0.1407, 0.026)),
                _el("text", "410", (0.5074, 0.0823, 0.1037, 0.0323)),
                _el("text", card_label, (0.4241, 0.6188, 0.15, 0.0312)),
                _el("text", "あさり先生", (0.0759, 0.7104, 0.1815, 0.0281)),
                _el("text", bubble, (0.163, 0.7604, 0.6741, 0.024)),
                _el("tile", "", (0.3407, 0.4177, 0.3204, 0.2031), tile_class="card"),
                *extra,
            ],
            ts=ts,
        )

    guard = ProduceGuard()
    base_deck = ["始まりの合図", "ステップの基本", "演出計画", "存在感+"]

    # 1. Live-in-session path (`pending_change` set from `confirm_change` of `演出計画`).
    v = _run16_w15_change_view()
    st_live = p.ProduceState(
        run_id="run16-w15-change-live",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=15,
        stamina=45,
        max_stamina=45,
        p_points=410,
        deck=list(base_deck),
    )
    card_change.remember(st_live, p.View([], ts=v.ts - 3.0), {"action": "confirm_change", "change": "演出計画"})
    rep_live = p.scout_scene(v, st_live, guard=guard)
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {
        "action": "dismiss_popup",
        "cues": ["にチェンジ"],
        "outgoing": "演出計画",
        "replacement": "願いの力",
        "deck_count": len(base_deck),
    }
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "演出計画を願いのカにチェンジしました"
    assert rep_live["planned_tap"]["reason"] == "advance verified card replacement"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"
    assert st_live.pending_change is None
    assert "演出計画" not in st_live.deck
    assert "願いの力" in st_live.deck
    assert "願いのカ" not in st_live.deck
    assert len(st_live.deck) == len(base_deck)

    # 2. Post-restore / passive path (`pending_change is None`), plus repeat-frame dedupe guard.
    st_passive = p.ProduceState(
        run_id="run16-w15-change-passive",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=15,
        stamina=45,
        max_stamina=45,
        p_points=410,
        deck=list(base_deck),
    )
    rep_passive = p.scout_scene(v, st_passive, guard=guard)
    assert rep_passive["screen"] == "popup_reward"
    assert rep_passive["recommendation"] == {
        "action": "dismiss_popup",
        "cues": ["にチェンジ"],
        "outgoing": "演出計画",
        "replacement": "願いの力",
        "deck_count": len(base_deck),
    }
    assert rep_passive["planned_tap"] is not None
    assert rep_passive["planned_tap"]["label"] == "演出計画を願いのカにチェンジしました"
    assert rep_passive["planned_tap"]["reason"] == "advance verified card replacement"
    assert guard.check_tap(v, rep_passive["planned_tap"]["label"], rep_passive["planned_tap"]["reason"])["decision"] == "allow"
    assert "演出計画" not in st_passive.deck
    assert "願いの力" in st_passive.deck
    assert "願いのカ" not in st_passive.deck
    rep_repeat = p.scout_scene(_run16_w15_change_view(ts=v.ts + 1.0), st_passive, guard=guard)
    assert rep_repeat["recommendation"] == {"action": "wait_reward_transition", "cues": ["にチェンジ"]}
    assert rep_repeat["planned_tap"] is None
    assert st_passive.deck.count("願いの力") == 1

    # 3. Outgoing OCR lookalike (`願いのカを演出計画にチェンジしました`) & card-label lookalike (`願いのカ`).
    v_out = _run16_w15_change_view(bubble="願いのカを演出計画にチェンジしました", card_label="演出計画")
    st_out_live = p.ProduceState("out-live", plan="センス", week=15, deck=["始まりの合図", "願いの力"])
    card_change.remember(st_out_live, p.View([], ts=v_out.ts - 2.0), {"action": "confirm_change", "change": "願いの力"})
    got_out_live = card_change.receipt(st_out_live, v_out)
    assert got_out_live is not None and got_out_live[1]["outgoing"] == "願いの力" and got_out_live[1]["replacement"] == "演出計画"
    assert st_out_live.deck == ["始まりの合図", "演出計画"]

    st_out_passive = p.ProduceState("out-passive", plan="センス", week=15, deck=["始まりの合図", "願いの力"])
    got_out_passive = card_change.passive_receipt(st_out_passive, v_out)
    assert got_out_passive is not None and got_out_passive[1]["outgoing"] == "願いの力" and got_out_passive[1]["replacement"] == "演出計画"
    assert st_out_passive.deck == ["始まりの合図", "演出計画"]

    v_lbl = _run16_w15_change_view(bubble="演出計画を願いの力にチェンジしました", card_label="願いのカ")
    st_lbl = p.ProduceState("lbl-passive", plan="センス", week=15, deck=list(base_deck))
    got_lbl = card_change.passive_receipt(st_lbl, v_lbl)
    assert got_lbl is not None and got_lbl[1]["replacement"] == "願いの力"
    assert "願いの力" in st_lbl.deck and "願いのカ" not in st_lbl.deck

    # 4. Fail-closed negatives:
    # 4a. Unrecognized incoming card name must block `receipt` (-> `wait_change`) and `passive_receipt`.
    v_unknown = _run16_w15_change_view(bubble="演出計画を謎のカードにチェンジしました", card_label="願いの力")
    st_unk_live = p.ProduceState("unk-live", plan="センス", week=15, deck=list(base_deck))
    card_change.remember(st_unk_live, p.View([], ts=v.ts - 2.0), {"action": "confirm_change", "change": "演出計画"})
    rep_unk_live = p.scout_scene(v_unknown, st_unk_live, guard=guard)
    assert rep_unk_live["recommendation"] == {"action": "wait_change", "reason": "change receipt incomplete"}
    assert rep_unk_live["planned_tap"] is None
    assert st_unk_live.deck == base_deck
    st_unk_passive = p.ProduceState("unk-passive", plan="センス", week=15, deck=list(base_deck))
    assert card_change.passive_receipt(st_unk_passive, v_unknown) is None
    assert st_unk_passive.deck == base_deck

    # 4b. Mismatched card tile label vs announcement must fail closed on both paths.
    v_mismatch = _run16_w15_change_view(bubble="演出計画を願いのカにチェンジしました", card_label="スポットライト")
    st_mis_live = p.ProduceState("mis-live", plan="センス", week=15, deck=list(base_deck))
    card_change.remember(st_mis_live, p.View([], ts=v.ts - 2.0), {"action": "confirm_change", "change": "演出計画"})
    assert card_change.receipt(st_mis_live, v_mismatch) is None
    assert st_mis_live.deck == base_deck
    st_mis_passive = p.ProduceState("mis-passive", plan="センス", week=15, deck=list(base_deck))
    assert card_change.passive_receipt(st_mis_passive, v_mismatch) is None
    assert st_mis_passive.deck == base_deck

    # 4c. Garbled double-plus (`願いのカ++`) must NOT silently collapse to `願いの力+`.
    assert card_change._canonical_card("願いのカ++") is None
    v_dbl = _run16_w15_change_view(bubble="演出計画を願いのカ++にチェンジしました", card_label="願いの力+")
    st_dbl = p.ProduceState("dbl-live", plan="センス", week=15, deck=list(base_deck))
    card_change.remember(st_dbl, p.View([], ts=v.ts - 2.0), {"action": "confirm_change", "change": "演出計画"})
    assert card_change.receipt(st_dbl, v_dbl) is None
    assert card_change.passive_receipt(p.ProduceState("dbl-p", plan="センス", week=15, deck=list(base_deck)), v_dbl) is None

    # 4d. Wrong outgoing card in live receipt must fail closed.
    v_wrong_out = _run16_w15_change_view(bubble="存在感+を願いのカにチェンジしました", card_label="願いの力")
    st_wout = p.ProduceState("wout", plan="センス", week=15, deck=list(base_deck))
    card_change.remember(st_wout, p.View([], ts=v.ts - 2.0), {"action": "confirm_change", "change": "演出計画"})
    assert card_change.receipt(st_wout, v_wrong_out) is None
    assert st_wout.deck == base_deck

    # 4e. Danger dialog and blocked control text must fail closed.
    v_danger = _run16_w15_change_view(extra=(_el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),))
    assert card_change.passive_receipt(p.ProduceState("dng", plan="センス", week=15, deck=list(base_deck)), v_danger) is None
    v_blocked = _run16_w15_change_view(extra=(_el("button", "選択", (0.35, 0.88, 0.30, 0.06), "secondary"),))
    assert card_change.passive_receipt(p.ProduceState("blk", plan="センス", week=15, deck=list(base_deck)), v_blocked) is None

    # 4f. Ambiguous `fold_jp_ocr` collision in card_db must fail closed (`_canonical_card` returns None).
    fake_db_ambig = {"仮名力": {"plan": "センス"}, "仮名カ": {"plan": "センス"}}
    with monkeypatch.context() as mp:
        mp.setattr(rulelang, "card_db", lambda: fake_db_ambig)
        # Neither exact key matches `仮名力` vs `仮名カ` when queried via a folded variant `仮名ガ`.
        assert card_change._canonical_card("仮名ガ") is None

    # 5. Self-contained `resume_campaign` replay onto parked Run #16 W15 step 54.
    syn_root = tmp_path / "run16_w15_change_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261226-214031-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=15,
        stamina=45,
        max_stamina=45,
        p_points=410,
        stats={"vo": 846, "da": 1223, "vi": 1525},
        deck=list(base_deck),
        drinks=["初星ホエイプロテイン", "スタミナ爆発ドリンク"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1798318831.0,
        updated_at=1798321432.0,
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict()), encoding="utf-8")

    r = FakeProduceRun(
        [_run16_w15_change_view(ts=1798321435.0)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["演出計画を願いのカにチェンジしました"]
    resumed_files = sorted(p for p in syn_runs.glob("*.json") if p.stem != syn_id)
    assert resumed_files
    resumed_state = json.loads(resumed_files[-1].read_text(encoding="utf-8"))
    assert "演出計画" not in resumed_state["deck"]
    assert "願いの力" in resumed_state["deck"]
    assert "願いのカ" not in resumed_state["deck"]


def test_w8_consult_drink_reveal_inline_stat_icon_and_shelf_collision_run17_step147(tmp_path):
    """Live regression (Run #17 W8 `相談` step 147 `20261227-020402-初-legend-葛城リーリヤ_Agitato_`):
    After confirming `交換` on `烏龍茶`, the centered P-drink reveal overlay shows
    `button(secondary, '烏龍茶')` + `button(secondary, 'C 元気+7')` (merged leading inline stat-icon
    OCR glyph `C`) while the dimmed background shop shelf exposes bottle label
    `button(secondary, '星水')` at `(0.7833, 0.5344)`.
    Must dismiss via `dismiss_popup` on `烏龍茶`, pass `ProduceGuard`, never double-add `烏龍茶`,
    and fail closed on active shop controls, overflow/picker prompts, mutated effects, and dialogs.
    """
    guard = p.ProduceGuard()

    def _run17_w8_consult_oolong_view(
        *,
        ts: float = 1798337867.4666831,
        effect_text: str | None = "C 元気+7",
        exchange_state: str = "dim",
        exit_state: str = "dim",
        extra: tuple = (),
    ) -> p.View:
        els = [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基準 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "星水", (0.7833, 0.5344, 0.0778, 0.075), "secondary"),
            _el("button", "75 52", (0.0833, 0.6271, 0.1907, 0.026), "dim"),
            _el("button", "烏龍茶", (0.1056, 0.6594, 0.7889, 0.0448), "secondary"),
            _el("button", "あと1回", (0.0815, 0.8063, 0.1407, 0.025), "dim"),
            _el("button", "リフレッシュ", (0.0259, 0.8313, 0.2537, 0.0312), "secondary"),
            _el("button", "交換する", (0.3333, 0.8167, 0.3333, 0.0625), exchange_state),
            _el("button", "終了", (0.7852, 0.8167, 0.2148, 0.0625), exit_state),
            _el("text", "37/45", (0.4481, 0.0385, 0.15, 0.0323)),
            _el("text", "35", (0.5389, 0.0729, 0.0685, 0.0292)),
            _el("text", "烏龍茶", (0.2852, 0.1365, 0.1259, 0.0292)),
            _el("text", "元気+7", (0.3463, 0.1729, 0.1259, 0.0292)),
            _el("text", "SALE", (0.1389, 0.4688, 0.0722, 0.0177)),
            _el("text", "100", (0.8019, 0.4844, 0.0685, 0.0198)),
            _el("text", "50", (0.8093, 0.6292, 0.0519, 0.0208)),
            _el("text", "强化次125", (0.1704, 0.7458, 0.2685, 0.025)),
            _el("text", "削除次150", (0.6093, 0.7458, 0.2685, 0.025)),
            _el("text", "交换済", (0.2296, 0.7635, 0.0981, 0.024)),
            _el("text", "交换済", (0.6704, 0.7667, 0.0963, 0.0187)),
            _el("tile", "烏龍茶", (0.0667, 0.1385, 0.2037, 0.1146), tile_class="drink"),
            _el("tile", "静かな意志", (0.0907, 0.376, 0.1778, 0.099), tile_class="card"),
            _el("tile", "軽い足取り", (0.7333, 0.376, 0.1778, 0.1), tile_class="card"),
            _el("tile", "", (0.7333, 0.5219, 0.1778, 0.1), tile_class="drink"),
            _el("tile", "フレッシュビネガー", (0.0907, 0.5219, 0.1741, 0.099), tile_class="drink"),
        ]
        if effect_text is not None:
            els.append(_el("button", effect_text, (0.1019, 0.7031, 0.7981, 0.0469), "secondary"))
        els.extend(extra)
        return p.View(els, ts=ts)

    v = _run17_w8_consult_oolong_view()
    assert p.inspect_produce_screen(v, guard=guard).kind == "consult"
    assert p._standalone_drink_reveal(v) is None
    reveal = p._standalone_drink_reveal(v, allow_dim_consult=True)
    assert reveal is not None and reveal[0].text == "烏龍茶" and reveal[1] == "烏龍茶"

    confirm_ev = {
        "ts": 1798337846.850491,
        "step": 142,
        "screen": "consult",
        "week": 8,
        "stamina": 37,
        "max_stamina": 45,
        "p_points": 85,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_drink",
                "target": "烏龍茶",
                "slot": [6, 6],
                "price": 50,
            }
        },
        "planned_tap": {"label": "交換", "point": [0.69815, 0.90625]},
    }

    # 1. Live-in-session post-`confirm_exchange` replay: matches receipt, allows tap, no duplicate drink.
    st_live = p.ProduceState(
        run_id="run17-w8-oolong-live",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=8,
        stamina=37,
        max_stamina=45,
        p_points=35,
        drinks=["アイスコーヒー", "烏龍茶"],
        history=[deepcopy(confirm_ev)],
    )
    got_receipt = p._consult_purchase_receipt(v, st_live)
    assert got_receipt is not None and got_receipt[0].text == "烏龍茶" and got_receipt[1] == "烏龍茶" and got_receipt[2] == "buy_drink"
    rep_live = p.scout_scene(v, st_live, guard=guard)
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {"action": "dismiss_popup", "receipt_only": True, "drink": "烏龍茶"}
    assert rep_live["planned_tap"] is not None and rep_live["planned_tap"]["label"] == "烏龍茶"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"
    assert st_live.drinks == ["アイスコーヒー", "烏龍茶"]

    # 2. Standalone bonus-drink consult path (no prior `confirm_exchange`): adds once when absent, never duplicates.
    st_bonus_new = p.ProduceState(
        run_id="run17-w8-oolong-bonus-new",
        week=8,
        stamina=37,
        max_stamina=45,
        p_points=35,
        drinks=["アイスコーヒー"],
    )
    rep_bonus_new = p.scout_scene(v, st_bonus_new, guard=guard)
    assert rep_bonus_new["screen"] == "popup_reward"
    assert rep_bonus_new["recommendation"] == {"action": "dismiss_popup", "drink": "烏龍茶"}
    assert rep_bonus_new["planned_tap"] is not None and rep_bonus_new["planned_tap"]["label"] == "烏龍茶"
    assert guard.check_tap(v, rep_bonus_new["planned_tap"]["label"], rep_bonus_new["planned_tap"]["reason"])["decision"] == "allow"
    assert st_bonus_new.drinks == ["アイスコーヒー", "烏龍茶"]
    # Second evaluation on same state must not double-add `烏龍茶`.
    rep_bonus_repeat = p.scout_scene(v, st_bonus_new, guard=guard)
    assert rep_bonus_repeat["recommendation"] == {"action": "dismiss_popup", "drink": "烏龍茶"}
    assert st_bonus_new.drinks == ["アイスコーヒー", "烏龍茶"]

    # 3a. Negative safety: active `相談` controls (`交換する`, `終了`, `削除` button) must block reveal.
    assert p._standalone_drink_reveal(_run17_w8_consult_oolong_view(exchange_state="primary"), allow_dim_consult=True) is None
    assert p._standalone_drink_reveal(_run17_w8_consult_oolong_view(exchange_state="secondary"), allow_dim_consult=True) is None
    assert p._standalone_drink_reveal(_run17_w8_consult_oolong_view(exit_state="secondary"), allow_dim_consult=True) is None
    v_active_del = _run17_w8_consult_oolong_view(
        extra=(_el("button", "削除 次 150", (0.55, 0.73, 0.35, 0.05), "secondary"),)
    )
    assert p._standalone_drink_reveal(v_active_del, allow_dim_consult=True) is None

    # 3b. Negative safety: missing or mutated effect lines must block both receipt and standalone reveal.
    for bad_eff in (None, "元気+5", "CC 元気+7", "1元気+7", "-元気+7", "C 好調+7"):
        v_bad = _run17_w8_consult_oolong_view(effect_text=bad_eff)
        assert p._consult_purchase_receipt(v_bad, st_live) is None
        assert p._standalone_drink_reveal(v_bad, allow_dim_consult=True) is None

    # 3c. Negative safety: drink picker / overflow prompts must never match `_standalone_drink_reveal`.
    for cue in ("選んでください", "Pドリンク所持上限", "保持しておく", "残す"):
        v_ov = _run17_w8_consult_oolong_view(extra=(_el("text", cue, (0.20, 0.25, 0.60, 0.04)),))
        assert p._standalone_drink_reveal(v_ov, allow_dim_consult=True) is None

    # 3d. Negative safety: dialog / danger modal must block both helpers and flag danger.
    v_danger = _run17_w8_consult_oolong_view(extra=(_el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),))
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._consult_purchase_receipt(v_danger, st_live) is None
    assert p._standalone_drink_reveal(v_danger, allow_dim_consult=True) is None

    # 4. Self-contained `resume_campaign` replay parked on Run #17 W8 step 147.
    syn_root = tmp_path / "run17_w8_consult_oolong_resume"
    syn_runs = p.runs_dir(syn_root)
    syn_id = "20261227-020402-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=8,
        stamina=37,
        max_stamina=45,
        p_points=35,
        stats={"vo": 453, "da": 521, "vi": 934},
        deck=["ステップの基本", "無自覚チャーム+"],
        drinks=["アイスコーヒー", "烏龍茶"],
        consult_upgrade_count=1,
        consult_delete_count=2,
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1798337042.9,
        updated_at=1798337852.8,
        history=[
            deepcopy(confirm_ev),
            {
                "ts": 1798337852.8471742,
                "step": 147,
                "screen": "consult",
                "week": 8,
                "stamina": 37,
                "max_stamina": 45,
                "p_points": 35,
                "recommendation": {"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"},
                "planned_tap": None,
            },
        ],
    )
    (syn_runs / f"{syn_id}.json").write_text(json.dumps(saved.to_dict(), ensure_ascii=False), encoding="utf-8")

    r = FakeProduceRun(
        [
            _run17_w8_consult_oolong_view(ts=1798337867.4666831),
            _run17_w8_consult_oolong_view(ts=1798337868.5),
        ],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": syn_id,
            "dry_run": "0",
            "deals": "4",
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r))
    assert "reached max_steps=1" in out
    assert [t[0] for t in r.taps] == ["烏龍茶"]
    resumed_files = sorted(f for f in syn_runs.glob("*.json") if f.stem != syn_id)
    assert len(resumed_files) == 1
    resumed_state = json.loads(resumed_files[0].read_text(encoding="utf-8"))
    assert resumed_state["drinks"] == ["アイスコーヒー", "烏龍茶"]
    assert resumed_state["p_points"] == 35


def _run17_w10_pitem_picker_view(ts: float = 1798340740.08) -> p.View:
    """Saved Run #17 W10 post-Midterm 3-choice P-item picker."""
    return p.View(
        [
            _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "中間試験", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "0", (0.3852, 0.0813, 0.2315, 0.0385), "secondary"),
            _el("button", "受け取る", (0.3222, 0.825, 0.3556, 0.0615), "dim"),
            _el("text", "36/45", (0.4444, 0.05, 0.1537, 0.0292)),
            _el("text", "受け取るPアイテムを選んでください。", (0.2037, 0.4781, 0.5741, 0.025)),
            _el("tile", "はつぼしメダル(橙)", (0.4111, 0.6406, 0.1778, 0.1), tile_class="item"),
            _el("tile", "ガラスはつみ（橙)", (0.2185, 0.6406, 0.1778, 0.1), tile_class="item"),
            _el("tile", "はつぼし記章", (0.6037, 0.6406, 0.1778, 0.1), tile_class="item"),
        ],
        ts=ts,
    )


def _run17_w10_passive_toast_view(ts: float) -> p.View:
    """Post-Midterm passive P-item trigger toast matching both trigger tables (`試験終了時` + `終了時、`)."""
    return p.View(
        [
            _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "中間試験", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("text", "36/45", (0.4444, 0.05, 0.1537, 0.0292)),
            _el("button", "試験終了時、ビジュアル上昇+11", (0.037, 0.5458, 0.6296, 0.0938), "secondary"),
        ],
        ts=ts,
    )


def test_post_midterm_passive_toast_chain_exceeding_10_polls_advances_to_pitem_picker(
    tmp_path: Path, monkeypatch
):
    """Wave 58L: post-Midterm passive P-item trigger toast chains > 10 polls must wait up to
    `IN_PRODUCE_TRANSITION_MAX_RETRIES` (24) and then pick cleanly on the 3-choice P-item picker,
    while exceeding 24 consecutive passive toast polls still stops safely (fail-closed)."""
    async def _noop_sleep(_s: float) -> None:
        return None

    monkeypatch.setattr(p.asyncio, "sleep", _noop_sleep)

    # 1. Direct classification check: passive toast has single deduplicated `pitem_popup` cue,
    #    while 3-choice P-item picker classifies as `drink_pick` (`受け取るPアイテム`).
    toast_info = p.inspect_produce_screen(_run17_w10_passive_toast_view(ts=100.0))
    assert toast_info.kind == "popup_reward"
    assert toast_info.cues == ("pitem_popup",)

    picker_view = _run17_w10_pitem_picker_view(ts=1798340740.08)
    picker_info = p.inspect_produce_screen(picker_view)
    assert picker_info.kind == "drink_pick"
    assert picker_info.cues == ("受け取るPアイテム",)

    # 2. Positive: 12 consecutive passive toast polls (> UNKNOWN_HUD_MAX_RETRIES=10) followed by
    #    the 3-choice P-item picker must NOT stop at step 10 and must select a P-item cleanly.
    def _seed_w10_campaign(root: Path, run_id: str) -> None:
        runs_dir = root / "produce" / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        saved = p.ProduceState(
            run_id=run_id,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            known_plan="センス",
            specialty="好調",
            family="parameter_buff",
            dry_run=False,
            status="stopped",
            week=10,
            stamina=36,
            max_stamina=45,
            p_points=0,
            stats={"vo": 453, "da": 555, "vi": 963},
            deck=["ステップの基本+", "無自覚チャーム+", "国民的アイドル+"],
            items=["天性の才能", "素敵なお仕事"],
            drinks=[],
            campaign_origin=run_id,
            terminal_version=0,
            started_at=1798340290.8,
            updated_at=1798340715.0,
        )
        (runs_dir / f"{run_id}.json").write_text(
            json.dumps(saved.to_dict(), ensure_ascii=False), encoding="utf-8"
        )

    toast_count = p.UNKNOWN_HUD_MAX_RETRIES + 2
    assert toast_count < p.IN_PRODUCE_TRANSITION_MAX_RETRIES
    ok_root = tmp_path / "toast_then_picker"
    ok_id = "20261227-025810-syn-w10-ok"
    _seed_w10_campaign(ok_root, ok_id)
    frames = [
        *(_run17_w10_passive_toast_view(ts=1798340716.0 + i) for i in range(toast_count)),
        picker_view,
    ]
    r_ok = FakeProduceRun(
        frames,
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": ok_id,
            "dry_run": "0",
            "deals": "1",
            "max_steps": str(toast_count + 1),
        },
        data_dir=ok_root,
    )
    out_ok = asyncio.run(p.produce_play(r_ok))
    assert f"reached max_steps={toast_count + 1}" in out_ok
    assert len(r_ok.taps) == 1
    assert r_ok.taps[0][0] in ("はつぼしメダル(橙)", "ガラスはつみ（橙)", "はつぼし記章")
    guard_chk = p.ProduceGuard().check_tap(picker_view, r_ok.taps[0][0], "select detected P-item")
    assert guard_chk["decision"] == "allow"

    # 3. Fail-closed negative: exceeding IN_PRODUCE_TRANSITION_MAX_RETRIES (24) consecutive passive
    #    toast polls must still stop safely with zero taps.
    cap = p.IN_PRODUCE_TRANSITION_MAX_RETRIES
    stop_root = tmp_path / "toast_stuck_cap"
    stop_id = "20261227-025810-syn-w10-stop"
    _seed_w10_campaign(stop_root, stop_id)
    r_stop = FakeProduceRun(
        [_run17_w10_passive_toast_view(ts=1798340716.0 + i) for i in range(cap + 2)],
        args={
            "idol": "葛城リーリヤ【Agitato】",
            "scenario": "初",
            "difficulty": "legend",
            "resume_campaign": stop_id,
            "dry_run": "0",
            "deals": "1",
            "max_steps": str(cap + 2),
        },
        data_dir=stop_root,
    )
    out_stop = asyncio.run(p.produce_play(r_stop))
    assert out_stop == f"stopped safely: screen=popup_reward had no planned tap {cap} times"
    assert r_stop.taps == []


def test_w12_kurozu_pdrink_reveal_run19_step386():
    """Exact Live Run #19 W12 `初星黒酢` P-drink acquisition reveal (step 386):
    - Banner OCR'd as `初星黑酢` (`黑` U+9ED1 vs `黒` U+9ED2).
    - Multi-line tutor effect text below banner contains `山札か捨札にあるスキルカードを選択し、手札に`
      (`選択し、`), plus two fading passive P-item banners above (`集中効果のスキルカード獲得時...`).
    Must classify as `popup_reward` (`drink_popup`), match `_standalone_drink_reveal`,
    plan `dismiss_popup` on `初星黑酢` with `ProduceGuard.check_tap == "allow"`, and fail
    closed on real `event_choice`, UI selection prompts, above-banner/button `選択し、`,
    missing/mutated effects, overflow/picker prompts, and danger dialogs.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _run19_w12_view(
        ts: float = 1798399836.6693268,
        *,
        effect_cost_line: str = "固定体力消費2",
    ) -> p.View:
        return p.View(
            [
                _el("button", "Vo.レッスン 日 SP 心", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
                _el("button", "審查基准 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "初星黑酢", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("button", "国", (0.5852, 0.9167, 0.1111, 0.0625), "dim"),
                _el("button", "三", (0.8519, 0.9167, 0.1111, 0.0625), "dim"),
                _el("text", "36/45", (0.4444, 0.0385, 0.1593, 0.0312)),
                _el("text", "450", (0.5093, 0.0729, 0.1019, 0.0302)),
                _el("text", "集中効果のスキルカード獲得時、ダンスが700以上の場合、", (0.2741, 0.35, 0.6111, 0.0177)),
                _el("text", "以上の場", (0.7852, 0.45, 0.1019, 0.0177)),
                _el("text", "山札か捨札にあるスキルカードを選択し、手札に", (0.1167, 0.7135, 0.7426, 0.024)),
                _el("text", "移動", (0.113, 0.7406, 0.0833, 0.0271)),
                _el("text", "次に使用したスキルカードの消費体カを0にする", (0.1185, 0.7719, 0.7241, 0.0208)),
                _el("text", "(2回)", (0.1315, 0.7969, 0.0981, 0.0271)),
                _el("text", effect_cost_line, (0.1852, 0.826, 0.2259, 0.025)),
                _el("text", "消費体力增加1ターン", (0.1815, 0.8531, 0.3278, 0.0271)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 1. Positive: exact Run #19 W12 scene classifies as popup_reward (drink_popup) and plans allowed tap.
    v = _run19_w12_view()
    info = p.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "drink_popup" in info.cues

    st = p.ProduceState(
        run_id="run19-w12-kurozu-reveal",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=12,
        stamina=36,
        max_stamina=45,
        p_points=450,
        drinks=["センブリソーダ"],
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "初星黒酢"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "初星黒酢"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "初星黑酢"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert st.drinks == ["センブリソーダ", "初星黒酢"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Fail-closed negatives:
    # 2a. Missing or mutated effect lines must block `_standalone_drink_reveal`.
    v_no_effect = p.View([e for e in v.elements if e.box[1] < 0.71 or e.kind == "button"], ts=v.ts)
    assert p._standalone_drink_reveal(v_no_effect) is None
    assert p._standalone_drink_reveal(_run19_w12_view(effect_cost_line="固定体力消費5")) is None

    # 2b. UI selection / picker / overflow prompts and above-banner or button `選択し、` must block.
    for kind, prompt, y in (
        ("text", "スキルカードを選択してください", 0.76),
        ("text", "選択したスキルカードを削除", 0.76),
        ("text", "保持しておくドリンクを選択", 0.22),
        ("text", "Pドリンク所持上限", 0.22),
        ("text", "選んでください", 0.22),
        ("text", "受け取る", 0.88),
        ("text", "交換", 0.22),
        ("text", "山札か捨札にあるスキルカードを選択し、手札に", 0.22),
        ("button", "山札か捨札にあるスキルカードを選択し、手札に", 0.72),
    ):
        v_ov = p.View([*v.elements, _el(kind, prompt, (0.12, y, 0.74, 0.03))], ts=v.ts)
        assert p._standalone_drink_reveal(v_ov) is None

    # 2c. Real event_choice with choice buttons must stay event_choice and never match drink reveal.
    v_event = p.View(
        [
            _el("button", "Vo.レッスン 日 SP 心", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
            _el("button", "審查基准 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "36/45", (0.4444, 0.0385, 0.1593, 0.0312)),
            _el("text", "450", (0.5093, 0.0729, 0.1019, 0.0302)),
            _el("button", "初星黒酢をもらう", (0.10, 0.60, 0.80, 0.06), "secondary"),
            _el("button", "別の選択肢を選ぶ", (0.10, 0.70, 0.80, 0.06), "secondary"),
            _el("button", "早送り", (0.82, 0.90, 0.14, 0.05), "secondary"),
        ],
        ts=v.ts,
    )
    assert p.inspect_produce_screen(v_event, guard=guard).kind == "event_choice"
    assert p._standalone_drink_reveal(v_event) is None

    # 2d. Danger dialog must classify as danger and never match `_standalone_drink_reveal`.
    v_danger = p.View([*v.elements, _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50))], ts=v.ts)
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._standalone_drink_reveal(v_danger) is None


def test_w1_senburi_soda_pdrink_reveal_run20_step44():
    """Exact Live Run #20 W1 `センブリソーダ` P-drink acquisition reveal (step 44):
    - Long 4th effect line (`以降の5ターンの間、ターン開始後、スキルカードを引く`, 26 folded chars)
      wrapped across two OCR lines with 4 katakana-only drops (`ー`, `ー`, `キ`, `ー`):
      `以降の5タンの間、タン開始後、スルカド` + `を引く`.
    Must match `supply.effect_matches_katakana_drops`, `supply.drink_effects`,
    `_standalone_drink_reveal`, classify as `popup_reward` (`drink_popup`), plan an allowed
    `dismiss_popup` tap on `センブリソーダ`, and fail closed on 5+ drops, non-katakana
    drops/substitutions, digit/kanji mutations, short lines, picker/overflow prompts,
    non-popup screens, and danger dialogs.
    """
    from gk.agent import supply
    from gk.agent.produce_guard import ProduceGuard

    expected_line4 = "以降の5ターンの間、ターン開始後、スキルカードを引く"
    observed_line4 = "以降の5タンの間、タン開始後、スルカドを引く"

    # 1. Unit-level checks on `supply.effect_matches_katakana_drops` vs `supply.effect_matches`.
    assert supply.effect_matches_katakana_drops(
        observed_line4, expected_line4, min_expected_len=20, max_drops=4, min_similarity=0.85
    )
    assert not supply.effect_matches(observed_line4, expected_line4)
    for bad in (
        "以降の5タンの間、タン開始後、スルを引く",           # 5 katakana drops (> max_drops=4)
        "以降の5タンの間、タン開始後、スアルカドを引く",     # substitution, not pure drop
        "以降の3タンの間、タン開始後、スルカドを引く",       # wrong digit
        "以降の5タンの間、タン開始後、スルカドを生成",       # wrong kanji
        "以降の5タンの間、タン開始後、スルカドに引く",       # wrong hiragana
        "以降の5タンの間タン開始後、スルカドを引く",         # dropped punctuation
        "以降の5タンの間、タン開始後、Aスルカドを引く",      # extra uppercase ASCII
    ):
        assert not supply.effect_matches_katakana_drops(
            bad, expected_line4, min_expected_len=20, max_drops=4, min_similarity=0.85
        )
    # Short (< 20 folded chars) lines must NOT use the katakana-drop allowance (3 drops > edit distance 2).
    assert not supply.effect_matches_katakana_drops(
        "パメータ上昇量増加10%(5タ)", "パラメータ上昇量増加10%（5ターン）",
        min_expected_len=20, max_drops=4, min_similarity=0.85,
    )

    def _run20_w1_view(
        ts: float = 1798410055.7284606,
        *,
        line4_a: str = "以降の5タンの間、タン開始後、スルカド",
        line4_b: str = "を引く",
    ) -> p.View:
        return p.View(
            [
                _el("button", "中間まで 9 週", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "センブリソーダ", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("text", "45/45", (0.45, 0.0479, 0.15, 0.0323)),
                _el("text", "110", (0.5111, 0.0823, 0.1, 0.0302)),
                _el("text", "パラメータ上昇量増加10％(5ターン)", (0.1852, 0.7135, 0.5815, 0.024)),
                _el("text", "スキルカードを2枚引く", (0.1148, 0.7385, 0.3648, 0.0292)),
                _el("text", "固定体力消費2", (0.1852, 0.7698, 0.2278, 0.025)),
                _el("text", line4_a, (0.1185, 0.7979, 0.7556, 0.024)),
                _el("text", line4_b, (0.1148, 0.824, 0.113, 0.0302)),
                _el("badge", "", (0.4852, 0.5448, 0.0185, 0.0083)),
                _el("badge", "", (0.5074, 0.5667, 0.0519, 0.025)),
            ],
            ts=ts,
        )

    guard = ProduceGuard()

    # 2. Positive: exact Run #20 W1 scene classifies as popup_reward (drink_popup) and plans allowed tap.
    v = _run20_w1_view()
    info = p.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "drink_popup" in info.cues

    st = p.ProduceState(
        run_id="20261227-221550-初-legend-葛城リーリヤ_Agitato_",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=110,
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "センブリソーダ"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "センブリソーダ"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "センブリソーダ"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert st.drinks == ["センブリソーダ"]
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Fail-closed negatives:
    # 3a. Mutated digit or 5+ katakana drops on line 4 must block `_standalone_drink_reveal`.
    assert p._standalone_drink_reveal(_run20_w1_view(line4_a="以降の3タンの間、タン開始後、スルカド")) is None
    assert p._standalone_drink_reveal(_run20_w1_view(line4_a="以降の5タンの間、タン開始後、スル")) is None

    # 3b. Picker/overflow prompts must block `_standalone_drink_reveal`.
    for prompt in ("受け取る", "選んでください", "Pドリンク所持上限", "交換"):
        v_ov = p.View([*v.elements, _el("button", prompt, (0.30, 0.85, 0.40, 0.05), "secondary")], ts=v.ts)
        assert p._standalone_drink_reveal(v_ov) is None

    # 3c. Danger dialog must classify as danger and never match `_standalone_drink_reveal`.
    v_danger = p.View([*v.elements, _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50))], ts=v.ts)
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._standalone_drink_reveal(v_danger) is None


def test_run21_w6_class_card_receipt_with_icon_prefix_and_pitem_banner():
    """Run #21 W6 step 340: confirmed `エキサイト+` card reveal under a fading `【高難易度】` / `授業終了時、` P-item banner."""
    from gk.agent.produce_guard import ProduceGuard

    def _run21_w6_view(
        *,
        tile_text: str = "エキサイト",
        upper_text: str = "エキサイト+",
        lower_text: str = "田エキサイト+",
        extra: tuple = (),
        ts: float = 1798457405.8387744,
    ):
        return p.View(
            [
                _el("button", "授業", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基準 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", upper_text, (0.363, 0.6073, 0.2759, 0.0312), "secondary"),
                _el("text", "レッスン中1回", (0.1148, 0.7667, 0.237, 0.0302)),
                _el("text", "絶好調4ターン", (0.187, 0.7385, 0.2926, 0.0312)),
                _el("text", lower_text, (0.3778, 0.6635, 0.2537, 0.0333)),
                _el("text", "32/45", (0.4463, 0.05, 0.1537, 0.0292)),
                _el("text", "290", (0.5093, 0.0823, 0.1056, 0.0312)),
                _el("text", "【高難易度】", (0.237, 0.3396, 0.1241, 0.0208)),
                _el("text", "授業終了時、", (0.2241, 0.3573, 0.1296, 0.0208)),
                _el("text", "パラメータ+10", (0.1407, 0.7115, 0.2852, 0.0281)),
                _el("text", "↓", (0.1463, 0.7448, 0.0333, 0.0177)),
                _el("tile", tile_text, (0.3593, 0.4313, 0.2833, 0.1792), tile_class="card"),
                _el("tile", "ミックススムージー", (0.1759, 0.9156, 0.0722, 0.0448), tile_class="drink"),
                *extra,
            ],
            ts=ts,
        )

    prior_history = [
        {
            "week": 6,
            "ts": 1798457159.445298,
            "screen": "card_pick",
            "offer_deck": ["ステップの基本+", "鳴り止まない拍手"],
            "recommendation": {"action": "confirm_card", "pick": "エキサイト+"},
            "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
        },
        {
            "week": 6,
            "ts": 1798457161.2657652,
            "screen": "popup_reward",
            "recommendation": {
                "action": "wait_reward_transition",
                "cues": ["pitem_popup"],
                "reason": "passive P-item trigger toast",
            },
            "planned_tap": None,
        },
    ]

    guard = ProduceGuard()
    v = _run21_w6_view()
    info = p.inspect_produce_screen(v, guard=guard)
    assert info.kind == "popup_reward"
    assert "class_card_receipt" in info.cues

    st = p.ProduceState(
        "run21-w6-class-card-receipt",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["ステップの基本+", "鳴り止まない拍手", "エキサイト+"],
        prior_history=list(prior_history),
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "エキサイト+",
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "田エキサイト+"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50465, 0.68015], abs=1e-4)
    assert st.deck.count("エキサイト+") == 1
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # Fail-closed negatives:
    # 1. No prior confirm_card history must never tap.
    no_hist = p.ProduceState(
        "run21-w6-no-hist",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["ステップの基本+", "鳴り止まない拍手", "エキサイト+"],
    )
    assert p.scout_scene(v, no_hist, guard=guard)["planned_tap"] is None

    # 2. Wrong deck count (card not yet added to deck) must never tap.
    wrong_cnt = p.ProduceState(
        "run21-w6-wrong-cnt",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["ステップの基本+", "鳴り止まない拍手"],
        prior_history=list(prior_history),
    )
    assert p.scout_scene(v, wrong_cnt, guard=guard)["planned_tap"] is None

    # 3. Mismatched prior pick must never tap.
    wrong_pick_hist = [
        {**prior_history[0], "recommendation": {"action": "confirm_card", "pick": "深呼吸"}},
    ]
    wrong_pick = p.ProduceState(
        "run21-w6-wrong-pick",
        week=6,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        deck=["ステップの基本+", "鳴り止まない拍手", "エキサイト+"],
        prior_history=wrong_pick_hist,
    )
    assert p.scout_scene(v, wrong_pick, guard=guard)["planned_tap"] is None

    # 4. Upgrade `+` mismatch on lower banner (`田エキサイト` vs `エキサイト+`) must never tap.
    v_plus_mismatch = _run21_w6_view(lower_text="田エキサイト")
    assert p.scout_scene(v_plus_mismatch, st, guard=guard)["planned_tap"] is None

    # 5. Tile/title mismatch must never tap.
    v_tile_mismatch = _run21_w6_view(tile_text="深呼吸")
    assert p.scout_scene(v_tile_mismatch, st, guard=guard)["planned_tap"] is None

    # 6. Action/picker button (`受け取る`) must not be treated as a `popup_reward` receipt;
    #    blocked reward text (`確認`) on `class_card_receipt` must stay fail-closed with no tap.
    v_picker = _run21_w6_view(extra=(_el("button", "受け取る", (0.30, 0.84, 0.40, 0.05), "secondary"),))
    assert p.inspect_produce_screen(v_picker, guard=guard).kind != "popup_reward"
    v_blocked = _run21_w6_view(extra=(_el("text", "確認", (0.30, 0.84, 0.40, 0.05)),))
    assert p.inspect_produce_screen(v_blocked, guard=guard).kind == "popup_reward"
    assert p.scout_scene(v_blocked, st, guard=guard)["planned_tap"] is None

    # 7. Danger dialog must classify as danger and never tap.
    v_danger = _run21_w6_view(extra=(_el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),))
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p.scout_scene(v_danger, st, guard=guard)["planned_tap"] is None


def test_wave76u_class_card_receipt_icon_header_and_icon_banner():
    """Wave 76U (W2 steps 128-132, 葛城リーリヤ【白線】): confirmed `励まし` card reveal under
    fading `【高難易度】授業終了時、` banner where top-left `授業` pill OCR includes trailing
    whiteboard icon noise (`授業 三`, `授業 。三`, `授業 0三`) and card title strip carries a
    leading icon glyph (`button: "因 励まし"`).
    """
    from gk.agent import account_guard
    from gk.agent.handlers.base import HandlerContext, empty_report
    from gk.agent.handlers.popup_reward import (
        PopupRewardHandler,
        _has_class_header_button,
        _is_class_header_label,
    )
    from gk.agent.produce_guard import ProduceGuard

    # Unit checks on `_is_class_header_label`.
    for ok in ("授業", "授業 三", "授業 。三", "授業 0三", "授業　三"):
        assert _is_class_header_label(ok), ok
    for bad in ("", "授業終了時、", "授業終了時", "授業 終了", "授業 確認", "授業 購入", "授業 を", "授業 レス", "授業 123"):
        assert not _is_class_header_label(bad), bad

    def _w2_view(
        *,
        header_text: str = "授業 三",
        header_box: tuple[float, float, float, float] = (0.0444, 0.0292, 0.2222, 0.0917),
        header_state: str = "secondary",
        upper_kind: str = "text",
        upper_text: str = "励まし",
        lower_text: str = "因 励まし",
        tile_text: str = "励まし",
        class_end_kind: str = "text",
        extra: tuple = (),
        scale: float = 1.0,
        shift_x: float = 0.0,
        shift_y: float = 0.0,
        ts: float = 1798774547.8981278,
    ) -> p.View:
        def _b(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
            return (
                box[0] * scale + shift_x,
                box[1] * scale + shift_y,
                box[2] * scale,
                box[3] * scale,
            )

        return p.View(
            [
                _el("button", header_text, _b(header_box), header_state),
                _el("button", "審查基准 300", _b((0.7333, 0.0292, 0.2222, 0.0917)), "secondary"),
                _el("button", lower_text, _b((0.1056, 0.6594, 0.7889, 0.0448)), "secondary"),
                _el("text", "26/36", _b((0.4481, 0.0510, 0.1500, 0.0281))),
                _el("text", "100", _b((0.5130, 0.0844, 0.0963, 0.0271))),
                _el("text", "【高難易度】", _b((0.2389, 0.3406, 0.1204, 0.0208))),
                _el(
                    class_end_kind,
                    "授業終了時、",
                    _b((0.0333, 0.3396, 0.9352, 0.0990) if class_end_kind == "button" else (0.2278, 0.3583, 0.1241, 0.0208)),
                    "secondary" if class_end_kind == "button" else "",
                ),
                _el("text", "好印", _b((0.2778, 0.3802, 0.0500, 0.0146))),
                _el(
                    upper_kind,
                    upper_text,
                    _b((0.3630, 0.5729, 0.2741, 0.0656) if upper_kind == "button" else (0.4519, 0.6073, 0.0963, 0.0229)),
                    "secondary" if upper_kind == "button" else "",
                ),
                _el("text", "やる気+3", _b((0.2481, 0.7135, 0.1537, 0.0250))),
                _el("text", "やる気が6以上の場合、", _b((0.2444, 0.7396, 0.3500, 0.0292))),
                _el("text", "好印象+4", _b((0.6685, 0.7417, 0.1556, 0.0250))),
                _el("text", "二人三脚で、頑張ってください。", _b((0.1074, 0.7906, 0.5333, 0.0292))),
                _el("tile", tile_text, _b((0.3648, 0.4365, 0.2722, 0.1708)), tile_class="card"),
                *extra,
            ],
            ts=ts,
        )

    offer_deck = ["笑顔の基本+", "笑顔の基本", "手拍子+", "思い出し笑い"]
    prior_history = [
        {
            "week": 2,
            "ts": 1798774485.9610088,
            "screen": "card_pick",
            "offer_deck": list(offer_deck),
            "recommendation": {"action": "confirm_card", "pick": "励まし"},
            "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
        },
        {
            "week": 2,
            "ts": 1798774487.485368,
            "screen": "popup_reward",
            "recommendation": {
                "action": "wait_reward_transition",
                "cues": ["pitem_popup"],
                "reason": "passive P-item trigger toast",
            },
            "planned_tap": None,
        },
    ]

    def _state(
        *,
        deck: list[str] | None = None,
        history: list[dict] | None = None,
    ) -> p.ProduceState:
        return p.ProduceState(
            "wave76u-class-card-receipt",
            week=2,
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            deck=list(deck if deck is not None else [*offer_deck, "励まし"]),
            prior_history=list(history if history is not None else prior_history),
        )

    guard = ProduceGuard()

    # 1. Positive replays across observed header OCR variants, banner/upper element kinds, and scale/shift.
    for kwargs in (
        {"header_text": "授業 三"},
        {"header_text": "授業 。三"},
        {"header_text": "授業 0三"},
        {"header_text": "授業 三", "class_end_kind": "button"},
        {"header_text": "授業 三", "upper_kind": "button"},
        {"header_text": "授業 三", "scale": 0.85, "shift_x": 0.05, "shift_y": 0.04},
    ):
        v = _w2_view(**kwargs)
        st = _state()
        rep = p.scout_scene(v, st, guard=guard)
        assert rep["screen"] == "popup_reward", kwargs
        assert rep["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "励まし",
        }, kwargs
        tap = rep["planned_tap"]
        assert tap is not None and tap["label"] == "因 励まし", (kwargs, tap)
        assert p._anchored_tap(v, tap), kwargs
        assert st.deck.count("励まし") == 1
        assert guard.check_tap(v, tap["label"], tap["reason"])["decision"] == "allow"
        cap = account_guard.capability_for(rep, st)
        lease = account_guard.lease_for(st, rep["screen"])
        assert cap == {"kind": "advance_reward"} and lease == "in_produce"
        el = p._el_for_planned_tap(v, tap)
        assert account_guard.authorize(v, el, tap["point"], tap.get("drag_to"), cap, lease)["allowed"] is True

    # 2. Step 128 pre-reveal passive P-item toast (no card tile yet) must still wait.
    v_toast = p.View(
        [
            _el("button", "授業", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "審查基准 300", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
            _el("button", "あさり先生", (0.0556, 0.7083, 0.6778, 0.0344), "dim"),
            _el("text", "【高難易度】", (0.2389, 0.3406, 0.1204, 0.0208)),
            _el("text", "授業終了時、", (0.2278, 0.3583, 0.1241, 0.0208)),
            _el("text", "好印象関係のスキルカードを選択して獲得", (0.24, 0.38, 0.55, 0.022)),
            _el("text", "26/36", (0.4481, 0.0510, 0.1500, 0.0281)),
            _el("text", "100", (0.5130, 0.0844, 0.0963, 0.0271)),
        ],
        ts=1798774487.2229486,
    )
    rep_toast = p.scout_scene(v_toast, _state(), guard=guard)
    assert rep_toast["screen"] == "popup_reward"
    assert rep_toast["recommendation"]["action"] == "wait_reward_transition"
    assert rep_toast["planned_tap"] is None

    # 3. Fail-closed negatives:
    v = _w2_view()
    # 3a. No prior confirm_card history, missing deck increment, wrong pick, or stale timestamp.
    assert p.scout_scene(v, _state(history=[]), guard=guard)["planned_tap"] is None
    assert p.scout_scene(v, _state(deck=offer_deck), guard=guard)["planned_tap"] is None
    wrong_pick = [{**prior_history[0], "recommendation": {"action": "confirm_card", "pick": "深呼吸"}}]
    assert p.scout_scene(v, _state(history=wrong_pick), guard=guard)["planned_tap"] is None
    assert p.scout_scene(_w2_view(ts=1798774485.0), _state(), guard=guard)["planned_tap"] is None

    # 3b. Upgrade `+` mismatch or tile/title mismatch must never tap.
    assert p.scout_scene(_w2_view(lower_text="因 励まし+"), _state(), guard=guard)["planned_tap"] is None
    assert p.scout_scene(_w2_view(tile_text="深呼吸"), _state(), guard=guard)["planned_tap"] is None

    # 3c. Non-header `授業` text, dim/primary header state, or off-header geometry must never match
    #     `_has_class_header_button` or produce a `popup_reward` planned tap.
    base_info = p.inspect_produce_screen(v, guard=guard)
    for bad_kwargs in (
        {"header_text": "授業 終了"},
        {"header_text": "授業 確認"},
        {"header_text": "授業 を受ける"},
        {"header_state": "dim"},
        {"header_box": (0.0444, 0.2500, 0.2222, 0.0917)},  # misaligned vertically with 審査基準
        {"header_box": (0.0444, 0.4500, 0.2222, 0.0917)},  # below card tile top & misaligned with 審査基準
        {"header_box": (0.4000, 0.0292, 0.2222, 0.0917)},  # not left of centered card tile
    ):
        v_bad = _w2_view(**bad_kwargs)
        tile_bad = next(e for e in v_bad.all("tile") if e.tile_class == "card")
        assert not _has_class_header_button(v_bad, tile_bad), bad_kwargs
        rep_handler = PopupRewardHandler().plan(
            v_bad, base_info, _state(), empty_report(base_info), HandlerContext(persist=False, deals=4, guard=guard)
        )
        assert rep_handler["planned_tap"] is None, bad_kwargs
        if p.inspect_produce_screen(v_bad, guard=guard).kind == "popup_reward":
            assert p.scout_scene(v_bad, _state(), guard=guard)["planned_tap"] is None, bad_kwargs

    # 3d. Picker button (`受け取る`) must not classify as `popup_reward` or plan a popup tap;
    #     real modal / confirm / purchase / delete / follow / blocked controls must stay fail-closed.
    v_picker = _w2_view(extra=(_el("button", "受け取る", (0.30, 0.84, 0.40, 0.05), "secondary"),))
    assert p.inspect_produce_screen(v_picker, guard=guard).kind != "popup_reward"
    assert PopupRewardHandler().plan(
        v_picker, base_info, _state(), empty_report(base_info), HandlerContext(persist=False, deals=4, guard=guard)
    )["planned_tap"] is None
    for extra_el in (
        _el("dialog", "確認", (0.10, 0.25, 0.80, 0.50)),
        _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),
        _el("button", "決定", (0.30, 0.84, 0.40, 0.05), "primary"),
        _el("button", "キャンセル", (0.10, 0.84, 0.35, 0.05), "secondary"),
        _el("button", "購入する", (0.30, 0.84, 0.40, 0.05), "secondary"),
        _el("button", "削除する", (0.30, 0.84, 0.40, 0.05), "secondary"),
        _el("button", "フォローする", (0.30, 0.84, 0.40, 0.05), "secondary"),
        _el("text", "確認", (0.30, 0.84, 0.40, 0.05)),
    ):
        assert p.scout_scene(_w2_view(extra=(extra_el,)), _state(), guard=guard)["planned_tap"] is None, extra_el


def test_w7_card_pick_drink_reveal_support_toast_icon_run21_smoothie(tmp_path):
    """Exact Run #21 W7 (`20261228-114021-初-legend-葛城リーリヤ_Agitato_`, seq=27488, step 68):
    P-drink acquisition reveal (`ミックススムージー`, OCR `ミックススムージ` + `手札をすべて入れ替える 体力回復2`)
    overlaid on a dimmed `card_pick` background (`受け取る` dim, `カード除去` dim, `再抽選` secondary),
    where the left-margin icon of a dimmed support-card trigger toast above the reveal banner is emitted
    as a tiny unnamed `tile` (`class="card"`, `box=(0.0593, 0.3646, 0.0889, 0.05)`).

    Must resolve as `popup_reward` (`dismiss_popup`), allow via `ProduceGuard`, and resume cleanly via
    `produce_play(resume_campaign=...)`, while remaining fail-closed against real `card_pick` card tiles,
    named/ref/card-sized tiles, missing effect text, dialogs, and danger cues.
    """
    from gk.agent.produce_guard import ProduceGuard

    def _run21_w7_view(
        ts: float = 1798458640.662588,
        *,
        include_effect: bool = True,
        extra: tuple[p.El, ...] = (),
    ) -> p.View:
        els: list[p.El] = [
            _el("button", "Vo.レッスン 日 SP 心", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
            _el("button", "審查基准 300", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            p.El("icon", (0.4463, 0.5135, 0.1, 0.0688), "smoothie", "", True),
            _el("button", "ミックススムージ", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("button", "あと1回", (0.1093, 0.8146, 0.1389, 0.025), "dim"),
            _el("button", "あと4回", (0.7796, 0.8146, 0.137, 0.025), "dim"),
            _el("button", "カード除去", (0.0759, 0.8365, 0.2074, 0.0385), "dim"),
            _el("button", "受け取る", (0.3222, 0.825, 0.3556, 0.0615), "dim"),
            _el("button", "再抽選", (0.7704, 0.8385, 0.1556, 0.0375), "secondary"),
            _el("button", "国", (0.5852, 0.9167, 0.1111, 0.0625), "dim"),
            _el("button", "三", (0.8519, 0.9167, 0.1111, 0.0625), "dim"),
            _el("text", "22/45", (0.4556, 0.0396, 0.1481, 0.0292)),
            _el("text", "370", (0.5056, 0.0729, 0.1056, 0.0312)),
            _el("text", "得時、", (0.1722, 0.3917, 0.0815, 0.0229)),
            p.El("badge", (0.4926, 0.5437, 0.0407, 0.0219), "", ""),
            p.El(
                "tile",
                (0.0481, 0.9281, 0.0833, 0.0448),
                "フレッシュビネガー",
                "",
                False,
                "drink",
                0.771,
                {"kind": "drink", "id": 10},
            ),
            p.El("tile", (0.0593, 0.3646, 0.0889, 0.05), "", "", False, "card"),
        ]
        if include_effect:
            els.append(_el("button", "手札をすべて入れ替える 体力回復2", (0.1, 0.7042, 0.8, 0.074), "secondary"))
        els.extend(extra)
        return p.View(els, ts=ts)

    guard = ProduceGuard()
    v = _run21_w7_view()

    # 1. Exact Run #21 W7 replay: scout_scene + ProduceGuard allow.
    st = p.ProduceState(
        "run21-w7-smoothie",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=7,
        stamina=16,
        max_stamina=45,
        p_points=290,
        drinks=["アイスコーヒ一", "フレッシュビネガー"],
    )
    rep = p.scout_scene(v, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"] == {"drink": "ミックススムージー"}
    assert rep["recommendation"] == {"action": "dismiss_popup", "drink": "ミックススムージー"}
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "ミックススムージ"
    assert rep["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert "ミックススムージー" in st.drinks
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 1b. Two stacked tiny unnamed left-margin support-toast icons above the reveal banner also resolve.
    v_two_toasts = _run21_w7_view(
        extra=(p.El("tile", (0.0593, 0.4646, 0.0889, 0.05), "", "", False, "card"),)
    )
    assert p._card_pick_drink_overlay(v_two_toasts, p.parse_card_offers(v_two_toasts)) is not None

    # 2. Self-contained `resume_campaign` replay via `produce_play` (dry_run + live 1-step tap).
    syn_root = tmp_path / "run21_w7_smoothie_resume"
    syn_id = "20261228-114021-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=7,
        total_weeks=18,
        midterm_week=10,
        stamina=16,
        max_stamina=45,
        p_points=290,
        stats={"vo": 463, "da": 562, "vi": 705},
        drinks=["アイスコーヒ一", "フレッシュビネガー"],
        campaign_origin=syn_id,
        terminal_version=1,
        started_at=1798458021.0,
        updated_at=1798458399.7,
        history=[
            {
                "ts": 1798458388.7,
                "step": 59,
                "week": 7,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"pick": "祝福+", "action": "confirm_card"},
                "planned_tap": {"label": "受け取る", "point": [0.5, 0.8547]},
            },
            {
                "ts": 1798458391.3,
                "step": 61,
                "week": 7,
                "screen": "popup_reward",
                "dry_run": False,
                "recommendation": {"action": "dismiss_popup", "receipt_only": True, "acquired_card": "祝福+"},
                "planned_tap": {"label": "祝福+", "point": [0.5, 0.62085]},
            },
            {
                "ts": 1798458399.7,
                "step": 68,
                "week": 7,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"pick": None, "action": "wait_reward_tiles", "reason": "no verified skill card tile"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(syn_root, saved)
    r_dry = FakeProduceRun(
        [v],
        args={"dry_run": "1", "idol": saved.idol, "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v],
        args={"dry_run": "0", "idol": saved.idol, "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert not out.startswith("stopped safely"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "ミックススムージ"
    assert r_live.taps[0][2] == pytest.approx((0.50005, 0.6818), abs=1e-4)

    # 3. Fail-closed negative tests:
    #    a) Real `card_pick` with skill card tiles must stay `card_pick` (never `popup_reward`).
    v_real_card_pick = p.View(
        [
            _el("button", "Vo.レッスン 日 SP 心", (0.0444, 0.0187, 0.2241, 0.0927), "secondary"),
            _el("text", "獲得するスキルカードを選んでください", (0.15, 0.14, 0.70, 0.03)),
            p.El("tile", (0.07, 0.56, 0.24, 0.19), "エキサイト", "", False, "card"),
            p.El("tile", (0.38, 0.56, 0.24, 0.19), "スポットライト", "", False, "card"),
            p.El("tile", (0.69, 0.56, 0.24, 0.19), "演出計画", "", False, "card"),
            _el("button", "受け取る", (0.3222, 0.825, 0.3556, 0.0615), "dim"),
            _el("button", "再抽選", (0.7704, 0.8385, 0.1556, 0.0375), "secondary"),
        ],
        ts=v.ts,
    )
    assert p.inspect_produce_screen(v_real_card_pick, guard=guard).kind == "card_pick"
    assert p._card_pick_drink_overlay(v_real_card_pick, p.parse_card_offers(v_real_card_pick)) is None

    #    b) Named, ref-bearing, or card-sized off-center tiles must reject.
    base_no_toast_tile = [e for e in v.elements if e.box != (0.0593, 0.3646, 0.0889, 0.05)]
    for bad_tile in (
        p.El("tile", (0.0593, 0.3646, 0.0889, 0.05), "エキサイト", "", False, "card"),
        p.El("tile", (0.0593, 0.3646, 0.0889, 0.05), "", "", False, "card", None, {"kind": "card", "id": 1}),
        p.El("tile", (0.10, 0.48, 0.14, 0.12), "", "", False, "card"),
    ):
        v_bad = p.View([*base_no_toast_tile, bad_tile], ts=v.ts)
        assert p._card_pick_drink_overlay(v_bad, p.parse_card_offers(v_bad)) is None

    #    c) Missing effect text must reject OCR-drifted drink title (`ミックススムージ`).
    v_no_effect = _run21_w7_view(include_effect=False)
    assert p._card_pick_drink_overlay(v_no_effect, p.parse_card_offers(v_no_effect)) is None
    st_neg = p.ProduceState("run21-w7-neg", idol=saved.idol, plan="センス", week=7)
    assert p.scout_scene(v_no_effect, st_neg, guard=guard)["planned_tap"] is None

    #    d) Dialog present must reject.
    v_dialog = _run21_w7_view(extra=(_el("dialog", "確認", (0.10, 0.30, 0.80, 0.40)),))
    assert p._card_pick_drink_overlay(v_dialog, p.parse_card_offers(v_dialog)) is None

    #    e) Danger cues must classify as danger and never tap.
    v_danger = _run21_w7_view(extra=(_el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),))
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p.scout_scene(v_danger, st_neg, guard=guard)["planned_tap"] is None


def test_run21_w17_consult_card_receipt_misclassified_as_event_choice(tmp_path):
    """Wave 61K: W17 `相談` card acquisition receipt (`軌道修正+`, `button "} 軌道修正+"` +
    effect text matching event delta regex) must promote from `event_choice` to `consult`
    and acknowledge cleanly on both live and `resume_campaign` paths while failing closed
    on real `event_choice` screens."""
    guard = p.ProduceGuard()

    def _run21_w17_receipt_view(
        *,
        ts: float = 1798464782.0656116,
        include_consult_header: bool = True,
        include_effects: bool = True,
        extra: tuple[p.El, ...] = (),
    ) -> p.View:
        els: list[p.El] = []
        if include_consult_header:
            els.append(_el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"))
        els.extend([
            _el("button", "審查基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("icon", "110", (0.0852, 0.4198, 0.1, 0.0823)),
            _el("button", "青汁", (0.7852, 0.5385, 0.0759, 0.0698), "dim"),
            _el("button", "0", (0.0833, 0.6271, 0.1907, 0.026), "dim"),
            _el("button", "} 軌道修正+", (0.1056, 0.6594, 0.7889, 0.0448), "secondary"),
            _el("button", "終了", (0.7907, 0.8167, 0.2093, 0.0625), "secondary"),
            _el("button", "国", (0.5852, 0.9167, 0.1111, 0.0625), "dim"),
            _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
            _el("text", "45/45", (0.4556, 0.0417, 0.1407, 0.026)),
            _el("text", "73", (0.5389, 0.0729, 0.0685, 0.0292)),
            _el("text", "軌道修正+", (0.2833, 0.1375, 0.1907, 0.025)),
            _el("text", "パラメータ+6", (0.3111, 0.1719, 0.2611, 0.0271)),
            _el("text", "集中+3", (0.4093, 0.2021, 0.1296, 0.026)),
            _el("text", "除外以外にあるトラブルカード", (0.313, 0.2292, 0.5778, 0.0271)),
            _el("text", "カスタマイズ確認", (0.0759, 0.2667, 0.1944, 0.024)),
            _el("text", "が2枚以上の場合、パラメータ+3", (0.2833, 0.2594, 0.5056, 0.024)),
            _el("text", "レッスン中1回", (0.287, 0.2875, 0.2259, 0.024)),
            _el("text", "SALE", (0.137, 0.4677, 0.0778, 0.0187)),
            _el("text", "P", (0.0944, 0.4865, 0.0259, 0.0156)),
            _el("text", "110", (0.8074, 0.4844, 0.063, 0.0198)),
            _el("text", "SALE", (0.137, 0.6135, 0.0778, 0.0187)),
            _el("text", "軌道修正+", (0.4204, 0.6177, 0.1611, 0.025)),
            _el("text", "100", (0.1222, 0.6302, 0.0667, 0.0187)),
            _el("text", "100", (0.7981, 0.6281, 0.0741, 0.0229)),
            p.El("tile", (0.0667, 0.1385, 0.2037, 0.1146), "軌道修正", "", False, "card", None, {"kind": "card", "id": 48}),
            p.El("tile", (0.7333, 0.5208, 0.1778, 0.099), "初星スペシャル青汁", "", False, "drink", None, {"kind": "drink", "id": 18}),
            p.El("tile", (0.3481, 0.4229, 0.3056, 0.1927), "軌道修正", "", False, "card", None, {"kind": "card", "id": 48}),
            p.El("tile", (0.0907, 0.5219, 0.1741, 0.0979), "初星黒酢", "", False, "drink", None, {"kind": "drink", "id": 21}),
            p.El("tile", (0.7315, 0.376, 0.1815, 0.1), "ねぎらいコーヒー", "", False, "card", None, {"kind": "item", "id": 112}),
            p.El("tile", (0.087, 0.376, 0.1815, 0.1), "輝くキ三へ", "", False, "card", None, {"kind": "card", "id": 238}),
        ])
        if include_effects:
            els.extend([
                _el("text", "パラメータ+6", (0.1444, 0.7135, 0.2574, 0.025)),
                _el("text", "集中+3", (0.2426, 0.7396, 0.1315, 0.0292)),
                _el("text", "除外以外にあるトラブルカードが", (0.1426, 0.7688, 0.6167, 0.0271)),
                _el("text", "2枚以上の場合、パラメータ+3", (0.1148, 0.7969, 0.4778, 0.0271)),
                _el("text", "レッスン中1回", (0.1148, 0.826, 0.2333, 0.0271)),
            ])
        els.extend(extra)
        return p.View(els, ts=ts)

    v1 = _run21_w17_receipt_view()
    v2 = _run21_w17_receipt_view(ts=v1.ts + 1.0)
    info = p.inspect_produce_screen(v1, guard=guard)
    assert info.kind == "consult"
    assert info.cues == ("相談", "card_receipt")
    assert info.danger.in_consult_shop

    confirm_ev = {
        "ts": 1798464605.3972912,
        "step": 115,
        "screen": "consult",
        "week": 17,
        "stamina": 45,
        "max_stamina": 45,
        "p_points": 173,
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_card",
                "target": "軌道修正+",
                "slot": [4, 4],
                "price": 100,
            },
            "options": [],
        },
        "planned_tap": {
            "label": "交换",
            "point": [0.69815, 0.90625],
            "reason": "confirm 相談 P-point exchange (軌道修正+)",
        },
    }

    # 1a. Live step-116 replay (post-confirm_exchange): acknowledges cleanly and guard allows.
    st_live = p.ProduceState(
        run_id="run21-w17-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=73,
        deck=["ステップの基本+", "願いの力+", "軌道修正+"],
        history=[deepcopy(confirm_ev)],
    )
    rep_live = p.scout_scene(v1, st_live, guard=guard)
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "軌道修正+",
    }
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "} 軌道修正+"
    assert rep_live["planned_tap"]["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert guard.check_tap(v1, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 1b. Live step-116 with active consult_pending_confirm (p_points already dropped 173 -> 73).
    st_pending = deepcopy(st_live)
    st_pending.p_points = 173
    st_pending.consult_pending_confirm = {
        "kind": "buy_card",
        "item_kind": "buy_card",
        "target": "軌道修正+",
        "slot": [4, 4],
        "price": 100,
        "ts": v1.ts - 2.0,
    }
    rep_pending = p.scout_scene(v1, st_pending, guard=guard)
    assert rep_pending["screen"] == "popup_reward"
    assert rep_pending["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "軌道修正+",
    }
    assert rep_pending["planned_tap"]["label"] == "} 軌道修正+"

    # 2. Self-contained `resume_campaign` replay (`dry_run="1"` and `dry_run="0"`).
    syn_root = tmp_path / "run21_w17_consult_card_receipt"
    syn_id = "20261228-132029-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=73,
        stats={"vo": 1237, "da": 1476, "vi": 1892},
        deck=["ステップの基本+", "願いの力+", "軌道修正+"],
        drinks=["初星黒酢", "アイスコーヒ一", "ブーストエキス"],
        items=["夢にあふれた大荷物"],
        history=[
            deepcopy(confirm_ev),
            {
                "ts": 1798464616.7386658,
                "step": 119,
                "screen": "event_choice",
                "week": 17,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 73,
                "dry_run": False,
                "recommendation": {"action": "wait_event_effects", "reason": "Unverified event layout or scenario"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(syn_root, saved)

    r_dry = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "0", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert not out.startswith("stopped safely"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "} 軌道修正+"
    assert r_live.taps[0][2] == pytest.approx((0.50005, 0.6818), abs=1e-4)

    # 3. Fail-closed negative tests:
    #    a) Real `event_choice` screen must remain `event_choice` and never match `_consult_card_receipt_layout`.
    v_real_event = p.View(
        [
            _el("button", "スキップ", (0.82, 0.03, 0.14, 0.04), "secondary"),
            _el("button", "ボーカル+15", (0.10, 0.56, 0.80, 0.07), "secondary"),
            _el("button", "ダンス+15", (0.10, 0.66, 0.80, 0.07), "secondary"),
        ],
        ts=v1.ts,
    )
    assert p.inspect_produce_screen(v_real_event, guard=guard).kind == "event_choice"
    assert p._consult_card_receipt_layout(v_real_event) is None

    #    b) Extra event choice button or event control on a `相談` screen must NOT promote to `consult`.
    v_two_choices = _run21_w17_receipt_view(
        extra=(_el("button", "体力回復+10", (0.1056, 0.54, 0.7889, 0.0448), "secondary"),)
    )
    assert p._consult_card_receipt_layout(v_two_choices) is None
    assert p.inspect_produce_screen(v_two_choices, guard=guard).kind == "event_choice"

    v_with_skip = _run21_w17_receipt_view(
        extra=(_el("button", "早送り", (0.80, 0.03, 0.16, 0.04), "secondary"),)
    )
    assert p._consult_card_receipt_layout(v_with_skip) is None
    assert p.inspect_produce_screen(v_with_skip, guard=guard).kind == "event_choice"

    #    c) Missing `相談` header or missing card effect lines must fail closed.
    v_no_header = _run21_w17_receipt_view(include_consult_header=False)
    assert p._consult_card_receipt_layout(v_no_header) is None
    assert p.inspect_produce_screen(v_no_header, guard=guard).kind == "event_choice"

    v_no_effects = _run21_w17_receipt_view(include_effects=False)
    assert p._consult_card_receipt_layout(v_no_effects) is None
    assert p.inspect_produce_screen(v_no_effects, guard=guard).kind == "event_choice"

    #    d) Active `交換する` button (non-dim) or dialog/danger must fail closed.
    v_active_exchange = _run21_w17_receipt_view(
        extra=(_el("button", "交換する", (0.32, 0.82, 0.36, 0.06), "primary"),)
    )
    assert p._consult_card_receipt_layout(v_active_exchange) is None

    v_danger = _run21_w17_receipt_view(
        extra=(_el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),)
    )
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"
    assert p._consult_card_receipt_layout(v_danger) is None

    #    e) Without matching `confirm_exchange` history, `scout_scene` must NOT tap.
    st_no_hist = p.ProduceState(
        run_id="run21-w17-no-hist",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=73,
        deck=["ステップの基本+", "願いの力+", "軌道修正+"],
    )
    assert p._consult_purchase_receipt(v1, st_no_hist) is None
    assert p.scout_scene(v1, st_no_hist, guard=guard)["planned_tap"] is None


def test_run23_w13_consult_card_receipt_unlabeled_tile_plus_banner(tmp_path):
    """Wave 63D: W13 `相談` card acquisition receipt (`+ スタンドプレー+`) where the glowing
    reveal animation leaves the centered card tile unlabeled (`text=""`) must still promote
    from `event_choice` to `consult` (`card_receipt`), acknowledge cleanly on live and
    `resume_campaign` paths, and remain strictly fail-closed on real `event_choice` screens
    and live interactive `相談` shop grids."""
    guard = p.ProduceGuard()

    def _run23_w13_receipt_view(
        *,
        ts: float = 1798487964.995081,
        reveal_tile_text: str = "",
        include_nameplate: bool = True,
        nameplate_text: str = "スタンドプレー+",
        banner_text: str = "+ スタンドプレー+",
        include_consult_header: bool = True,
        include_effects: bool = True,
        extra: tuple[p.El, ...] = (),
    ) -> p.View:
        els: list[p.El] = []
        if include_consult_header:
            els.append(_el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"))
        els.extend([
            _el("button", "審查基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", banner_text, (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("button", "終了", (0.7907, 0.8167, 0.2093, 0.0625), "secondary"),
            _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
            _el("text", "45/45", (0.4537, 0.0417, 0.1426, 0.026)),
            _el("text", "75", (0.537, 0.0729, 0.0704, 0.0292)),
            _el("text", "スタンドプレー+", (0.2852, 0.1354, 0.3056, 0.0302)),
            _el("text", "パラメータ+12", (0.313, 0.174, 0.2778, 0.025)),
            _el("text", "元気+7", (0.4093, 0.2021, 0.1278, 0.026)),
            _el("text", "集中+7", (0.4148, 0.2302, 0.1222, 0.026)),
            _el("text", "カスタマイズ確認", (0.0759, 0.2667, 0.1926, 0.024)),
            _el("text", "消費体力増加2ターン", (0.4148, 0.2583, 0.3296, 0.0271)),
            _el("text", "重複不可", (0.2852, 0.2896, 0.1389, 0.0219)),
            _el("text", "SALE", (0.1389, 0.4688, 0.0741, 0.0177)),
            _el("text", "P", (0.0981, 0.4865, 0.0222, 0.0146)),
            _el("text", "110", (0.1259, 0.4865, 0.0574, 0.0156)),
            _el("text", "150", (0.8074, 0.4844, 0.063, 0.0198)),
            _el("text", "SALE", (0.1333, 0.6125, 0.0833, 0.0219)),
            _el("text", "100", (0.1222, 0.6302, 0.0667, 0.0187)),
            _el("text", "100", (0.8, 0.6292, 0.0704, 0.0198)),
            p.El("tile", (0.0667, 0.1385, 0.2037, 0.1146), "スタンドプレー+", "", False, "card", None, {"kind": "card", "id": 588}),
            p.El("tile", (0.3648, 0.4365, 0.2722, 0.1708), reveal_tile_text, "", False, "card", None, None),
            p.El("tile", (0.7333, 0.376, 0.1778, 0.1), "鳴り止まない拍手", "", False, "card", None, {"kind": "card", "id": 257}),
            p.El("tile", (0.0907, 0.376, 0.1778, 0.0979), "成功への道筋", "", False, "card", None, {"kind": "card", "id": 163}),
            p.El("tile", (0.0907, 0.5229, 0.1611, 0.0958), "初星ブーストエナジー", "", False, "drink", None, {"kind": "drink", "id": 20}),
        ])
        if include_nameplate:
            els.append(_el("text", nameplate_text, (0.3796, 0.6042, 0.2407, 0.0302)))
        if include_effects:
            els.extend([
                _el("text", "パラメータ+12", (0.1444, 0.7135, 0.2778, 0.024)),
                _el("text", "元気+7", (0.2426, 0.7417, 0.1278, 0.026)),
                _el("text", "集中+7", (0.2463, 0.7688, 0.1241, 0.026)),
                _el("text", "消費体力増加2ターン", (0.2444, 0.7979, 0.3333, 0.0271)),
                _el("text", "重複不可", (0.1167, 0.8271, 0.1426, 0.025)),
            ])
        els.extend(extra)
        return p.View(els, ts=ts)

    # 1. Unlabeled centered tile (Run #23 Steps 21-24), unlabeled tile without nameplate, and labeled tile (`/tmp/run23_agitato_done_scene.json`).
    v_unlabeled = _run23_w13_receipt_view(reveal_tile_text="")
    v_banner_only = _run23_w13_receipt_view(reveal_tile_text="", include_nameplate=False)
    v_labeled = _run23_w13_receipt_view(reveal_tile_text="スタンドプレ一", ts=1798488035.2291343)
    for vw in (v_unlabeled, v_banner_only, v_labeled):
        info = p.inspect_produce_screen(vw, guard=guard)
        assert info.kind == "consult"
        assert info.cues == ("相談", "card_receipt")
        assert info.danger.in_consult_shop

    confirm_ev = {
        "ts": 1798487957.5018206,
        "step": 20,
        "screen": "consult",
        "week": 13,
        "stamina": 45,
        "max_stamina": 45,
        "p_points": 185,
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_card",
                "target": "スタンドプレー+",
                "slot": [4, 4],
                "price": 110,
            },
            "options": [],
        },
        "planned_tap": {
            "label": "交換",
            "point": [0.69815, 0.90625],
            "reason": "confirm 相談 P-point exchange (スタンドプレー+)",
        },
    }

    # 2. Live `scout_scene` acknowledges cleanly and `ProduceGuard` allows.
    st_live = p.ProduceState(
        run_id="run23-w13-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=13,
        stamina=45,
        max_stamina=45,
        p_points=75,
        deck=["ステップの基本+", "スタンドプレー+"],
        history=[deepcopy(confirm_ev)],
    )
    for vw in (v_unlabeled, v_banner_only, v_labeled):
        rep = p.scout_scene(vw, st_live, guard=guard)
        assert rep["screen"] == "popup_reward"
        assert rep["recommendation"] == {
            "action": "dismiss_popup",
            "receipt_only": True,
            "acquired_card": "スタンドプレー+",
        }
        assert rep["planned_tap"] is not None
        assert rep["planned_tap"]["label"] == "+ スタンドプレー+"
        assert guard.check_tap(vw, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    # 3. Isolated `resume_campaign` replay (`dry_run="1"` and `dry_run="0"`, no `resume_shop`).
    syn_root = tmp_path / "run23_w13_consult_card_receipt"
    syn_id = "20261228-195653-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=13,
        stamina=45,
        max_stamina=45,
        p_points=75,
        stats={"vo": 645, "da": 600, "vi": 1364},
        deck=["ステップの基本+", "スタンドプレー+"],
        drinks=["スタミナ爆発ドリンク", "ブーストエキス", "厳選初星マキアート"],
        items=["天性の才能"],
        history=[
            deepcopy(confirm_ev),
            {
                "ts": 1798487966.3516374,
                "step": 24,
                "screen": "event_choice",
                "week": 13,
                "stamina": 45,
                "max_stamina": 45,
                "p_points": 75,
                "dry_run": False,
                "recommendation": {"action": "wait_event_effects", "reason": "Unverified event layout or scenario"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(syn_root, saved)

    v_unlabeled_2 = _run23_w13_receipt_view(reveal_tile_text="", ts=v_unlabeled.ts + 1.0)
    r_dry = FakeProduceRun(
        [v_unlabeled, v_unlabeled_2],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v_unlabeled, v_unlabeled_2],
        args={"dry_run": "0", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert not out.startswith("stopped safely"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "+ スタンドプレー+"

    # 4. Fail-closed negative tests:
    #    a) Genuine `event_choice` screen (even with an unlabeled card tile) must stay `event_choice`.
    v_event = p.View(
        [
            _el("button", "スキップ", (0.82, 0.03, 0.14, 0.04), "secondary"),
            _el("button", "ボーカル+15", (0.10, 0.56, 0.80, 0.07), "secondary"),
            _el("button", "ダンス+15", (0.10, 0.66, 0.80, 0.07), "secondary"),
            p.El("tile", (0.3648, 0.4365, 0.2722, 0.1708), "", "", False, "card", None, None),
        ],
        ts=v_unlabeled.ts,
    )
    assert p._consult_card_receipt_layout(v_event) is None
    assert p.inspect_produce_screen(v_event, guard=guard).kind == "event_choice"

    #    b) Missing `相談` header or conflicting nameplate vs banner must fail closed.
    assert p._consult_card_receipt_layout(_run23_w13_receipt_view(include_consult_header=False)) is None
    assert p._consult_card_receipt_layout(_run23_w13_receipt_view(nameplate_text="軌道修正+")) is None

    #    c) Non-empty unrecognized tile text must NOT fall back to nameplate/banner.
    assert p._consult_card_receipt_layout(_run23_w13_receipt_view(reveal_tile_text="未知のカード")) is None

    #    d) Live interactive `相談` shop (active `交換する` / `強化`) must fail closed.
    v_interactive = _run23_w13_receipt_view(
        extra=(_el("button", "交換する", (0.32, 0.82, 0.36, 0.06), "primary"),)
    )
    assert p._consult_card_receipt_layout(v_interactive) is None

    #    e) Without matching `confirm_exchange` history, `scout_scene` must NOT tap.
    st_no_hist = p.ProduceState(
        run_id="run23-w13-no-hist",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        week=13,
        stamina=45,
        max_stamina=45,
        p_points=75,
        deck=["ステップの基本+", "スタンドプレー+"],
    )
    assert p._consult_purchase_receipt(v_unlabeled, st_no_hist) is None
    assert p.scout_scene(v_unlabeled, st_no_hist, guard=guard)["planned_tap"] is None


def test_run23_w13_consult_card_receipt_sale_bg_and_restore_error(tmp_path):
    """Wave 63E: inlined `/tmp/run23_agitato_finished_scene.json` (background SALE/150) + restore error surfacing."""
    guard = p.ProduceGuard()

    def _finished_view(ts: float = 1798488896.1638787) -> p.View:
        return p.View(
            [
                _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
                p.El("icon", (0.7556, 0.4062, 0.1148, 0.0979), "150", "", True, "", 1.0, None),
                _el("button", "100 0", (0.0815, 0.6271, 0.1926, 0.025), "dim"),
                _el("button", "+ スタンドプレー+", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
                _el("button", "終了", (0.7907, 0.8167, 0.2093, 0.0625), "secondary"),
                _el("button", "国", (0.5852, 0.9167, 0.1111, 0.0625), "dim"),
                _el("button", "+", (0.7185, 0.9167, 0.1111, 0.0625), "dim"),
                _el("text", "45/45", (0.4556, 0.0417, 0.1407, 0.026)),
                _el("text", "75", (0.537, 0.0729, 0.0704, 0.0292)),
                _el("text", "スタンドプレー+", (0.2852, 0.1354, 0.3056, 0.0302)),
                _el("text", "パラメータ+12", (0.313, 0.174, 0.2778, 0.025)),
                _el("text", "元気+7", (0.4093, 0.2021, 0.1278, 0.026)),
                _el("text", "集中+7", (0.413, 0.2302, 0.1241, 0.026)),
                _el("text", "カスタマイズ確認", (0.0741, 0.2667, 0.1944, 0.024)),
                _el("text", "消費体力増加2ターン", (0.4148, 0.2583, 0.3296, 0.0271)),
                _el("text", "重複不可", (0.2852, 0.2896, 0.1389, 0.0219)),
                _el("text", "SALE", (0.137, 0.4688, 0.0759, 0.0177)),
                _el("text", "P", (0.0981, 0.4875, 0.0222, 0.0135)),
                _el("text", "110", (0.1259, 0.4885, 0.0556, 0.0115)),
                _el("text", "SALE", (0.1352, 0.6146, 0.0815, 0.0177)),
                _el("text", "スタンドプレー+", (0.3722, 0.6188, 0.2556, 0.024)),
                _el("text", "100", (0.8019, 0.6292, 0.0685, 0.0198)),
                _el("text", "パラメータ+12", (0.1444, 0.7135, 0.2778, 0.024)),
                _el("text", "元気+7", (0.2426, 0.7417, 0.1278, 0.026)),
                _el("text", "集中+7", (0.2463, 0.7688, 0.1241, 0.026)),
                _el("text", "消費体力増加2ターン", (0.2444, 0.7979, 0.3333, 0.0271)),
                _el("text", "重複不可", (0.1167, 0.8271, 0.1426, 0.025)),
                p.El("badge", (0.2296, 0.1854, 0.0204, 0.0115), "", "", False, "", 1.0, None),
                p.El("badge", (0.8704, 0.4156, 0.0204, 0.0115), "", "", False, "", 1.0, None),
                p.El("tile", (0.0667, 0.1385, 0.2037, 0.1146), "スタンドプレー+", "", False, "card", 0.965, {"kind": "card", "id": 588}),
                p.El("tile", (0.3481, 0.424, 0.3056, 0.1927), "", "", False, "card", None, None),
                p.El("tile", (0.7333, 0.376, 0.1778, 0.1), "鳴り止まない拍手", "", False, "card", 0.807, {"kind": "card", "id": 257}),
                p.El("tile", (0.0907, 0.376, 0.1759, 0.099), "成功への道筋", "", False, "card", 0.525, {"kind": "card", "id": 163}),
                p.El("tile", (0.0907, 0.5219, 0.1593, 0.0969), "初星ブーストエナジー", "", False, "drink", 0.66, {"kind": "drink", "id": 20}),
            ],
            ts=ts,
        )

    v1 = _finished_view()
    v2 = _finished_view(ts=v1.ts + 1.0)
    info = p.inspect_produce_screen(v1, guard=guard)
    assert info.kind == "consult"
    assert info.cues == ("相談", "card_receipt")
    assert info.danger.in_consult_shop

    confirm_ev = {
        "ts": 1798487957.5018206,
        "step": 20,
        "screen": "consult",
        "week": 13,
        "stamina": 45,
        "max_stamina": 45,
        "p_points": 185,
        "dry_run": False,
        "recommendation": {
            "best": {
                "kind": "confirm_exchange",
                "item_kind": "buy_card",
                "target": "スタンドプレー+",
                "slot": [4, 4],
                "price": 110,
            },
            "options": [],
        },
        "planned_tap": {
            "label": "交換",
            "point": [0.69815, 0.90625],
            "reason": "confirm 相談 P-point exchange (スタンドプレー+)",
        },
    }

    syn_root = tmp_path / "run23_w13_sale_bg"
    syn_id = "20261228-195653-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=13,
        stamina=45,
        max_stamina=45,
        p_points=75,
        stats={"vo": 645, "da": 600, "vi": 1364},
        deck=["ステップの基本+", "スタンドプレー+"],
        drinks=["スタミナ爆発ドリンク", "ブーストエキス", "厳選初星マキアート"],
        items=["天性の才能"],
        history=[deepcopy(confirm_ev)],
    )
    p.save_run(syn_root, saved)

    rep = p.scout_scene(v1, saved, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "+ スタンドプレー+"
    assert rep["planned_tap"]["reason"] == "acknowledge confirmed 相談 card スタンドプレー+"
    assert guard.check_tap(v1, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"

    r_dry = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "0", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert not out.startswith("stopped safely"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "+ スタンドプレー+"

    # Orphaned newer `running` segment (Run #23 20261228-200732-初-legend-auto.json incident):
    # `produce_play` must surface the real restore error instead of masking it as missing receipt.
    orphan_root = tmp_path / "run23_w13_orphan_child"
    p.save_run(orphan_root, saved)
    orphan = p.ProduceState(
        run_id="20261228-200732-初-legend-auto",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="running",
        campaign_parent=syn_id,
        week=13,
        stamina=45,
        max_stamina=45,
        p_points=75,
        stats={"vo": 645, "da": 600, "vi": 1364},
        deck=["ステップの基本+", "スタンドプレー+"],
        drinks=["スタミナ爆発ドリンク", "ブーストエキス", "厳選初星マキアート"],
        items=["天性の才能"],
        history=[],
    )
    p.save_run(orphan_root, orphan)
    r_orphan = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "0", "scenario": "初", "difficulty": "legend", "resume_campaign": syn_id, "max_steps": "1"},
        data_dir=orphan_root,
    )
    orphan_out = asyncio.run(p.produce_play(r_orphan))
    assert orphan_out == "stopped safely: interrupted shop verification failed (expected latest live campaign segment)"
    assert r_orphan.taps == []

    # Fail-closed negative: live interactive `相談` shop with `SALE` / `150` / `交換する` is NEVER a card receipt.
    v_live_shop = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("text", "Pポイントと交換するものを選んでください", (0.14, 0.22, 0.72, 0.03)),
            _el("text", "45/45", (0.4556, 0.0417, 0.1407, 0.026)),
            _el("text", "75", (0.537, 0.0729, 0.0704, 0.0292)),
            _el("text", "SALE", (0.137, 0.4688, 0.0759, 0.0177)),
            _el("text", "110", (0.1259, 0.4885, 0.0556, 0.0115)),
            _el("text", "150", (0.8074, 0.4844, 0.063, 0.0198)),
            p.El("tile", (0.0907, 0.376, 0.1759, 0.099), "成功への道筋", "", False, "card", 0.9, {"kind": "card", "id": 163}),
            p.El("tile", (0.4111, 0.376, 0.1778, 0.1), "スタンドプレー+", "", False, "card", 0.95, {"kind": "card", "id": 588}),
            p.El("tile", (0.7333, 0.376, 0.1778, 0.1), "鳴り止まない拍手", "", False, "card", 0.9, {"kind": "card", "id": 257}),
            _el("button", "交換する", (0.32, 0.8167, 0.36, 0.0625), "primary"),
            _el("button", "終了", (0.7907, 0.8167, 0.2093, 0.0625), "secondary"),
        ],
        ts=v1.ts,
    )
    assert p._consult_card_receipt_layout(v_live_shop) is None
    shop_info = p.inspect_produce_screen(v_live_shop, guard=guard)
    assert shop_info.kind == "consult"
    assert "card_receipt" not in shop_info.cues
    assert p._consult_purchase_receipt(v_live_shop, saved) is None


def test_wave65h_run25_w15_unlabeled_event_card_receipt_replay(tmp_path):
    """Wave 65H: Live Run #25 W15 post-`授業` support-event earned skill card receipt
    (`夏夜に咲く思い出+` with `NEW` badge, centered reveal tile, rainbow header, and produce
    HUD, without a `スキルカード獲得` banner) must promote to `popup_reward`, record the
    gained card once, pass `ProduceGuard.check_tap`, and resume cleanly via `resume_campaign`."""
    guard = p.ProduceGuard()

    def _run25_w15_receipt_view(
        *,
        ts: float = 1798512763.1074827,
        tile_text: str = "夏夜に咲く思い出",
        banner_text: str = "夏夜に咲く思い出+",
        include_nameplate: bool = True,
        include_new: bool = True,
        include_hud: bool = True,
        include_effects: bool = True,
        extra: tuple[p.El, ...] = (),
    ) -> p.View:
        els: list[p.El] = []
        if include_hud:
            els.extend([
                _el("button", "最終まで 3週", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("button", "審查基準 950", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
                _el("text", "36/36", (0.4074, 0.051, 0.1926, 0.0281)),
                _el("text", "125", (0.5111, 0.0823, 0.0981, 0.0302)),
            ])
        els.append(_el("button", banner_text, (0.1056, 0.6594, 0.7889, 0.0448), "primary"))
        if include_nameplate:
            els.append(_el("text", "夏夜に咲く思い出+", (0.363, 0.6135, 0.2722, 0.024)))
        if include_new:
            els.append(_el("text", "NEW", (0.0981, 0.6292, 0.1093, 0.0302)))
        if include_effects:
            els.extend([
                _el("text", "ランダムな山札か捨札の眠気を除外に移動", (0.1426, 0.7125, 0.6815, 0.025)),
                _el("text", "スキルカード使用数追加+1", (0.1944, 0.7438, 0.4704, 0.0208)),
                _el("text", "以降、スキルカードを5回使用するごとに、パ", (0.1444, 0.7719, 0.7333, 0.0208)),
                _el("text", "ラメータ+4", (0.1204, 0.799, 0.1852, 0.024)),
                _el("text", "重複不可レッスン中1回", (0.1167, 0.8271, 0.3685, 0.0229)),
            ])
        els.append(
            p.El(
                "tile",
                (0.3556, 0.4292, 0.2907, 0.1823),
                tile_text,
                "",
                False,
                "card",
                0.804,
                {"kind": "card", "id": 416} if tile_text else None,
            )
        )
        els.extend(extra)
        return p.View(els, ts=ts)

    # 1. Exact Run #25 W15 frame, icon-prefixed banner, and glowing unlabeled tile all promote cleanly.
    v1 = _run25_w15_receipt_view()
    v2 = _run25_w15_receipt_view(ts=v1.ts + 1.0)
    v_icon_banner = _run25_w15_receipt_view(banner_text="} 夏夜に咲く思い出+")
    v_unlabeled_tile = _run25_w15_receipt_view(tile_text="", include_nameplate=False)
    for vw in (v1, v_icon_banner, v_unlabeled_tile):
        info = p.inspect_produce_screen(vw, guard=guard)
        assert info.kind == "popup_reward"
        assert info.cues == ("card_popup",)
        assert info.acquired_card == "夏夜に咲く思い出+"
        assert not info.danger.dangerous

    # 2. Live scout_scene records gained card once, plans guarded dismiss tap, and settles on repeat frame.
    st = p.ProduceState(
        run_id="run25-w15-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        week=15,
        stamina=36,
        max_stamina=36,
        p_points=125,
        deck=["ステップの基本+", "願いの力+"],
    )
    rep = p.scout_scene(v1, st, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["parsed"]["acquired_card"] == "夏夜に咲く思い出+"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["acquired_card"] == "夏夜に咲く思い出+"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "夏夜に咲く思い出+"
    assert guard.check_tap(v1, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"
    assert st.deck.count("夏夜に咲く思い出+") == 1

    # 3. Isolated `resume_campaign` replay (`dry_run=1` verifies checkpoint, `dry_run=0` sends 1 guarded tap).
    cid = "20261229-024538-初-legend-葛城リーリヤ_Agitato_"
    saved = p.ProduceState(
        run_id=cid,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        status="stopped",
        week=15,
        stamina=36,
        max_stamina=36,
        p_points=125,
        stats={"vo": 800, "da": 750, "vi": 1400},
        deck=["ステップの基本+", "願いの力+"],
        drinks=["厳選初星マキアート"],
        items=["天性の才能"],
        history=[],
    )
    p.save_run(tmp_path, saved)

    r_dry = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "1", "scenario": "初", "difficulty": "legend", "resume_campaign": cid, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v1, v2],
        args={"dry_run": "0", "scenario": "初", "difficulty": "legend", "resume_campaign": cid, "max_steps": "1"},
        data_dir=tmp_path,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert not out.startswith("stopped safely"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "夏夜に咲く思い出+"


def test_wave65h_unlabeled_card_receipt_fail_closed_negatives():
    """Wave 65H fail-closed negatives: `card_pick`, `event_choice`, `week_schedule`, dialogs,
    danger cues, actionable buttons, and `unknown` without a centered card reveal or HUD/NEW
    cues MUST NOT match `_unlabeled_card_receipt_layout`."""
    guard = p.ProduceGuard()

    base_els = [
        _el("button", "最終まで 3週", (0.0444, 0.0292, 0.2222, 0.0917), "secondary"),
        _el("button", "審查基準 950", (0.7333, 0.0292, 0.2222, 0.0917), "secondary"),
        _el("button", "夏夜に咲く思い出+", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
        _el("text", "夏夜に咲く思い出+", (0.363, 0.6135, 0.2722, 0.024)),
        _el("text", "NEW", (0.0981, 0.6292, 0.1093, 0.0302)),
        _el("text", "ランダムな山札か捨札の眠気を除外に移動", (0.1426, 0.7125, 0.6815, 0.025)),
        _el("text", "スキルカード使用数追加+1", (0.1944, 0.7438, 0.4704, 0.0208)),
        _el("text", "重複不可レッスン中1回", (0.1167, 0.8271, 0.3685, 0.0229)),
        p.El("tile", (0.3556, 0.4292, 0.2907, 0.1823), "夏夜に咲く思い出", "", False, "card", 0.804, {"kind": "card", "id": 416}),
    ]

    # 1. Real `card_pick` (second card tile or `決定`/`選択` button) must NOT match.
    v_card_pick_multi = p.View(
        [*base_els, p.El("tile", (0.06, 0.43, 0.25, 0.18), "願いの力+", "", False, "card", 0.9, None)],
        ts=100.0,
    )
    assert p._unlabeled_card_receipt_layout(v_card_pick_multi) is None
    assert p.inspect_produce_screen(v_card_pick_multi, guard=guard).kind != "popup_reward"

    for btn_word in ("決定", "選択", "交換", "削除", "強化", "終了", "再挑戦", "キャンセル"):
        v_btn = p.View([*base_els, _el("button", btn_word, (0.35, 0.86, 0.30, 0.06), "secondary")], ts=100.0)
        assert p._unlabeled_card_receipt_layout(v_btn) is None, f"must reject {btn_word}"

    # 2. Real `event_choice` (with SKIP or extra choice button) must NOT match.
    v_event = p.View(
        [*base_els, _el("button", "SKIP", (0.78, 0.90, 0.18, 0.05), "secondary")],
        ts=100.0,
    )
    assert p._unlabeled_card_receipt_layout(v_event) is None
    assert p.inspect_produce_screen(v_event, guard=guard).kind != "popup_reward"

    # 3. `week_schedule` (activity buttons present) must NOT match.
    v_schedule = p.View(
        [
            *base_els,
            _el("button", "授業", (0.10, 0.76, 0.22, 0.12), "secondary"),
            _el("button", "おでかけ", (0.38, 0.76, 0.22, 0.12), "secondary"),
        ],
        ts=100.0,
    )
    assert p._unlabeled_card_receipt_layout(v_schedule) is None

    # 4. Dialog present or danger text must NOT match / must stay danger.
    v_dialog = p.View([*base_els, _el("dialog", "確認", (0.10, 0.30, 0.80, 0.40))], ts=100.0)
    assert v_dialog.dialog is not None
    assert p._unlabeled_card_receipt_layout(v_dialog) is None

    v_danger = p.View([*base_els, _el("text", "ジュエル購入", (0.20, 0.20, 0.40, 0.04))], ts=100.0)
    assert p.inspect_produce_screen(v_danger, guard=guard).kind == "danger"

    # 5. Missing centered card tile, missing effects, or missing HUD/NEW cues must NOT promote.
    v_no_tile = p.View([e for e in base_els if e.kind != "tile"], ts=100.0)
    assert p._unlabeled_card_receipt_layout(v_no_tile) is None
    assert p.inspect_produce_screen(v_no_tile, guard=guard).kind != "popup_reward"

    v_no_effects = p.View([e for e in base_els if e.centre[1] < 0.70], ts=100.0)
    assert p._unlabeled_card_receipt_layout(v_no_effects) is None
    assert p.inspect_produce_screen(v_no_effects, guard=guard).kind != "popup_reward"

    v_no_hud_or_new = p.View(
        [e for e in base_els if e.box[1] > 0.15 and e.text != "NEW"],
        ts=100.0,
    )
    assert p._unlabeled_card_receipt_layout(v_no_hud_or_new) is None
    assert p.inspect_produce_screen(v_no_hud_or_new, guard=guard).kind != "popup_reward"


def _paused39_upgrade_receipt_payload() -> dict:
    """Exact scene payload from Speedrun Idol #6 W17 相談 `pay_upgrade` receipt (`paused39`)."""
    return {
        "ms": 672,
        "size": [540, 960],
        "misses": 21,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "相談", "score": 1.0, "fill": [166, 166, 166], "state": "dim"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基準 950", "score": 0.963, "fill": [166, 166, 166], "state": "dim"},
            {"kind": "button", "box": [0.0685, 0.2625, 0.2056, 0.0375], "text": "カスタマイズ確認", "score": 0.926, "fill": [166, 166, 166], "state": "dim"},
            {"kind": "icon", "box": [0.8, 0.4083, 0.1074, 0.0948], "text": "110", "score": 1.0},
            {"kind": "button", "box": [0.1019, 0.5281, 0.1537, 0.0865], "text": "Bst", "score": 0.6, "fill": [131, 165, 164], "state": "dim"},
            {"kind": "button", "box": [0.0815, 0.6271, 0.1926, 0.025], "text": "P 75 52", "score": 0.903, "fill": [145, 144, 115], "state": "dim"},
            {"kind": "icon", "box": [0.4, 0.551, 0.2, 0.0958], "text": "私がスター+", "score": 0.992, "badge": True},
            {"kind": "button", "box": [0.7259, 0.6271, 0.1926, 0.025], "text": "75", "score": 0.999, "fill": [187, 179, 101], "state": "dim"},
            {"kind": "button", "box": [0.1296, 0.6813, 0.7407, 0.0375], "text": "持っているスキルカードの強化や削除ができます。", "score": 0.999, "fill": [163, 163, 163], "state": "dim"},
            {"kind": "text", "box": [0.4481, 0.0406, 0.1519, 0.0281], "text": "14/30", "score": 0.993},
            {"kind": "text", "box": [0.5074, 0.0729, 0.1019, 0.0302], "text": "410", "score": 0.998},
            {"kind": "text", "box": [0.287, 0.1385, 0.3796, 0.024], "text": "星屑センセーション+", "score": 0.983},
            {"kind": "text", "box": [0.3352, 0.1719, 0.1889, 0.0281], "text": "やる気消費3", "score": 0.986},
            {"kind": "text", "box": [0.3963, 0.201, 0.1444, 0.0219], "text": "好印象+7", "score": 0.997},
            {"kind": "text", "box": [0.3481, 0.226, 0.4315, 0.0208], "text": "スキルカード使用数追加+1", "score": 0.868},
            {"kind": "text", "box": [0.3111, 0.249, 0.3093, 0.024], "text": "スキルカードを引く", "score": 0.993},
            {"kind": "text", "box": [0.3519, 0.274, 0.3796, 0.024], "text": "好印象が10以上の場合、", "score": 0.961},
            {"kind": "text", "box": [0.7981, 0.275, 0.1056, 0.025], "text": "好印象", "score": 0.997},
            {"kind": "text", "box": [0.2815, 0.301, 0.3963, 0.0229], "text": "增加量增加+50%（5夕一ン）", "score": 0.854},
            {"kind": "text", "box": [0.2889, 0.3292, 0.3296, 0.0177], "text": "重複不可レッスン中1回", "score": 0.993},
            {"kind": "text", "box": [0.1407, 0.4688, 0.0759, 0.0187], "text": "SALE", "score": 0.992},
            {"kind": "text", "box": [0.0963, 0.4865, 0.0241, 0.0156], "text": "P", "score": 0.918},
            {"kind": "text", "box": [0.1259, 0.4865, 0.0574, 0.0156], "text": "100", "score": 0.991},
            {"kind": "text", "box": [0.463, 0.5531, 0.0741, 0.024], "text": "ma", "score": 0.968},
            {"kind": "text", "box": [0.6037, 0.5917, 0.0352, 0.0167], "text": "1", "score": 0.967},
            {"kind": "text", "box": [0.137, 0.6135, 0.0796, 0.0187], "text": "SALE", "score": 0.991},
            {"kind": "text", "box": [0.1611, 0.7594, 0.4519, 0.024], "text": "私がスターを強化しました", "score": 0.984},
            {"kind": "badge", "box": [0.6296, 0.5604, 0.0167, 0.0115], "score": 1.0},
            {"kind": "tile", "box": [0.0667, 0.1385, 0.2037, 0.1146], "detected": 0.984, "class": "card", "text": "星屑センセーション", "ref": {"kind": "card", "id": 261}, "score": 0.96},
            {"kind": "tile", "box": [0.3407, 0.4177, 0.3185, 0.201], "detected": 0.984, "class": "card"},
            {"kind": "tile", "box": [0.7333, 0.376, 0.1778, 0.1], "detected": 0.982, "class": "card", "text": "ラブリーウインク", "ref": {"kind": "card", "id": 131}, "score": 0.657},
            {"kind": "tile", "box": [0.0907, 0.376, 0.1759, 0.1], "detected": 0.978, "class": "card", "text": "200％スマイル", "ref": {"kind": "card", "id": 235}, "score": 0.689},
            {"kind": "tile", "box": [0.737, 0.5208, 0.1741, 0.099], "detected": 0.977, "class": "drink", "text": "ミックススムージー", "ref": {"kind": "drink", "id": 8}, "score": 0.68},
            {"kind": "tile", "box": [0.0907, 0.5219, 0.1722, 0.0979], "detected": 0.935, "class": "drink", "text": "ブーストエキス", "ref": {"kind": "drink", "id": 11}, "score": 0.839},
        ],
        "ocr_ms": 437,
        "by": "remote",
        "ts": 1798670148.9547343,
    }


def test_wave73n_dimmed_consult_backdrop_button_upgrade_receipt_replay(tmp_path):
    """Wave 73N: dimmed `button(text='カスタマイズ確認', state='dim')` on a `相談` upgrade
    receipt overlay must not trip `_is_blocked_reward_view()`, allowing `dismiss_popup`
    with `upgrade_receipt` and `ProduceGuard == 'allow'` across `campaign_state.restore()`.
    """
    import asyncio
    from gk.agent import campaign_state

    run_id = "20261230-222022-初-legend-秦谷美鈴_ENDLESS_DANCE_"
    pay_ts = 1798670114.22
    st_src = p.ProduceState(
        run_id,
        scenario="初",
        difficulty="legend",
        idol="秦谷美鈴【ENDLESS DANCE】",
        week=17,
        stamina=14,
        max_stamina=30,
        p_points=410,
        stats={"vo": 1476, "da": 1150, "vi": 1561},
        deck=["星屑センセーション+", "私がスター+", "幸せのおまじない"],
        dry_run=False,
        status="stopped",
        updated_at=pay_ts + 5.5,
        history=[
            {
                "ts": pay_ts,
                "step": 143,
                "screen": "upgrade_pick",
                "week": 17,
                "stamina": 14,
                "max_stamina": 30,
                "p_points": 510,
                "stats": {"vo": 1476, "da": 1150, "vi": 1561},
                "recommendation": {"upgrade": "私がスター", "action": "pay_upgrade", "price": 100},
                "planned_tap": {"label": "強化", "point": [0.69815, 0.90625], "reason": "pay_upgrade 私がスター (100 P)"},
            },
            {
                "ts": pay_ts + 1.4,
                "step": 144,
                "screen": "upgrade_pick",
                "week": 17,
                "stamina": 14,
                "max_stamina": 30,
                "p_points": 410,
                "stats": {"vo": 1476, "da": 1150, "vi": 1561},
                "recommendation": {"action": "wait_upgrade", "target": None},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(tmp_path, st_src)

    restored = p.ProduceState("wave73n-replay", dry_run=False)
    campaign_state.restore(tmp_path, restored, expected_id=run_id)
    v = p.View.parse(_paused39_upgrade_receipt_payload())
    assert p._is_dimmed_consult_announcement_backdrop(v) is True
    assert p._is_blocked_reward_view(v) is False

    guard = p.ProduceGuard()
    rep = p.scout_scene(v, state=restored, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"].get("upgrade_receipt") == "私がスター"
    assert "earned_upgrade" not in rep["recommendation"]
    assert restored.deck == ["星屑センセーション+", "私がスター+", "幸せのおまじない"]
    tap = rep["planned_tap"]
    assert tap is not None
    assert tap["label"] == "私がスターを強化しました"
    assert p._anchored_tap(v, tap) is True
    assert guard.check_tap(v, tap["label"])["decision"] == "allow"

    # Also verify `_scout_live_scene` path with a dummy run reader.
    class _FakeRun:
        async def frame(self):
            return b""

    restored_live = p.ProduceState("wave73n-replay-live")
    campaign_state.restore(tmp_path, restored_live, expected_id=run_id)
    rep_live = asyncio.run(p._scout_live_scene(_FakeRun(), v, restored_live, deals=0, guard=guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["planned_tap"] is not None
    assert rep_live["planned_tap"]["label"] == "私がスターを強化しました"
    assert guard.check_tap(v, rep_live["planned_tap"]["label"])["decision"] == "allow"

    # Dimmed `button(text="Pポイントと交換するものを選んでください", state="dim")` is also allowed.
    v_dim_prompt_btn = p.View(
        [
            *v.elements,
            _el("button", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024), "dim"),
        ],
        ts=v.ts + 1.0,
    )
    assert p._is_blocked_reward_view(v_dim_prompt_btn) is False


def test_wave73n_dimmed_consult_backdrop_fail_closed_negatives():
    """Wave 73N negative tests: non-dim buttons, real dialogs, missing announcement, active 相談,
    and unrelated dimmed blocked controls must remain strictly fail-closed.
    """
    base = p.View.parse(_paused39_upgrade_receipt_payload())
    guard = p.ProduceGuard()

    # 1. Active (secondary) `カスタマイズ確認` button must stay blocked.
    v_sec = deepcopy(base)
    v_sec.find("カスタマイズ確認").state = "secondary"
    assert p._is_blocked_reward_view(v_sec) is True
    assert p.scout_scene(v_sec, p.ProduceState("neg-sec"), guard=guard)["planned_tap"] is None

    # 2. Primary `カスタマイズ確認` button must stay blocked.
    v_pri = deepcopy(base)
    v_pri.find("カスタマイズ確認").state = "primary"
    assert p._is_dimmed_consult_announcement_backdrop(v_pri) is False
    assert p._is_blocked_reward_view(v_pri) is True
    assert p.scout_scene(v_pri, p.ProduceState("neg-pri"), guard=guard)["planned_tap"] is None

    # 3. Real `dialog` with `カスタマイズ確認` must stay blocked.
    v_dlg = p.View(
        [*base.elements, _el("dialog", "カスタマイズ確認", (0.05, 0.30, 0.90, 0.45))],
        ts=base.ts + 1.0,
    )
    assert v_dlg.dialog is not None
    assert p._is_dimmed_consult_announcement_backdrop(v_dlg) is False
    assert p._is_blocked_reward_view(v_dlg) is True
    assert p.scout_scene(v_dlg, p.ProduceState("neg-dlg"), guard=guard)["planned_tap"] is None

    # 4. Non-dim `Pポイントと交換するものを選んでください` button must stay blocked.
    v_prompt_sec = p.View(
        [*base.elements, _el("button", "Pポイントと交換するものを選んでください", (0.1685, 0.2292, 0.663, 0.024), "secondary")],
        ts=base.ts + 1.0,
    )
    assert p._is_blocked_reward_view(v_prompt_sec) is True
    assert p.scout_scene(v_prompt_sec, p.ProduceState("neg-prompt-sec"), guard=guard)["planned_tap"] is None

    # 5. Active (non-dim) `相談` header button must stay blocked even if `カスタマイズ確認` is dim.
    v_active_consult = deepcopy(base)
    v_active_consult.find("相談").state = "secondary"
    assert p._is_dimmed_consult_announcement_backdrop(v_active_consult) is False
    assert p._is_blocked_reward_view(v_active_consult) is True

    # 6. Missing card-action announcement must stay blocked.
    v_no_announce = p.View([e for e in base.elements if "強化しました" not in e.text], ts=base.ts + 1.0)
    assert p._is_dimmed_consult_announcement_backdrop(v_no_announce) is False
    assert p._is_blocked_reward_view(v_no_announce) is True

    # 7. Unrelated dimmed blocked controls (`決定`, `ジュエル購入`) must stay blocked.
    for blocked_label in ("決定", "キャンセル", "ジュエル購入"):
        v_blocked = p.View(
            [*base.elements, _el("button", blocked_label, (0.35, 0.85, 0.30, 0.06), "dim")],
            ts=base.ts + 1.0,
        )
        assert p._is_blocked_reward_view(v_blocked) is True, f"must block {blocked_label}"
        assert p.scout_scene(v_blocked, p.ProduceState(f"neg-{blocked_label}"), guard=guard)["planned_tap"] is None


def _wave76w_paused16_consult_card_popup_payload(ts: float = 1798780113.9723773) -> dict:
    """Exact W17 `相談` post-purchase skill-card reveal (`冒険心+`, `/tmp/live_paused16_scene.json`)."""
    return {
        "ms": 530,
        "size": [540, 960],
        "misses": 26,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "相談", "score": 1.0, "fill": [205, 205, 205], "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基准 950", "score": 0.888, "fill": [205, 205, 205], "state": "secondary"},
            {"kind": "button", "box": [0.0833, 0.6271, 0.1907, 0.026], "text": "75 52", "score": 0.962, "fill": [179, 177, 103], "state": "dim"},
            {"kind": "button", "box": [0.7259, 0.626, 0.1944, 0.0281], "text": "75", "score": 0.998, "fill": [229, 204, 122], "state": "secondary"},
            {"kind": "button", "box": [0.1056, 0.6594, 0.7889, 0.0448], "text": "+ 冒険心+", "score": 0.705, "fill": [254, 213, 57], "state": "primary"},
            {"kind": "button", "box": [0.7907, 0.8167, 0.2093, 0.0625], "text": "终了", "score": 0.791, "fill": [244, 244, 245], "state": "secondary"},
            {"kind": "button", "box": [0.8519, 0.9167, 0.1111, 0.0625], "text": "三", "score": 0.518, "fill": [87, 76, 57], "state": "dim"},
            {"kind": "text", "box": [0.4481, 0.0396, 0.1519, 0.0292], "text": "35/36", "score": 0.995},
            {"kind": "text", "box": [0.5111, 0.0719, 0.0981, 0.0312], "text": "595", "score": 0.999},
            {"kind": "text", "box": [0.2852, 0.1365, 0.1519, 0.0281], "text": "冒険心+", "score": 0.936},
            {"kind": "text", "box": [0.4111, 0.174, 0.1574, 0.025], "text": "好印象+7", "score": 0.98},
            {"kind": "text", "box": [0.3611, 0.2031, 0.4741, 0.024], "text": "スキルカード使用数追加+1", "score": 0.974},
            {"kind": "text", "box": [0.3167, 0.2313, 0.3389, 0.024], "text": "スキルカードを引く", "score": 0.998},
            {"kind": "text", "box": [0.0741, 0.2667, 0.1926, 0.024], "text": "カスタマイズ確認", "score": 0.975},
            {"kind": "text", "box": [0.3463, 0.2604, 0.4778, 0.0208], "text": "眠気を山札のランダムな位置に", "score": 1.0},
            {"kind": "text", "box": [0.2815, 0.2865, 0.0852, 0.026], "text": "生成", "score": 0.999},
            {"kind": "text", "box": [0.287, 0.3177, 0.3667, 0.0208], "text": "重複不可レッスン中1回", "score": 0.999},
            {"kind": "text", "box": [0.1407, 0.4688, 0.0741, 0.0177], "text": "SALE", "score": 0.99},
            {"kind": "text", "box": [0.0981, 0.4875, 0.0222, 0.0135], "text": "P", "score": 0.897},
            {"kind": "text", "box": [0.1259, 0.4865, 0.0574, 0.0156], "text": "100", "score": 0.993},
            {"kind": "text", "box": [0.137, 0.6135, 0.0796, 0.0187], "text": "SALE", "score": 0.992},
            {"kind": "text", "box": [0.437, 0.6198, 0.1259, 0.0219], "text": "冒険心+", "score": 0.907},
            {"kind": "text", "box": [0.2463, 0.7135, 0.1556, 0.025], "text": "好印象+7", "score": 0.995},
            {"kind": "text", "box": [0.1926, 0.7438, 0.4722, 0.0208], "text": "スキルカード使用数追加+1", "score": 0.992},
            {"kind": "text", "box": [0.1463, 0.7708, 0.3426, 0.024], "text": "スキルカードを引く", "score": 0.998},
            {"kind": "text", "box": [0.1426, 0.7958, 0.65, 0.0281], "text": "眠気を山札のランダムな位置に生成", "score": 0.983},
            {"kind": "text", "box": [0.1204, 0.8292, 0.3648, 0.0208], "text": "重複不可レッスン中1回", "score": 0.998},
            {"kind": "badge", "box": [0.2296, 0.1854, 0.0204, 0.0115], "score": 1.0},
            {"kind": "tile", "box": [0.0667, 0.1385, 0.2037, 0.1146], "detected": 0.984, "class": "card", "text": "冒険心", "ref": {"kind": "card", "id": 181}, "score": 0.966},
            {"kind": "tile", "box": [0.0907, 0.376, 0.1759, 0.1], "detected": 0.981, "class": "card", "text": "200％スマイル", "ref": {"kind": "card", "id": 235}, "score": 0.832},
            {"kind": "tile", "box": [0.3463, 0.4229, 0.3093, 0.1938], "detected": 0.98, "class": "card", "text": "冒険心", "ref": {"kind": "card", "id": 181}, "score": 0.745},
            {"kind": "tile", "box": [0.7333, 0.376, 0.1778, 0.099], "detected": 0.978, "class": "card", "text": "冒険心", "ref": {"kind": "card", "id": 181}, "score": 0.719},
            {"kind": "tile", "box": [0.7333, 0.5208, 0.1778, 0.099], "detected": 0.96, "class": "drink", "text": "センブリソーダ", "ref": {"kind": "drink", "id": 13}, "score": 0.721},
        ],
        "ocr_ms": 423,
        "by": "remote",
        "ts": ts,
    }


def _wave76w_confirm_history() -> list[dict]:
    return [
        {
            "ts": 1798780075.3503785,
            "step": 269,
            "screen": "consult",
            "week": 17,
            "stamina": 35,
            "max_stamina": 36,
            "p_points": 705,
            "stats": {"vo": 965, "da": 1484, "vi": 2451},
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_exchange",
                    "item_kind": "buy_card",
                    "target": "冒険心+",
                    "slot": [8, 4],
                    "price": 110,
                },
                "options": [],
            },
            "planned_tap": {
                "label": "交换",
                "point": [0.69815, 0.90625],
                "reason": "confirm 相談 P-point exchange (冒険心+)",
            },
        },
        {
            "ts": 1798780077.1409237,
            "step": 270,
            "screen": "consult",
            "week": 17,
            "stamina": 35,
            "max_stamina": 36,
            "p_points": 595,
            "stats": {"vo": 965, "da": 1484, "vi": 2451},
            "dry_run": False,
            "recommendation": {
                "action": "wait_shop_transition",
                "reason": "awaiting 相談 purchase reveal",
            },
            "planned_tap": None,
        },
    ]


def test_wave76w_consult_card_popup_dismiss_and_resume(tmp_path, monkeypatch):
    """Wave 76W: W17 `相談` post-purchase skill-card reveal (`冒険心+`, `button '+ 冒険心+'`)
    classified by Rust as `popup_reward (card_popup)` must promote to `consult (card_receipt)`,
    dismiss cleanly in-session AND via `resume_campaign` with both `ProduceGuard` and
    `AccountGuard` (enforce) allowing, and never duplicate the card or tap a lingering frame.
    """
    from gk.agent import account_guard
    from gk.agent.handlers.base import HandlerContext, empty_report
    from gk.agent.handlers.popup_reward import PopupRewardHandler

    guard = p.ProduceGuard()
    v1 = p._as_view(_wave76w_paused16_consult_card_popup_payload())
    v2 = p._as_view(_wave76w_paused16_consult_card_popup_payload(ts=v1.ts + 1.0))

    # 1. `inspect_produce_screen` promotes consult `card_popup` overlay to `consult (card_receipt)`.
    info = p.inspect_produce_screen(v1, guard=guard)
    assert info.kind == "consult"
    assert info.cues == ("相談", "card_receipt")
    assert info.acquired_card is None
    assert info.danger.in_consult_shop and not info.danger.dangerous

    # 2. In-session replay (step 269 confirm_exchange -> step 270 wait_shop_transition -> step 271 popup).
    st_live = p.ProduceState(
        run_id="wave76w-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        week=17,
        stamina=35,
        max_stamina=36,
        p_points=595,
        stats={"vo": 965, "da": 1484, "vi": 2451},
        deck=["笑顔の基本+", "開花+", "冒険心+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        items=["夢へのライフログ+"],
        history=_wave76w_confirm_history(),
    )
    rep_live = asyncio.run(p._scout_live_scene(SimpleNamespace(), v1, st_live, 4, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "冒険心+",
    }
    tap = rep_live["planned_tap"]
    assert tap is not None and tap["label"] == "+ 冒険心+"
    assert tap["point"] == pytest.approx([0.50005, 0.6818], abs=1e-4)
    assert p._anchored_tap(v1, tap) is True
    assert st_live.deck.count("冒険心+") == 1

    # Both ProduceGuard and AccountGuard approve the planned dismissal tap.
    tap_el = v1.find("+ 冒険心+", kinds=("button",))
    assert tap_el is not None
    assert guard.check_tap(v1, tap_el.text, tap["reason"])["decision"] == "allow"
    cap = account_guard.capability_for(rep_live, st_live)
    lease = account_guard.lease_for(st_live, rep_live["screen"])
    assert cap == {"kind": "advance_reward"} and lease == "in_produce"
    ag = account_guard.authorize(v1, tap_el, list(tap_el.centre), None, cap, lease)
    assert ag["allowed"] is True, ag

    # Lingering frame after tapping `+ 冒険心+` waits without double-tapping.
    st_live.history.append({
        "ts": v1.ts,
        "step": 271,
        "week": 17,
        "screen": "popup_reward",
        "dry_run": False,
        "recommendation": rep_live["recommendation"],
        "planned_tap": tap,
    })
    rep_linger = asyncio.run(p._scout_live_scene(SimpleNamespace(), v2, st_live, 4, guard))
    assert rep_linger["planned_tap"] is None
    assert rep_linger["recommendation"]["action"] == "wait_shop"

    # 3. Direct `PopupRewardHandler` call with `popup_reward (card_popup)` info also resolves cleanly,
    #    and `_is_buy_card_receipt` skips `wait_shop_transition` without double-granting.
    popup_info = p.ScreenInfo(
        kind="popup_reward",
        danger=info.danger,
        cues=("card_popup",),
        summary="reward popup (card_popup)",
        acquired_card="冒険心+",
    )
    st_handler = deepcopy(st_live)
    st_handler.history = _wave76w_confirm_history()
    rep_handler = PopupRewardHandler().plan(
        v1, popup_info, st_handler, empty_report(popup_info), HandlerContext(persist=True, deals=4, guard=guard)
    )
    assert rep_handler["screen"] == "popup_reward"
    assert rep_handler["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "冒険心+",
    }
    assert rep_handler["planned_tap"]["label"] == "+ 冒険心+"
    assert st_handler.deck.count("冒険心+") == 1

    # Even without consult backdrop, `_is_buy_card_receipt` skips step 270 `wait_shop_transition`.
    v_non_consult = p.View(
        [
            _el("button", "審査基準 950", (0.7333, 0.0187, 0.2222, 0.0917), "secondary"),
            _el("button", "+ 冒険心+", (0.1056, 0.6594, 0.7889, 0.0448), "primary"),
            _el("text", "冒険心+", (0.437, 0.6198, 0.1259, 0.0219)),
            _el("text", "好印象+7", (0.2463, 0.7135, 0.1556, 0.025)),
            _el("text", "スキルカード使用数追加+1", (0.1926, 0.7438, 0.4722, 0.0208)),
            _el("text", "重複不可レッスン中1回", (0.1204, 0.8292, 0.3648, 0.0208)),
            p.El("tile", (0.3463, 0.4229, 0.3093, 0.1938), "冒険心", "", False, "card"),
        ],
        ts=v1.ts,
    )
    non_consult_info = p.inspect_produce_screen(v_non_consult, guard=guard)
    assert non_consult_info.kind == "popup_reward" and "card_popup" in non_consult_info.cues
    st_non_consult = deepcopy(st_handler)
    rep_non_consult = p.scout_scene(v_non_consult, st_non_consult, guard=guard)
    assert rep_non_consult["recommendation"].get("receipt_only") is True
    assert st_non_consult.deck.count("冒険心+") == 1

    # 4. Self-contained `produce_play` `resume_campaign` replay (`dry_run=1` & `dry_run=0` with AccountGuard enforce).
    syn_root = tmp_path / "wave76w_resume"
    syn_id = "20270101-043601-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=17,
        stamina=35,
        max_stamina=36,
        p_points=595,
        stats={"vo": 965, "da": 1484, "vi": 2451},
        deck=["笑顔の基本+", "開花+", "冒険心+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        items=["夢へのライフログ+"],
        history=[
            *_wave76w_confirm_history(),
            {
                "ts": 1798780088.3435385,
                "step": 274,
                "screen": "popup_reward",
                "week": 17,
                "stamina": 35,
                "max_stamina": 36,
                "p_points": 595,
                "stats": {"vo": 965, "da": 1484, "vi": 2451},
                "dry_run": False,
                "recommendation": {"action": "dismiss_popup", "cues": ["card_popup"], "acquired_card": "冒険心+"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(syn_root, saved)
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "enforce")

    r_dry = FakeProduceRun(
        [v1, v2],
        args={
            "dry_run": "1",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": syn_id,
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v1, v2],
        args={
            "dry_run": "0",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": syn_id,
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert out.startswith("reached max_steps"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "+ 冒険心+"
    assert r_live.taps[0][2] == pytest.approx((0.50005, 0.6818), abs=1e-4)
    new_logs = [f for f in p.runs_dir(syn_root).glob("*.json") if f.stem != syn_id]
    assert len(new_logs) == 1
    new_rec = json.loads(new_logs[0].read_text())
    assert new_rec["deck"].count("冒険心+") == 1
    assert new_rec["guard_audit"][-1]["decision"] == "allow"
    assert new_rec["guard_audit"][-1]["account_guard"]["allowed"] is True
    assert new_rec["guard_audit"][-1]["account_guard"]["mode"] == "enforce"


def test_wave76w_consult_card_popup_fail_closed_negatives(tmp_path):
    """Wave 76W negative tests: unverified shop screens, real modals, purchase/confirm/delete/
    follow/jewel controls, passive announcements, and non-`相談` popups must stay fail-closed.
    """
    guard = p.ProduceGuard()
    base = p._as_view(_wave76w_paused16_consult_card_popup_payload())

    def _verified_state() -> p.ProduceState:
        return p.ProduceState(
            run_id="wave76w-neg",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            status="stopped",
            week=17,
            stamina=35,
            max_stamina=36,
            p_points=595,
            stats={"vo": 965, "da": 1484, "vi": 2451},
            deck=["笑顔の基本+", "開花+", "冒険心+"],
            drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
            items=["夢へのライフログ+"],
            history=_wave76w_confirm_history(),
        )

    # 1. Unverified shop screen (no prior confirm_exchange, wrong target, missing deck card, or stale ts).
    st_no_hist = _verified_state()
    st_no_hist.history = []
    rep_no_hist = p.scout_scene(base, st_no_hist, guard=guard)
    assert rep_no_hist["planned_tap"] is None and rep_no_hist["recommendation"]["action"] == "wait_shop"

    st_wrong_card = _verified_state()
    st_wrong_card.history[0]["recommendation"]["best"]["target"] = "リスタート+"
    assert p.scout_scene(base, st_wrong_card, guard=guard)["planned_tap"] is None

    st_missing_deck = _verified_state()
    st_missing_deck.deck = ["笑顔の基本+", "開花+"]
    assert p.scout_scene(base, st_missing_deck, guard=guard)["planned_tap"] is None

    v_stale = p._as_view(_wave76w_paused16_consult_card_popup_payload(ts=1798780075.0))
    assert p.scout_scene(v_stale, _verified_state(), guard=guard)["planned_tap"] is None

    # Unverified `resume_campaign` must fail closed before entering the loop.
    unverified_root = tmp_path / "wave76w_unverified_resume"
    unverified_id = "20270101-043602-初-legend-葛城リーリヤ_白線_"
    st_unverified = _verified_state()
    st_unverified.run_id = unverified_id
    st_unverified.history = []
    p.save_run(unverified_root, st_unverified)
    v_later = p._as_view(_wave76w_paused16_consult_card_popup_payload(ts=base.ts + 1.0))
    r_unverified = FakeProduceRun(
        [base, v_later],
        args={
            "dry_run": "0",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": unverified_id,
            "max_steps": "1",
        },
        data_dir=unverified_root,
    )
    res_unverified = asyncio.run(p.produce_play(r_unverified))
    assert res_unverified.startswith("stopped safely:"), res_unverified
    assert r_unverified.taps == []

    # 2. Real modals, jewel/purchase/confirm/delete/follow controls, and active shop buttons stay blocked.
    for extra_el in (
        _el("dialog", "確認", (0.10, 0.25, 0.80, 0.50)),
        _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),
        _el("text", "Pポイントを使用して交換しますか？", (0.15, 0.32, 0.70, 0.04)),
        _el("button", "交換する", (0.35, 0.83, 0.30, 0.05), "secondary"),
        _el("button", "強化", (0.10, 0.74, 0.38, 0.05), "secondary"),
        _el("button", "削除", (0.52, 0.74, 0.38, 0.05), "secondary"),
        _el("button", "決定", (0.55, 0.84, 0.35, 0.05), "primary"),
        _el("button", "キャンセル", (0.10, 0.84, 0.35, 0.05), "secondary"),
        _el("button", "購入する", (0.55, 0.84, 0.35, 0.05), "primary"),
        _el("button", "フォローする", (0.55, 0.84, 0.35, 0.05), "primary"),
        _el("text", "ジュエル購入", (0.20, 0.20, 0.40, 0.04)),
    ):
        v_bad = p.View([*base.elements, extra_el], ts=base.ts)
        assert p._consult_card_receipt_layout(v_bad) is None, extra_el
        rep_bad = p.scout_scene(v_bad, _verified_state(), guard=guard)
        assert rep_bad["planned_tap"] is None, (extra_el, rep_bad)

    # 3. Card-action announcement (`を強化しました` / `を獲得しました`) stays `popup_reward`, not `consult`.
    v_announce = p.View(
        [*base.elements, _el("text", "冒険心+を強化しました", (0.18, 0.76, 0.45, 0.025))],
        ts=base.ts,
    )
    assert p.inspect_produce_screen(v_announce, guard=guard).kind == "popup_reward"

    # 4. Non-`相談` `card_popup` (`活動支給`) stays `popup_reward`, never promoted to `consult`.
    v_non_consult = p.View(
        [
            _el("button", "活動支給", e.box, e.state) if e.text == "相談" else e
            for e in base.elements
        ],
        ts=base.ts,
    )
    assert p.inspect_produce_screen(v_non_consult, guard=guard).kind == "popup_reward"

def _wave76x_paused17_consult_card_receipt_payload(ts: float = 1798781224.098337) -> dict:
    """Inlined `/tmp/live_paused17_scene.json` (`20270101-052548` W17 `相談` `リスタート+` reveal)."""
    return {
        "ms": 497,
        "size": [540, 960],
        "misses": 24,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0187, 0.2222, 0.0917], "text": "相談", "score": 1.0, "fill": [205, 205, 205], "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0187, 0.2222, 0.0917], "text": "審查基準 950", "score": 0.873, "fill": [205, 205, 205], "state": "secondary"},
            {"kind": "button", "box": [0.0833, 0.6271, 0.1907, 0.026], "text": "52", "score": 0.999, "fill": [178, 177, 104], "state": "dim"},
            {"kind": "button", "box": [0.7259, 0.6271, 0.1926, 0.026], "text": "P", "score": 0.893, "fill": [211, 210, 204], "state": "secondary"},
            {"kind": "text", "box": [0.2407, 0.7115, 0.1333, 0.0302], "text": "元気+2", "score": 0.983},
            {"kind": "text", "box": [0.2407, 0.7385, 0.163, 0.0292], "text": "好印象+4", "score": 0.995},
            {"kind": "text", "box": [0.3796, 0.6656, 0.2519, 0.0312], "text": "リスタート+", "score": 0.997},
            {"kind": "button", "box": [0.0259, 0.8313, 0.2537, 0.0312], "text": "リフレッシュ", "score": 0.994, "fill": [205, 205, 205], "state": "secondary"},
            {"kind": "button", "box": [0.3333, 0.8167, 0.3333, 0.0625], "text": "交換する", "score": 1.0, "fill": [205, 91, 60], "state": "dim"},
            {"kind": "button", "box": [0.7852, 0.8167, 0.2148, 0.0625], "text": "終了", "score": 0.997, "fill": [188, 190, 198], "state": "dim"},
            {"kind": "text", "box": [0.4444, 0.0375, 0.1593, 0.0323], "text": "35/36", "score": 0.992},
            {"kind": "text", "box": [0.5074, 0.0698, 0.1056, 0.0344], "text": "385", "score": 0.998},
            {"kind": "text", "box": [0.2815, 0.1333, 0.237, 0.0333], "text": "リスタート+", "score": 0.987},
            {"kind": "text", "box": [0.213, 0.1458, 0.037, 0.0187], "text": "2", "score": 0.996, "badge": True},
            {"kind": "text", "box": [0.4093, 0.1719, 0.1315, 0.0302], "text": "元気+2", "score": 0.993},
            {"kind": "text", "box": [0.413, 0.201, 0.1611, 0.0281], "text": "好印象+4", "score": 0.996},
            {"kind": "text", "box": [0.0741, 0.2667, 0.1944, 0.024], "text": "カスタマイズ確認", "score": 0.986},
            {"kind": "text", "box": [0.137, 0.4667, 0.0815, 0.0219], "text": "SALE", "score": 0.988},
            {"kind": "text", "box": [0.1222, 0.4844, 0.0648, 0.0198], "text": "100", "score": 0.991},
            {"kind": "text", "box": [0.8074, 0.4844, 0.063, 0.0198], "text": "110", "score": 0.998},
            {"kind": "text", "box": [0.1333, 0.6125, 0.0852, 0.0219], "text": "SALE", "score": 0.989},
            {"kind": "text", "box": [0.413, 0.6042, 0.1759, 0.0271], "text": "リスタート+", "score": 0.975},
            {"kind": "text", "box": [0.8056, 0.626, 0.0593, 0.026], "text": "75", "score": 0.994},
            {"kind": "text", "box": [0.0907, 0.8042, 0.1296, 0.026], "text": "あと1回", "score": 0.994},
            {"kind": "badge", "box": [0.2296, 0.1854, 0.0204, 0.0115], "score": 1.0},
            {"kind": "tile", "box": [0.0667, 0.1385, 0.2037, 0.1146], "detected": 0.985, "class": "card", "text": "リスタート", "ref": {"kind": "card", "id": 77}, "score": 0.979},
            {"kind": "tile", "box": [0.0907, 0.376, 0.1759, 0.1], "detected": 0.984, "class": "card", "text": "200％スマイル", "ref": {"kind": "card", "id": 235}, "score": 0.7},
            {"kind": "tile", "box": [0.3667, 0.4375, 0.2685, 0.1688], "detected": 0.984, "class": "card", "text": "ルイボスティ一", "ref": {"kind": "drink", "id": 4}, "score": 0.555},
            {"kind": "tile", "box": [0.7333, 0.5219, 0.1778, 0.1], "detected": 0.982, "class": "drink", "text": "センブリソーダ", "ref": {"kind": "drink", "id": 13}, "score": 0.821},
            {"kind": "tile", "box": [0.7315, 0.376, 0.1815, 0.101], "detected": 0.98, "class": "card", "text": "ねぎらいコーヒー", "ref": {"kind": "item", "id": 112}, "score": 0.542},
            {"kind": "tile", "box": [0.0907, 0.5219, 0.1741, 0.099], "detected": 0.978, "class": "drink", "text": "パワフル漢方ドリンク", "ref": {"kind": "drink", "id": 12}, "score": 0.768},
            {"kind": "tile", "box": [0.3056, 0.3771, 0.1796, 0.1042], "detected": 0.638, "class": "card"},
        ],
        "ts": ts,
    }


def _wave76x_confirm_history() -> list[dict]:
    """Steps 13–14 of `20270101-052548-初-legend-葛城リーリヤ_白線_` (`confirm_exchange` + transition wait)."""
    return [
        {
            "ts": 1798781193.6739888,
            "step": 13,
            "screen": "consult",
            "week": 17,
            "stamina": 35,
            "max_stamina": 36,
            "p_points": 485,
            "stats": {"vo": 965, "da": 1484, "vi": 2451},
            "dry_run": False,
            "recommendation": {
                "best": {
                    "kind": "confirm_exchange",
                    "item_kind": "buy_card",
                    "target": "リスタート+",
                    "slot": [4, 4],
                    "price": 100,
                },
                "options": [],
            },
            "planned_tap": {
                "label": "交換",
                "point": [0.69815, 0.90625],
                "reason": "confirm 相談 P-point exchange (リスタート+)",
            },
        },
        {
            "ts": 1798781195.19055,
            "step": 14,
            "screen": "consult",
            "week": 17,
            "stamina": 35,
            "max_stamina": 36,
            "p_points": 385,
            "stats": {"vo": 965, "da": 1484, "vi": 2451},
            "dry_run": False,
            "recommendation": {
                "action": "wait_shop_transition",
                "reason": "awaiting 相談 purchase reveal",
            },
            "planned_tap": None,
        },
    ]


def test_wave76x_consult_card_receipt_cross_kind_tile_dismiss_and_resume(tmp_path, monkeypatch):
    """Wave 76X: centered `相談` `buy_card` reveal whose `class="card"` tile received a cross-kind
    template match (`ref={"kind": "drink", ...}` or `"item"`) must dismiss cleanly both in-session
    and on `resume_campaign`, approved by `ProduceGuard` + `AccountGuard`, without duplicate grant.
    """
    from types import SimpleNamespace
    from gk.agent import account_guard

    guard = p.ProduceGuard()
    v1 = p._as_view(_wave76x_paused17_consult_card_receipt_payload())
    v2 = p._as_view(_wave76x_paused17_consult_card_receipt_payload(ts=v1.ts + 1.0))

    # 1. Both unguided and expected-name layout checks ignore the cross-kind `drink` / `item` tile ref
    #    and resolve `リスタート+` from the card's nameplate, banner, and effect lines.
    matched_none = p._consult_card_receipt_layout(v1)
    assert matched_none is not None
    assert matched_none[0].text == "リスタート+" and matched_none[1] == "リスタート+"

    matched_exp = p._consult_card_receipt_layout(v1, expected_name="リスタート+")
    assert matched_exp is not None
    assert matched_exp[0].text == "リスタート+" and matched_exp[1] == "リスタート+"

    v_item_ref = deepcopy(v1)
    center_tile = next(t for t in v_item_ref.all("tile") if t.tile_class == "card" and t.box[2] >= 0.22)
    center_tile.text = "ねぎらいコーヒー"
    center_tile.ref = {"kind": "item", "id": 112}
    matched_item_ref = p._consult_card_receipt_layout(v_item_ref, expected_name="リスタート+")
    assert matched_item_ref is not None and matched_item_ref[1] == "リスタート+"

    # 2. In-session step 13 -> 14 -> 15 replay acknowledges receipt without duplicating the card.
    st_live = p.ProduceState(
        run_id="wave76x-live",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=17,
        stamina=35,
        max_stamina=36,
        p_points=385,
        stats={"vo": 965, "da": 1484, "vi": 2451},
        deck=["笑顔の基本+", "開花+", "冒険心+", "ふれあい+", "リスタート+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        items=["夢へのライフログ+"],
        history=_wave76x_confirm_history(),
    )
    rep_live = asyncio.run(p._scout_live_scene(SimpleNamespace(), v1, st_live, 4, guard))
    assert rep_live["screen"] == "popup_reward"
    assert rep_live["recommendation"] == {
        "action": "dismiss_popup",
        "receipt_only": True,
        "acquired_card": "リスタート+",
    }
    tap = rep_live["planned_tap"]
    assert tap is not None and tap["label"] == "リスタート+"
    assert tap["point"] == pytest.approx([0.50555, 0.6812], abs=1e-4)
    assert st_live.deck.count("リスタート+") == 1

    tap_el = matched_exp[0]
    assert guard.check_tap(v1, tap_el.text, tap["reason"])["decision"] == "allow"
    cap = account_guard.capability_for(rep_live, st_live)
    lease = account_guard.lease_for(st_live, rep_live["screen"])
    assert cap == {"kind": "advance_reward"} and lease == "in_produce"
    ag = account_guard.authorize(v1, tap_el, list(tap_el.centre), None, cap, lease)
    assert ag["allowed"] is True, ag

    # Lingering frame after dismissal waits safely without double-tapping or exiting.
    st_live.history.append({
        "ts": v1.ts,
        "step": 15,
        "week": 17,
        "screen": rep_live["screen"],
        "dry_run": False,
        "recommendation": rep_live["recommendation"],
        "planned_tap": tap,
    })
    rep_linger = asyncio.run(p._scout_live_scene(SimpleNamespace(), v2, st_live, 4, guard))
    assert rep_linger["planned_tap"] is None
    assert rep_linger["recommendation"]["action"] == "wait_shop"

    # 3. Self-contained `produce_play` `resume_campaign` replay (`dry_run=1` & `dry_run=0` with AccountGuard enforce).
    syn_root = tmp_path / "wave76x_resume"
    syn_id = "20270101-052548-初-legend-葛城リーリヤ_白線_"
    saved = p.ProduceState(
        run_id=syn_id,
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        week=17,
        stamina=35,
        max_stamina=36,
        p_points=385,
        stats={"vo": 965, "da": 1484, "vi": 2451},
        deck=["笑顔の基本+", "開花+", "冒険心+", "ふれあい+", "リスタート+"],
        drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
        items=["夢へのライフログ+"],
        history=[
            *_wave76x_confirm_history(),
            {
                "ts": 1798781201.4790506,
                "step": 18,
                "screen": "consult",
                "week": 17,
                "stamina": 35,
                "max_stamina": 36,
                "p_points": 385,
                "stats": {"vo": 965, "da": 1484, "vi": 2451},
                "dry_run": False,
                "recommendation": {"action": "wait_shop", "reason": "awaiting 相談 overlay or transition"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(syn_root, saved)
    monkeypatch.setenv("GK_ACCOUNT_GUARD", "enforce")

    r_dry = FakeProduceRun(
        [v1, v2],
        args={
            "dry_run": "1",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": syn_id,
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    assert asyncio.run(p.produce_play(r_dry)) == "dry_run: matching campaign checkpoint"
    assert r_dry.taps == []

    r_live = FakeProduceRun(
        [v1, v2],
        args={
            "dry_run": "0",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": syn_id,
            "max_steps": "1",
        },
        data_dir=syn_root,
    )
    out = asyncio.run(p.produce_play(r_live))
    assert out.startswith("reached max_steps"), out
    assert len(r_live.taps) == 1
    assert r_live.taps[0][0] == "リスタート+"
    assert r_live.taps[0][2] == pytest.approx((0.50555, 0.6812), abs=1e-4)
    new_logs = [f for f in p.runs_dir(syn_root).glob("*.json") if f.stem != syn_id]
    assert len(new_logs) == 1
    new_rec = json.loads(new_logs[0].read_text())
    assert new_rec["deck"].count("リスタート+") == 1
    assert new_rec["guard_audit"][-1]["decision"] == "allow"
    assert new_rec["guard_audit"][-1]["account_guard"]["allowed"] is True
    assert new_rec["guard_audit"][-1]["account_guard"]["mode"] == "enforce"


def test_wave76x_consult_card_receipt_cross_kind_fail_closed_negatives(tmp_path):
    """Wave 76X negative tests: unverified history/resume, same-kind wrong-card tiles,
    no-ref unrecognized tiles, conflicting nameplates, active shop controls, dialogs,
    and genuine drink overlays must remain strictly fail-closed.
    """
    guard = p.ProduceGuard()
    base = p._as_view(_wave76x_paused17_consult_card_receipt_payload())

    def _verified_state() -> p.ProduceState:
        return p.ProduceState(
            run_id="wave76x-neg",
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【白線】",
            plan="ロジック",
            dry_run=False,
            status="stopped",
            week=17,
            stamina=35,
            max_stamina=36,
            p_points=385,
            stats={"vo": 965, "da": 1484, "vi": 2451},
            deck=["笑顔の基本+", "開花+", "冒険心+", "ふれあい+", "リスタート+"],
            drinks=["厳選初星ティー", "ホットコーヒー", "ミックススムージー"],
            items=["夢へのライフログ+"],
            history=_wave76x_confirm_history(),
        )

    # 1. Unverified states (no history, wrong target, missing deck card, stale ts) must wait safely
    #    and NEVER fall through to tap `終了`.
    st_no_hist = _verified_state()
    st_no_hist.history = []
    rep_no_hist = p.scout_scene(base, st_no_hist, guard=guard)
    assert rep_no_hist["planned_tap"] is None
    assert rep_no_hist["recommendation"]["action"] == "wait_shop"

    st_wrong_target = _verified_state()
    st_wrong_target.history[0]["recommendation"]["best"]["target"] = "冒険心+"
    rep_wrong_target = p.scout_scene(base, st_wrong_target, guard=guard)
    assert rep_wrong_target["planned_tap"] is None
    assert rep_wrong_target["recommendation"]["action"] == "wait_shop"

    st_missing_deck = _verified_state()
    st_missing_deck.deck = ["笑顔の基本+", "開花+"]
    rep_missing_deck = p.scout_scene(base, st_missing_deck, guard=guard)
    assert rep_missing_deck["planned_tap"] is None
    assert rep_missing_deck["recommendation"]["action"] == "wait_shop"

    v_stale = p._as_view(_wave76x_paused17_consult_card_receipt_payload(ts=1798781190.0))
    rep_stale = p.scout_scene(v_stale, _verified_state(), guard=guard)
    assert rep_stale["planned_tap"] is None
    assert rep_stale["recommendation"]["action"] == "wait_shop"

    # Unverified `resume_campaign` must fail closed before entering the loop.
    unverified_root = tmp_path / "wave76x_unverified_resume"
    unverified_id = "20270101-052549-初-legend-葛城リーリヤ_白線_"
    st_unverified = _verified_state()
    st_unverified.run_id = unverified_id
    st_unverified.history = []
    p.save_run(unverified_root, st_unverified)
    v_later = p._as_view(_wave76x_paused17_consult_card_receipt_payload(ts=base.ts + 1.0))
    r_unverified = FakeProduceRun(
        [base, v_later],
        args={
            "dry_run": "0",
            "scenario": "初",
            "difficulty": "legend",
            "idol": "葛城リーリヤ【白線】",
            "resume_campaign": unverified_id,
            "max_steps": "1",
        },
        data_dir=unverified_root,
    )
    res_unverified = asyncio.run(p.produce_play(r_unverified))
    assert res_unverified.startswith("stopped safely:"), res_unverified
    assert r_unverified.taps == []

    # 2. Same-kind wrong-card tile (`ref={"kind": "card", ...}`) or no-ref mismatched tile MUST fail closed.
    for bad_text, bad_ref in (
        ("本番前夜", {"kind": "card", "id": 1}),
        ("本番前夜", None),
        ("未知のカード", None),
    ):
        v_wrong_tile = deepcopy(base)
        center_tile = next(t for t in v_wrong_tile.all("tile") if t.tile_class == "card" and t.box[2] >= 0.22)
        center_tile.text = bad_text
        center_tile.ref = bad_ref
        assert p._consult_card_receipt_layout(v_wrong_tile) is None, (bad_text, bad_ref)
        assert p._consult_card_receipt_layout(v_wrong_tile, expected_name="リスタート+") is None, (bad_text, bad_ref)
        assert p._consult_purchase_receipt(v_wrong_tile, _verified_state()) is None, (bad_text, bad_ref)

    # 3. Cross-kind tile + conflicting nameplate on the card bottom MUST fail closed for both modes.
    v_bad_nameplate = deepcopy(base)
    nameplate = next(
        e for e in v_bad_nameplate.all("text")
        if e.text == "リスタート+" and 0.59 <= e.centre[1] <= 0.64
    )
    nameplate.text = "軌道修正+"
    assert p._consult_card_receipt_layout(v_bad_nameplate) is None
    assert p._consult_card_receipt_layout(v_bad_nameplate, expected_name="リスタート+") is None
    assert p._consult_purchase_receipt(v_bad_nameplate, _verified_state()) is None

    # 4. Real modals, forbidden controls, and active shop buttons stay blocked.
    for extra_el in (
        _el("dialog", "確認", (0.10, 0.25, 0.80, 0.50)),
        _el("dialog", "ジュエル購入確認", (0.10, 0.25, 0.80, 0.50)),
        _el("text", "Pポイントを使用して交換しますか？", (0.15, 0.32, 0.70, 0.04)),
        _el("button", "交換する", (0.35, 0.83, 0.30, 0.05), "primary"),
        _el("button", "強化", (0.10, 0.74, 0.38, 0.05), "secondary"),
        _el("button", "削除", (0.52, 0.74, 0.38, 0.05), "secondary"),
        _el("button", "決定", (0.55, 0.84, 0.35, 0.05), "primary"),
        _el("button", "キャンセル", (0.10, 0.84, 0.35, 0.05), "secondary"),
    ):
        v_bad = p.View([*base.elements, extra_el], ts=base.ts)
        assert p._consult_card_receipt_layout(v_bad) is None, extra_el
        assert p._consult_purchase_receipt(v_bad, _verified_state()) is None, extra_el

    # 5. Genuine drink reveal (drink nameplate/banner/effects, no matching card) never matches card receipt.
    v_drink = p.View(
        [
            _el("button", "相談", (0.0444, 0.0187, 0.2222, 0.0917), "secondary"),
            p.El("tile", (0.3667, 0.4375, 0.2685, 0.1688), "ルイボスティ一", "", False, "card", 0.92, {"kind": "drink", "id": 4}),
            _el("text", "ルイボスティー", (0.413, 0.6042, 0.1759, 0.0271)),
            _el("text", "ルイボスティー", (0.3796, 0.6656, 0.2519, 0.0312)),
            _el("text", "体力回復+30%", (0.2407, 0.7115, 0.25, 0.0302)),
        ],
        ts=base.ts,
    )
    assert p._consult_card_receipt_layout(v_drink) is None
    assert p._consult_purchase_receipt(v_drink, _verified_state()) is None
