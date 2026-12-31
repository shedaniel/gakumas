"""Archived W15 labels and outcomes. Preview bubbles are reconstructed from the pin."""
import json

import pytest

from gk.config import CONFIG
from gk.agent import produce
from gk.agent.scene import El, View

LABELS = ["日 お金を『取る』から", "立つ鳥跡を濁さずから", "Lastly （最後に）から"]
EFFECTS = [
    "ボーカル上昇+200 / 好調関係のスキルカードを選択して獲得",
    "ダンス上昇+200 / 集中関係のスキルカードを選択して獲得",
    "ビジュアル上昇+200 トラブルカード以外のスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
]


def frame(selected=None, tip=None, labels=LABELS, dim=()):
    def button(text, y, state="secondary"):
        return El(kind="button", box=(.08, y, .84, .055), text=text, state=state)

    elements = [button("授業", .08), button("早送", .92, "primary")]
    for i, name in enumerate(labels):
        state = "dim" if i in dim else "primary" if i == selected else "secondary"
        if name == LABELS[0] and i == selected:
            name = "县お金を『取る』から"
        elements.append(button(name, .52 + i * .08, state))
    if tip:
        elements.append(button(tip, .405))
    return View(elements, ts=1)


@pytest.fixture
def state(monkeypatch):
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))
    st = produce.ProduceState(run_id="event24", week=15, plan="センス", family="parameter_buff",
                              stamina=36, max_stamina=36, p_points=190)
    st.stats = dict(vo=1161, da=775, vi=1720)
    st.stat_weights = dict(vo=.7497, da=.9603, vi=1.29)
    return st


def step(st, view):
    report = produce.scout_scene(view, st)
    assert report["screen"] == "event_choice", report
    st.history.append(report)
    return report["recommendation"], report["planned_tap"]


def test_archive_identifies_chosen_effect():
    files = list((CONFIG.data / "produce/runs").glob("20261212-164107-*Agitato*.json"))
    if not files:
        pytest.skip("requires W15 run archive")
    run = json.loads(files[0].read_text())
    history = {e["step"]: e for e in run["history"] if "step" in e}
    rows = history[24]["recommendation"]["ranked"]
    assert [r["target"] for r in rows] == LABELS
    assert all(r["matched_effect_id"] is None and r["score"] == 0 for r in rows)
    audit, = (g for g in run["guard_audit"] if abs(g["ts"] - history[25]["ts"]) < .1)
    assert "-8" in audit["screen_summary"]
    assert history[31]["recommendation"]["acquired_card"] == "始まりの合図+"
    assert history[39]["stats"]["vo"] - history[24]["stats"]["vo"] == 200


def test_compare_current_previews_then_recheck_winner(state):
    rec, _ = step(state, frame())
    assert rec["action"] == "preview_choice" and rec["score"] is None
    assert all(r["score"] is None and r["effect_source"] == "unknown" for r in rec["ranked"])
    for i in range(3):
        assert rec["choice_index"] == i
        rec, tap = step(state, frame(i, EFFECTS[i]))
        assert rec["action"] == "preview_choice"
        assert rec["choice_index"] != i
    assert tap["label"] == LABELS[1]
    rec, tap = step(state, frame(1, EFFECTS[1]))
    assert rec["action"] == "confirm_choice" and tap["label"] == LABELS[1]
    rows = rec["ranked"]
    assert [r["choice_index"] for r in rows] == [1, 0, 2]
    assert [r["score"] for r in rows] == [75.22, 68.48, 54.3]
    assert all(r["effect_source"] == "master" and "school-final-plan1" in r["matched_effect_id"] for r in rows)
    assert "眠気" in rows[2]["effect_summary"] and rows[2]["trouble_penalty"]


def test_different_variant_reversed_labels_and_dim_row(state):
    # Reorder the answers and change the offered families. Skip the dim answer.
    labels = LABELS[::-1]
    rec, tap = step(state, frame(labels=labels, dim=(2,)))
    assert tap["label"] == labels[0]
    rec, tap = step(state, frame(0, EFFECTS[0].replace("好調", "集中"), labels, (2,)))
    assert rec["action"] == "preview_choice" and tap["label"] == labels[1]
    rec, tap = step(state, frame(1, EFFECTS[1].replace("集中", "好調"), labels, (2,)))
    assert rec["action"] == "confirm_choice" and tap["label"] == labels[1]
    assert rec["ranked"][-1]["available"] is False


def test_same_dialogue_variant_08_changes_winner(state):
    hints = [EFFECTS[0].replace("好調", "集中"), EFFECTS[2].replace("ビジュアル", "ダンス"),
             EFFECTS[0].replace("ボーカル", "ビジュアル")]
    step(state, frame())
    for i, hint in enumerate(hints):
        rec, tap = step(state, frame(i, hint))
    assert rec["action"] == "confirm_choice" and tap["label"] == LABELS[2]
    assert rec["score"] == 106.3


def test_duplicate_and_conflicting_evidence(state):
    step(state, frame())
    step(state, frame(0, EFFECTS[0]))
    rec, tap = step(state, frame(1, EFFECTS[0]))
    assert rec["action"] == "wait_event_effects" and tap is None


@pytest.mark.parametrize("bad", [
    frame(), frame(1, EFFECTS[1]), frame(0), frame(0, "何かを選択して獲得"),
    frame(0, EFFECTS[0].replace("200", "150")), frame(0, EFFECTS[0].replace("好調", "好印象")),
    frame(0, EFFECTS[0], LABELS[::-1]), frame(0, EFFECTS[0], dim=(1,)),
])
def test_incomplete_or_mismatched_preview_holds(state, bad):
    step(state, frame())
    rec, tap = step(state, bad)
    assert rec["action"] == "wait_event_effects" and tap is None


def test_changed_winner_does_not_confirm(state):
    step(state, frame())
    for i in range(3):
        step(state, frame(i, EFFECTS[i]))
    rec, tap = step(state, frame(1, EFFECTS[1].replace("集中", "好調")))
    assert rec["action"] == "wait_event_effects" and tap is None


def test_scope_and_zero(state):
    choices = produce.parse_event_screen(frame()).choices
    state.difficulty = "pro"
    assert step(state, frame())[1] is None
    assert produce.choose_event_option(choices, state, tooltips=dict(enumerate(EFFECTS))) is None
    state.stats["vo"] = 3000
    zero, *unknown = produce._event_options(choices, state, {1: "Vo+20"})
    assert zero["score"] == 0 and zero["effect_source"] == "screen"
    assert all(r["score"] is None for r in unknown)


def test_all_pinned_class_and_outing_effects(state):
    master = json.loads((CONFIG.data / "master/produce_hajime_legend.json").read_text())
    for row in master["events"]["suggestions"]:
        state.week = next(w["week"] for w in master["schedule"]
                          if row["kind"] in w["steps"] and w["event_phase"] == row["phase"])
        state.known_plan = row["plan"]
        evaluation = produce.produce_pick.score_event_choice(
            "質問への回答", produce._event_state(state), tooltip=row["text"].replace(" / ", " "),
        )
        assert evaluation["matched_effect_id"] == row["id"]
        assert evaluation["trouble_penalty"] == row["action"].startswith("change_")
        assert evaluation["score"] is not None
        if row["p_point_cost"]:
            assert f'Pポイント-{row["p_point_cost"]}' in evaluation["effect_summary"]


def test_class_cost_badge_is_not_an_extra_effect():
    import json
    import pytest
    from gk.agent import produce

    source = next(CONFIG.data.glob("produce/runs/20261213-160341-*.json"), None)
    if not source:
        pytest.skip("private W15 class preview absent")
    state = produce.ProduceState.from_dict(json.loads(source.read_text()))
    with (CONFIG.data/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])
    result = produce.scout_scene(view, state)
    assert result["recommendation"]["choice_index"] == 1
    assert result["recommendation"]["action"] == "preview_choice"
    for e in view.elements:
        if e.text == "-8":
            e.text = "-7"
    assert not produce.scout_scene(view, state)["planned_tap"]


def test_dimmed_small_kana_variation_continues_review(state):
    def w1_frame(selected=None, tip=None, opt_labels=None):
        elems = [El("button", (.79, .92, .17, .038), "早送り", "primary")]
        for i, name in enumerate(opt_labels):
            st_str = "primary" if i == selected else "secondary"
            elems.append(El("button", (.06, .596 + i * .08, .88, .058), name, st_str))
        if tip:
            elems.append(El("button", (.31, .520, .61, .059), tip, "secondary"))
        return View(elems, ts=1)

    state.week = 1
    labels = ["飲み物買っておきました", "今日のレッスンメニューです"]
    rec, tap = step(state, w1_frame(opt_labels=labels))
    assert rec["action"] == "preview_choice" and rec["choice_index"] == 0 and tap

    flickered = ["飲み物買っておきました", "今日のレッスンメニユーです"]
    rec, tap = step(state, w1_frame(0, "特定のPドリンクを選択して獲得", opt_labels=flickered))
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert rec["review"]["previews"][0] == "特定のPドリンクを選択して獲得"

    # Real label changes must still block confirmation / inspection.
    rec, tap = step(state, w1_frame(1, "ボーカル上昇+30", opt_labels=["飲み物買っておきました", "別の選択肢です"]))
    assert rec["action"] == "wait_event_effects"
    assert rec["reason"] == "Event or selection changed unexpectedly"
    assert tap is None

    # Replay archived 20261214-160357 Week 1 scene transition when present.
    source = CONFIG.data / "produce/evidence/20261214-160357-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if source.is_file():
        scenes = [
            produce._as_view(row["scene"])
            for row in map(json.loads, source.read_text().splitlines())
            if row["event"] == "scene"
            and any("飲み物買っておきました" in (e.get("text") or "") for e in row["scene"]["elements"])
        ]
        unselected = next(v for v in scenes if any("メニュー" in e.text for e in v.elements)
                          and not any("特定のPドリンク" in e.text for e in v.elements))
        dimmed = next(v for v in scenes if any("メニユー" in e.text for e in v.elements)
                      and any("特定のPドリンク" in e.text for e in v.elements))
        replay_st = produce.ProduceState(run_id="event-replay", week=1, plan="センス", family="parameter_buff",
                                         stamina=45, max_stamina=45, p_points=110)
        rec0, tap0 = step(replay_st, unselected)
        assert rec0["action"] == "preview_choice" and rec0["choice_index"] == 0 and tap0
        rec1, tap1 = step(replay_st, dimmed)
        assert rec1["action"] == "preview_choice" and rec1["choice_index"] == 1 and tap1
        assert rec1["review"]["previews"][0] == "特定のPドリンクを選択して獲得"


def test_class_icon_prefix_noise_continues_review(state):
    def class_frame(selected=None, tip=None, opt_labels=None):
        elems = [El("button", (.04, .03, .22, .09), "授業"),
                 El("button", (.79, .92, .17, .038), "早送り", "primary")]
        for i, name in enumerate(opt_labels):
            elems.append(El("button", (.06, .516 + i * .08, .88, .058),
                            name, "primary" if i == selected else "secondary"))
        if tip:
            elems.append(El("button", (.18, .407, .74, .09), tip, "secondary"))
        return View(elems, ts=1)

    state.week = 1
    opt0, opt2 = "現場の改善を訴える", "ケアを万全に"
    rec, tap = step(state, class_frame(opt_labels=[f"日 {opt0}", "§負けないアイドルにする", opt2]))
    assert rec["action"] == "preview_choice" and rec["choice_index"] == 0 and tap

    rec, tap = step(state, class_frame(
        0, "ボーカル上昇+100 集中関係のスキルカードを選択して獲得",
        opt_labels=[opt0, "目|負けないアイドルにする", opt2],
    ))
    assert rec["action"] == "preview_choice" and rec["choice_index"] == 1 and tap
    assert rec["review"]["labels"][1] == "負けないアイドルにする"
    assert "p_s_e_s-event-detail-produce_006-school-early-plan1-vocal-get_lesson_buff" in (
        rec["ranked"][0]["matched_effect_id"] or ""
    )

    rec, tap = step(state, class_frame(
        1, "ダンス上昇+100 好調関係のスキルカードを選択して獲得",
        opt_labels=[f"』{opt0}", "』負けないアイドルにする", opt2],
    ))
    assert rec["action"] == "preview_choice" and rec["choice_index"] == 2 and tap

    # Replay archived 20261214-165414 Week 1 class scenes when present.
    source = CONFIG.data / "produce/evidence/20261214-165414-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if source.is_file():
        by_seq = {row["seq"]: produce._as_view(row["scene"])
                  for row in map(json.loads, source.read_text().splitlines())
                  if row["event"] == "scene"}
        for late_seq in (98, 102, 106):
            if 88 in by_seq and late_seq in by_seq:
                replay_st = produce.ProduceState(
                    run_id=f"class-replay-{late_seq}", week=1, plan="センス", family="parameter_buff",
                    stamina=45, max_stamina=45, p_points=110,
                )
                r0, t0 = step(replay_st, by_seq[88])
                assert r0["action"] == "preview_choice" and r0["choice_index"] == 0 and t0
                r1, t1 = step(replay_st, by_seq[late_seq])
                assert r1["action"] == "preview_choice" and r1["choice_index"] == 1 and t1
                assert r1["ranked"][0]["matched_effect_id"] is not None


def test_vision_segments_sorts_multiline_rows_top_to_bottom():
    from gk.agent import vision

    # 3-line wrapped tooltip where line 3 starts left of line 2 which starts left of line 1.
    el = vision.Element("button", (42, 359, 457, 120), "")
    texts = [
        vision.Element("text", (60, 370, 200, 24), "ビジュアル上昇+100"),
        vision.Element("text", (58, 405, 380, 24), "トラブルカード以外のスキルカードを選択し"),
        vision.Element("text", (52, 440, 390, 24), "て異なる集中関係のスキルカードにチェンジ"),
    ]
    segs = vision._segments(el, texts)
    assert len(segs) == 1
    assert segs[0].text == (
        "ビジュアル上昇+100 "
        "トラブルカード以外のスキルカードを選択し "
        "て異なる集中関係のスキルカードにチェンジ"
    )

    # Single-row segmented control with slight vertical jitter still splits horizontally.
    seg_el = vision.Element("button", (20, 100, 500, 40), "")
    row_texts = [
        vision.Element("text", (400, 108, 110, 24), "Pドリンク"),
        vision.Element("text", (175, 109, 20, 24), "✦"),
        vision.Element("text", (30, 108, 120, 24), "スキルカード"),
        vision.Element("text", (355, 109, 20, 24), "✦"),
        vision.Element("text", (220, 107, 110, 24), "Pアイテム"),
    ]
    row_segs = vision._segments(seg_el, row_texts)
    assert [s.text for s in row_segs] == ["スキルカード", "Pアイテム", "Pドリンク"]


def test_live_reread_event_tooltip_recovers_reversed_3line_class_preview():
    import asyncio
    from types import SimpleNamespace
    import cv2
    import numpy as np

    ev_dir = CONFIG.data / "produce/evidence/20261214-172603-初-legend-葛城リーリヤ_Agitato_"
    if ev_dir.is_dir():
        recs = [json.loads(line) for line in (ev_dir / "events.jsonl").read_text().splitlines()]
        scenes = [r for r in recs if r.get("event") == "scene" and r["seq"] <= 36]
        prior_views = [produce._as_view(r["scene"]) for r in scenes[:-1]]
        target_view = produce._as_view(scenes[-1]["scene"])
        img = cv2.imread(str(ev_dir / "scene-008.png"))
        assert img is not None
    else:
        prior_views = [
            frame([
                ("現場の改善を訴える", (0.0741, 0.5177, 0.8537, 0.0583), "primary"),
                ("』負けないアイドルにする", (0.0741, 0.5969, 0.8537, 0.0583), "secondary"),
                ("ケアを万全に", (0.0574, 0.6750, 0.8870, 0.0594), "secondary"),
                ("ボーカル上昇+100 集中関係のスキルカードを選択して獲得", (0.0778, 0.374, 0.8463, 0.125), "secondary"),
            ]),
            frame([
                ("現場の改善を訴える", (0.0741, 0.5177, 0.8537, 0.0583), "secondary"),
                ("』負けないアイドルにする", (0.0741, 0.5969, 0.8537, 0.0583), "primary"),
                ("ケアを万全に", (0.0574, 0.6750, 0.8870, 0.0594), "secondary"),
                ("ダンス上昇+100 好調関係のスキルカードを選択して獲得", (0.0778, 0.374, 0.8463, 0.125), "secondary"),
            ]),
        ]
        target_view = frame([
            ("現場の改善を訴える", (0.0741, 0.5177, 0.8537, 0.0583), "secondary"),
            ("』負けないアイドルにする", (0.0741, 0.5969, 0.8537, 0.0583), "secondary"),
            ("ケアを万全に", (0.0574, 0.6750, 0.8870, 0.0594), "primary"),
            (
                "ビジュアル上昇+100 て異なる集中関係のスキルカードにチェンジ トラブルカード以外のスキルカードを選択し",
                (0.0778, 0.374, 0.8463, 0.125),
                "secondary",
            ),
        ])
        img = np.zeros((960, 540, 3), dtype=np.uint8)

    def seed_state() -> produce.ProduceState:
        st = produce.ProduceState(
            run_id="replay-seq36",
            week=1,
            plan="センス",
            family="parameter_buff",
            stamina=45,
            max_stamina=45,
            p_points=110,
            stats={"vo": 130, "da": 203, "vi": 305},
        )
        for pv in prior_views:
            _, _ = step(st, pv)
        return st

    # Offline scout_scene must still reject pre-scrambled fragments without permuting.
    off_report = produce.scout_scene(target_view, seed_state(), deals=16, guard=produce.ProduceGuard())
    assert off_report["screen"] == "event_choice"
    assert off_report["recommendation"]["action"] == "wait_event_effects"
    assert off_report["planned_tap"] is None

    crops = []

    def stub_reader(padded):
        crops.append(padded.shape)
        return {
            "size": [padded.shape[1], padded.shape[0]],
            "elements": [
                {"kind": "text", "box": [0.05, 0.14, 0.50, 0.16], "text": "ビジュアル上昇+100"},
                {"kind": "text", "box": [0.04, 0.52, 0.90, 0.16], "text": "て異なる集中関係のスキルカードにチェンジ"},
                {"kind": "text", "box": [0.05, 0.34, 0.88, 0.16], "text": "トラブルカード以外のスキルカードを選択し"},
            ],
        }

    stub_run = SimpleNamespace(
        service=SimpleNamespace(reader=stub_reader),
        frame=lambda: asyncio.sleep(0, result=img),
    )
    live_report = asyncio.run(
        produce._scout_live_scene(stub_run, target_view, seed_state(), deals=16, guard=produce.ProduceGuard())
    )
    assert crops == [(169, 506, 3)]
    assert live_report["screen"] == "event_choice"
    rec = live_report["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert live_report["planned_tap"] is not None
    opt2 = next(row for row in rec["ranked"] if row["choice_index"] == 2)
    assert opt2["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-school-early-plan1-visual-change_lesson_buff"
    assert opt2["trouble_penalty"] is True


def test_outing_right_corner_cost_badge_does_not_block_preview():
    from gk.agent.scene import El, View

    ev_path = CONFIG.data / "produce/evidence/20261214-181349-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if ev_path.is_file():
        recs = [json.loads(line) for line in ev_path.read_text().splitlines()]
        view = produce._as_view(next(r for r in recs if r["seq"] == 42)["scene"])
    else:
        view = View([
            El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
            El("button", (0.7352, 0.0292, 0.2222, 0.0917), "300 審查基準", "secondary"),
            El("button", (0.7926, 0.5000, 0.1352, 0.0354), "P -80", "dim"),
            El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "secondary"),
            El("button", (0.0741, 0.5969, 0.8537, 0.0583), "プレゼントしますよ", "secondary"),
            El("button", (0.7333, 0.6615, 0.1944, 0.0281), "トラブル追加", "dim"),
            El("button", (0.0741, 0.6760, 0.8537, 0.0583), "番大事な要素は？", "secondary"),
            El("button", (0.7907, 0.9198, 0.1741, 0.0375), "早送り", "primary"),
        ], ts=1797272048.0)

    st = produce.ProduceState(
        run_id="outing-seq42",
        week=3,
        plan="センス",
        family="parameter_buff",
        stamina=35,
        max_stamina=45,
        p_points=110,
        stats={"vo": 230, "da": 305, "vi": 407},
    )
    report = produce.scout_scene(view, st, deals=32, guard=produce.ProduceGuard())
    assert report["screen"] == "event_choice"
    assert report["recommendation"]["action"] == "preview_choice"
    assert report["recommendation"]["choice_index"] == 0
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "似合いそうですね"

    # Once option 0 is selected on おでかけ, a matching P-80 cost badge separates cleanly while wrong P-70 holds.
    st.history.append(report)
    selected_tip = "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得"

    def outing_selected_view(cost_label: str) -> View:
        return View([
            El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
            El("button", (0.7352, 0.0292, 0.2222, 0.0917), "300 審查基準", "secondary"),
            El("button", (0.10, 0.37, 0.80, 0.12), selected_tip, "secondary"),
            El("button", (0.7926, 0.5000, 0.1352, 0.0354), cost_label, "dim"),
            El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "primary"),
            El("button", (0.0741, 0.5969, 0.8537, 0.0583), "プレゼントしますよ", "secondary"),
            El("button", (0.7333, 0.6615, 0.1944, 0.0281), "トラブル追加", "dim"),
            El("button", (0.0741, 0.6760, 0.8537, 0.0583), "番大事な要素は？", "secondary"),
            El("button", (0.7907, 0.9198, 0.1741, 0.0375), "早送り", "primary"),
        ], ts=1797272050.0)

    good = produce.scout_scene(outing_selected_view("P -80"), st, deals=32, guard=produce.ProduceGuard())
    assert good["recommendation"]["action"] == "preview_choice"
    assert good["recommendation"]["choice_index"] == 1
    assert good["planned_tap"] is not None

    bad = produce.scout_scene(outing_selected_view("P -70"), st, deals=32, guard=produce.ProduceGuard())
    assert bad["recommendation"]["action"] == "wait_event_effects"
    assert bad["planned_tap"] is None


def test_live_reread_event_tooltip_retries_2x_on_parsed_but_unmatched_3line_outing(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import numpy as np

    data = CONFIG.data
    assert (data / "master/produce_hajime_legend.json").is_file()
    monkeypatch.setenv("GK_DATA", str(data))

    source = data / "produce/evidence/20261214-193349-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    view = None
    if source.is_file():
        for raw in source.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") == 33:
                view = produce._as_view(row["scene"])
                break
    if view is None:
        view = View(
            [
                El("text", (0.04, 0.03, 0.18, 0.04), "おでかけ"),
                El("button", (0.79, 0.92, 0.17, 0.038), "早送り", "primary"),
                El(
                    "button",
                    (0.1796, 0.374, 0.7444, 0.125),
                    "最大体力の40％分回復 集中関係のスキルカードを選択して獲得 Pドリンク（SR以上）を選択して獲得",
                    "secondary",
                ),
                El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "secondary"),
                El("button", (0.0556, 0.5958, 0.8907, 0.0594), "プレゼントしますよ", "primary"),
                El("button", (0.0741, 0.676, 0.8537, 0.0583), "番大事な要素は？", "secondary"),
            ],
            ts=33.0,
        )

    def make_state():
        st = produce.ProduceState(
            run_id="outing-2x-reread",
            week=3,
            plan="センス",
            family="parameter_buff",
            stamina=35,
            max_stamina=45,
            p_points=180,
        )
        st.stats = dict(vo=200, da=300, vi=250)
        st.stat_weights = dict(vo=0.75, da=1.29, vi=0.96)

        def outing_view(selected=None, tip=None):
            elems = [
                El("text", (0.0926, 0.0365, 0.1241, 0.024), "おでかけ"),
                El("button", (0.79, 0.92, 0.17, 0.038), "早送り", "primary"),
                El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "primary" if selected == 0 else "secondary"),
                El("button", (0.0556, 0.5958, 0.8907, 0.0594), "プレゼントしますよ", "primary" if selected == 1 else "secondary"),
                El("button", (0.0741, 0.676, 0.8537, 0.0583), "番大事な要素は？", "primary" if selected == 2 else "secondary"),
            ]
            if tip is not None:
                elems.append(El("button", (0.1796, 0.374, 0.7444, 0.125), tip, "secondary"))
            return View(elems, ts=31.0 if selected is None else 32.0)

        r0 = produce.scout_scene(outing_view(), st, deals=32, guard=produce.ProduceGuard())
        assert r0["screen"] == "event_choice"
        st.history.append(r0)
        r1 = produce.scout_scene(
            outing_view(0, "最大体力の40%分回復 Pドリンク(SR以上)を選択して獲得 好調関係のスキルカードを選択して獲得"),
            st,
            deals=32,
            guard=produce.ProduceGuard(),
        )
        assert r1["screen"] == "event_choice"
        assert r1["recommendation"]["choice_index"] == 1
        st.history.append(r1)
        return st

    offline = produce.scout_scene(view, make_state(), deals=32, guard=produce.ProduceGuard())
    assert offline["screen"] == "event_choice"
    assert offline["recommendation"]["action"] == "wait_event_effects"
    assert offline["planned_tap"] is None

    frame_calls = 0
    reader_shapes = []
    img = np.zeros((960, 540, 3), dtype=np.uint8)

    async def fake_frame():
        nonlocal frame_calls
        frame_calls += 1
        return img

    def fake_reader(crop):
        reader_shapes.append(crop.shape)
        if len(reader_shapes) == 1:
            return {
                "elements": [
                    {
                        "kind": "text",
                        "box": [40, 30, 380, 90],
                        "text": "最大体力の40％分回復 Pドリンク(SR以上）を選択て獲得 集中関係のスキルドを選択して獲得",
                    }
                ]
            }
        return {
            "elements": [
                {"kind": "text", "box": [40, 30, 300, 30], "text": "最大体力の40％分回復"},
                {"kind": "text", "box": [40, 75, 420, 30], "text": "Pドリンク(SR以上）を選択して獲得"},
                {"kind": "text", "box": [40, 120, 460, 30], "text": "集中関係のスキルカードを選択して獲得"},
            ]
        }

    run = SimpleNamespace(frame=fake_frame, service=SimpleNamespace(reader=fake_reader))
    live = asyncio.run(
        produce._scout_live_scene(run, view, make_state(), deals=32, guard=produce.ProduceGuard())
    )
    assert frame_calls == 1
    assert len(reader_shapes) == 2
    assert reader_shapes[1][0] > reader_shapes[0][0]
    assert reader_shapes[1][1] > reader_shapes[0][1]
    assert live["screen"] == "event_choice"
    rec = live["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 2
    assert live["planned_tap"] is not None
    row1 = next(row for row in rec["ranked"] if row["choice_index"] == 1)
    assert row1["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan1-get_lesson_buff"
    assert row1["score"] == 48.0


def test_outing_4line_loose_text_tooltip_resolves_and_selects_winner(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import numpy as np

    data = CONFIG.data
    assert (data / "master/produce_hajime_legend.json").is_file()
    monkeypatch.setenv("GK_DATA", str(data))

    source = data / "produce/evidence/20261214-194115-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    view = None
    if source.is_file():
        for raw in source.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") == 32:
                view = produce._as_view(row["scene"])
                break
    if view is None:
        view = View(
            [
                El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
                El("button", (0.7352, 0.0292, 0.2222, 0.0917), "300 審查基準", "secondary"),
                El("text", (0.2222, 0.2865, 0.1204, 0.026), "/3000"),
                El("text", (0.45, 0.2875, 0.1148, 0.025), "13000"),
                El("text", (0.6704, 0.2875, 0.1167, 0.025), "/3000"),
                El("text", (0.1093, 0.3573, 0.3907, 0.0271), "最大体力の40%分回復"),
                El("text", (0.1074, 0.3885, 0.6389, 0.0271), "Pドリンク（SR以上）を選択して獲得"),
                El("text", (0.1167, 0.424, 0.7556, 0.024), "トラブルカード以外のスキルカードを選択し"),
                El("text", (0.1167, 0.4573, 0.75, 0.024), "て異なる集中関係のスキルカードにチェンジ"),
                El("text", (0.8704, 0.5083, 0.0444, 0.0167), "80"),
                El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "secondary"),
                El("button", (0.0741, 0.5969, 0.8537, 0.0583), "プレゼントしますよ", "secondary"),
                El("text", (0.6981, 0.6594, 0.2389, 0.0312), "回トラブル追加"),
                El("button", (0.0667, 0.676, 0.8685, 0.0573), "一番大事な要素は？", "primary"),
                El("button", (0.7907, 0.9198, 0.1741, 0.0375), "早送り", "primary"),
                El("text", (0.1222, 0.7625, 0.4111, 0.0292), "（トレーニングウェアか。"),
                El("text", (0.1407, 0.7937, 0.5056, 0.024), "買い物でも一生懸命だな……)"),
            ],
            ts=32.0,
        )

    def make_state():
        st = produce.ProduceState(
            run_id="outing-4line-loose-text",
            week=3,
            plan="センス",
            family="parameter_buff",
            stamina=35,
            max_stamina=45,
            p_points=110,
        )
        st.stats = dict(vo=230, da=305, vi=407)
        st.stat_weights = dict(vo=0.75, da=1.29, vi=0.96)

        def step_view(selected=None, tip=None):
            elems = [
                El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
                El("button", (0.7907, 0.9198, 0.1741, 0.0375), "早送り", "primary"),
                El("button", (0.0741, 0.5177, 0.8537, 0.0583), "似合いそうですね", "primary" if selected == 0 else "secondary"),
                El("button", (0.0741, 0.5969, 0.8537, 0.0583), "プレゼントしますよ", "primary" if selected == 1 else "secondary"),
                El("button", (0.0667, 0.676, 0.8685, 0.0573), "一番大事な要素は？", "primary" if selected == 2 else "secondary"),
            ]
            if tip is not None:
                elems.append(El("button", (0.1796, 0.374, 0.7444, 0.125), tip, "secondary"))
            return View(elems, ts=10.0 + (selected if selected is not None else -1))

        r0 = produce.scout_scene(step_view(), st, deals=32, guard=produce.ProduceGuard())
        assert r0["screen"] == "event_choice"
        assert r0["recommendation"]["choice_index"] == 0
        st.history.append(r0)

        r1 = produce.scout_scene(
            step_view(0, "最大体力の40%分回復 Pドリンク(SR以上)を選択して獲得 好調関係のスキルカードを選択して獲得"),
            st,
            deals=32,
            guard=produce.ProduceGuard(),
        )
        assert r1["screen"] == "event_choice"
        assert r1["recommendation"]["ranked"][0]["score"] == 56.0
        assert r1["recommendation"]["choice_index"] == 1
        st.history.append(r1)

        r2 = produce.scout_scene(
            step_view(1, "最大体力の40%分回復 Pドリンク(SR以上)を選択して獲得 集中関係のスキルカードを選択して獲得"),
            st,
            deals=32,
            guard=produce.ProduceGuard(),
        )
        assert r2["screen"] == "event_choice"
        assert r2["recommendation"]["choice_index"] == 2
        st.history.append(r2)
        return st

    offline = produce.scout_scene(view, make_state(), deals=32, guard=produce.ProduceGuard())
    assert offline["screen"] == "event_choice"
    rec = offline["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 0
    assert offline["planned_tap"] is not None
    assert rec["ranked"][0]["choice_index"] == 0
    assert rec["ranked"][0]["target"] == "似合いそうですね"
    assert rec["ranked"][0]["score"] == 56.0
    row2 = next(row for row in rec["ranked"] if row["choice_index"] == 2)
    assert row2["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan1-change_lesson_buff"
    assert row2["trouble_penalty"] is True

    garbled_view = View(
        [
            El(el.kind, el.box, el.text.replace("スキルカード", "スキルド"), el.state, el.badge, el.tile_class)
            if el.kind == "text" and "スキルカード" in el.text
            else el
            for el in view.elements
        ],
        ts=view.ts + 1.0,
    )
    garbled_offline = produce.scout_scene(garbled_view, make_state(), deals=32, guard=produce.ProduceGuard())
    assert garbled_offline["screen"] == "event_choice"
    assert garbled_offline["recommendation"]["action"] == "wait_event_effects"
    assert garbled_offline["planned_tap"] is None

    frame_calls = 0
    reader_shapes = []
    img = np.zeros((960, 540, 3), dtype=np.uint8)

    async def fake_frame():
        nonlocal frame_calls
        frame_calls += 1
        return img

    def fake_reader(crop):
        reader_shapes.append(crop.shape)
        if len(reader_shapes) == 1:
            return {
                "elements": [
                    {"kind": "text", "box": [40, 20, 280, 25], "text": "最大体力の40%分回復"},
                    {"kind": "text", "box": [40, 50, 360, 25], "text": "Pドリンク（SR以上）を選択して獲得"},
                    {"kind": "text", "box": [40, 80, 420, 25], "text": "トラブルカード以外のスキルドを選択し"},
                    {"kind": "text", "box": [40, 110, 420, 25], "text": "て異なる集中関係のスキルドにチェンジ"},
                ]
            }
        return {
            "elements": [
                {"kind": "text", "box": [40, 20, 280, 25], "text": "最大体力の40%分回復"},
                {"kind": "text", "box": [40, 50, 360, 25], "text": "Pドリンク（SR以上）を選択して獲得"},
                {"kind": "text", "box": [40, 80, 420, 25], "text": "トラブルカード以外のスキルカードを選択し"},
                {"kind": "text", "box": [40, 110, 420, 25], "text": "て異なる集中関係のスキルカードにチェンジ"},
            ]
        }

    run = SimpleNamespace(frame=fake_frame, service=SimpleNamespace(reader=fake_reader))
    live = asyncio.run(
        produce._scout_live_scene(run, garbled_view, make_state(), deals=32, guard=produce.ProduceGuard())
    )
    assert frame_calls == 1
    assert len(reader_shapes) == 2
    assert reader_shapes[1][0] > reader_shapes[0][0]
    assert reader_shapes[1][1] > reader_shapes[0][1]
    assert live["screen"] == "event_choice"
    assert live["recommendation"]["action"] == "preview_choice"
    assert live["recommendation"]["choice_index"] == 0
    assert live["planned_tap"] is not None


def test_w1_class_preview_scores_and_advances_when_known_plan_blank(monkeypatch):
    """Run #9 W1 授業 regression: auto-started run (`known_plan=''`) must still match unique masterdata previews."""
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    st = produce.ProduceState(
        run_id="w1-auto-class",
        week=1,
        idol="",
        plan="",
        stamina=45,
        max_stamina=45,
        p_points=70,
    )
    assert st.plan == "センス" and st.known_plan == ""
    st.stats = {"vo": 115, "da": 243, "vi": 238}
    st.drinks = ["ブーストエキス"]
    st.history = [
        {
            "step": 48,
            "screen": "event_choice",
            "week": 1,
            "recommendation": {
                "action": "preview_choice",
                "choice_index": 0,
                "review": {
                    "enabled": [True, True, True],
                    "expected": 0,
                    "labels": ["」見守る", "ßストレス解消に付き合う", "適度に休憩させる"],
                    "plan": None,
                    "previews": [None, None, None],
                    "week": 1,
                },
            },
        }
    ]

    view = View(
        [
            El("button", (0.0444, 0.0292, 0.2222, 0.0917), "授業", "secondary"),
            El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基准 300", "secondary"),
            El("button", (0.387, 0.0823, 0.2241, 0.0354), "70", "dim"),
            El("button", (0.1778, 0.4073, 0.7444, 0.0917), "ボーカル上昇+100 好調関係のスキルカードを選択して獲得", "secondary"),
            El("button", (0.0593, 0.5167, 0.8815, 0.0583), "县見守る", "primary"),
            El("button", (0.0741, 0.5958, 0.8519, 0.0583), "ßストレス解消に付き合う", "secondary"),
            El("button", (0.0741, 0.675, 0.8519, 0.0583), "適度に休憩させる", "secondary"),
            El("button", (0.7889, 0.9187, 0.1741, 0.0375), "以早送り", "primary"),
            El("text", (0.4519, 0.049, 0.1481, 0.0302), "45/45"),
            El("text", (0.6944, 0.5823, 0.2241, 0.025), "団トラプル追加"),
        ],
        ts=1.0,
    )
    report = produce.scout_scene(view, st)
    assert report["screen"] == "event_choice"
    rec = report["recommendation"]
    assert rec["action"] == "preview_choice"
    assert rec["choice_index"] == 1
    assert rec["review"]["previews"] == ["ボーカル上昇+100好調関係のスキルカードを選択して獲得", None, None]
    row0 = next(r for r in rec["ranked"] if r["choice_index"] == 0)
    assert row0["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-school-early-plan1-vocal-get_parameter_buff"
    assert row0["score"] is not None
    assert report["planned_tap"] is not None
    assert "ストレス解消に付き合う" in report["planned_tap"]["label"]


def _wave72v_outing_view(
    *,
    p_points_text: str = "0",
    badge0_text: str = "80",
    badge0_state: str = "dim",
    badge0_y: float = 0.500,
    badge1_text: str = "-80",
    include_badge1: bool = True,
    choice_state: str = "secondary",
    tooltip: str | None = None,
    occlude_badges: bool = False,
) -> View:
    els = [
        El("button", (0.0444, 0.0292, 0.2222, 0.0917), "おでかけ", "secondary"),
        El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基準 950", "secondary"),
        El("button", (0.3926, 0.0823, 0.213, 0.0365), p_points_text, "dim"),
        El("button", (0.687, 0.6583, 0.2389, 0.0333), "トラプル追加", "dim"),
        El("button", (0.0741, 0.675, 0.8519, 0.0583), "ハチミツ色", choice_state),
        El("button", (0.7889, 0.9187, 0.1741, 0.0375), "早送り", "primary"),
        El("text", (0.4444, 0.05, 0.1481, 0.0271), "11/27"),
        El("text", (0.1056, 0.7896, 0.4463, 0.0302), "どんな色が好きだと思う？"),
    ]
    if not occlude_badges:
        els.append(El("button", (0.7907, badge0_y, 0.137, 0.0344), badge0_text, badge0_state))
        if include_badge1:
            els.append(El("text", (0.1241, 0.6062, 0.063, 0.0365), "青"))
            els.append(El("text", (0.8111, 0.5865, 0.0278, 0.0146), "P"))
            els.append(El("text", (0.8481, 0.5813, 0.0759, 0.0271), badge1_text))
    if tooltip is not None:
        els.append(El("button", (0.26, 0.56, 0.66, 0.09), tooltip, "secondary"))
    return View(els, ts=1.0)


def test_wave72v_outing_dim_unaffordable_choices_reconciled_and_confirmed(monkeypatch):
    """W11 おでかけ with p_points=0 reconciles 2 dimmed -80P slots and confirms the free choice even when tooltips occlude badges."""
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    st = produce.ProduceState(
        run_id="wave72v-outing",
        week=11,
        idol="篠澤広【光景】",
        plan="ロジック",
        stamina=11,
        max_stamina=27,
        p_points=0,
        stats={"vo": 671, "da": 843, "vi": 722},
    )
    r1 = produce.scout_scene(_wave72v_outing_view(), st)
    assert r1["screen"] == "event_choice"
    rec1 = r1["recommendation"]
    assert rec1["action"] == "preview_choice"
    assert rec1["choice_index"] == 2
    assert rec1["review"]["enabled"] == [False, False, True]
    assert r1["planned_tap"] is not None
    assert r1["planned_tap"]["label"] == "ハチミツ色"

    # Frame 2: selected choice shows tooltip that occludes both dimmed -80P badges above it.
    st.history.append(r1)
    tooltip = (
        "最大体力の60%分回復"
        "Pドリンク（SR以上）を選択して獲得"
        "トラブルカード以外のスキルカードを選択して異なるやる気関係のスキルカードにチェンジ"
    )
    r2 = produce.scout_scene(
        _wave72v_outing_view(choice_state="primary", tooltip=tooltip, occlude_badges=True),
        st,
    )
    rec2 = r2["recommendation"]
    assert rec2["action"] == "confirm_choice"
    assert rec2["choice_index"] == 2
    assert r2["planned_tap"] is not None
    assert r2["planned_tap"]["label"] == "ハチミツ色"


@pytest.mark.parametrize(
    "name,week,p_points,view_kwargs",
    [
        ("affordable_p_points", 11, 100, {"p_points_text": "100"}),
        ("non_activity_week", 1, 0, {}),
        ("non_masterdata_cost", 11, 0, {"badge0_text": "50", "badge1_text": "-50"}),
        ("only_one_badge_total_two", 11, 0, {"include_badge1": False}),
        ("bad_vertical_spacing", 11, 0, {"badge0_y": 0.450}),
        ("non_dim_cost_button", 11, 0, {"badge0_state": "secondary"}),
    ],
)
def test_wave72v_outing_dim_choices_fail_closed_negatives(monkeypatch, name, week, p_points, view_kwargs):
    """Fail-closed negatives must never synthesize dimmed choices or tap on mismatched outing menus."""
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    st = produce.ProduceState(
        run_id=f"wave72v-neg-{name}",
        week=week,
        idol="篠澤広【光景】",
        plan="ロジック",
        stamina=11,
        max_stamina=27,
        p_points=p_points,
        stats={"vo": 671, "da": 843, "vi": 722},
    )
    report = produce.scout_scene(_wave72v_outing_view(**view_kwargs), st)
    assert report["screen"] == "event_choice"
    assert report["recommendation"]["action"] == "wait_event_effects"
    assert report["recommendation"]["reason"] == "Event does not match the scheduled activity"
    assert report["planned_tap"] is None


def test_wave72v_saved_frame_paused21_replay(monkeypatch, tmp_path):
    """Replay live paused21 W11 おでかけ scene + restored Hiro campaign state (tmp_path-isolated)."""
    import shutil
    from pathlib import Path
    from gk.agent import campaign_state

    scene_path = Path("/tmp/speedrun_paused21_scene.json")
    run_id = "20261230-171805-初-legend-篠澤広_光景_"
    data = CONFIG.data
    src_runs = data / "produce/runs"
    if not scene_path.is_file() or not (src_runs / f"{run_id}.json").is_file():
        pytest.skip("requires live paused21 evidence and campaign snapshot")
    monkeypatch.setenv("GK_DATA", str(data))

    iso_runs = tmp_path / "produce/runs"
    iso_runs.mkdir(parents=True)
    for path in sorted(src_runs.glob("*.json")):
        if path.stem <= run_id and "篠澤広_光景_" in path.stem:
            shutil.copy2(path, iso_runs / path.name)

    st = produce.ProduceState("wave72v-replay", idol="篠澤広【光景】", dry_run=False)
    campaign_state.restore(tmp_path, st, expected_id=run_id)
    raw = json.loads(scene_path.read_text())
    v = View.parse(raw["payload"])
    r1 = produce.scout_scene(v, st)
    assert r1["screen"] == "event_choice"
    assert r1["recommendation"]["action"] == "preview_choice"
    assert r1["recommendation"]["choice_index"] == 2
    assert r1["recommendation"]["review"]["enabled"] == [False, False, True]
    assert r1["planned_tap"] is not None
    assert r1["planned_tap"]["label"] == "ハチミツ色"


def _wave72z_outing_view(
    *,
    selected: int | None = None,
    tooltip: str | None = None,
    third_el: El | None = None,
    extra_primary_third: bool = False,
) -> View:
    """Synthetic W13 おでかけ menu with 1-char 3rd choice (`猫`) matching live paused25 geometry."""
    elements = [
        El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="おでかけ", state="secondary"),
        El(kind="button", box=(0.7333, 0.0292, 0.2222, 0.0917), text="審査基準 950", state="secondary"),
        El(kind="button", box=(0.3907, 0.0833, 0.2204, 0.0333), text="80", state="dim"),
        El(kind="button", box=(0.7889, 0.9187, 0.1741, 0.0375), text="早送り", state="primary"),
        El(kind="text", box=(0.0963, 0.7594, 0.2944, 0.0333), text="そう、アニマル。"),
        El(
            kind="button",
            box=(0.0741, 0.5167, 0.8519, 0.0583),
            text="フクロウ",
            state="primary" if selected == 0 else "secondary",
        ),
        El(
            kind="button",
            box=(0.0741, 0.5958, 0.8519, 0.0583),
            text="カピバラ",
            state="primary" if selected == 1 else "secondary",
        ),
    ]
    if third_el is not None:
        elements.append(third_el)
    else:
        elements.append(
            El(
                kind="button",
                box=(0.0741, 0.6750, 0.8519, 0.0583),
                text="猫",
                state="primary" if (selected == 2 or extra_primary_third) else "secondary",
            )
        )
    if tooltip is not None:
        elements.append(
            El(kind="button", box=(0.08, 0.405, 0.84, 0.055), text=tooltip, state="secondary")
        )
    return View(elements, ts=1.0)


def test_wave72z_short_event_choice_preview_and_confirm(monkeypatch):
    """Genuine 1-char non-ASCII aligned choice pill (`猫`) works across all preview and confirm taps."""
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    master = produce.produce_master.load_hajime_legend()
    final_rows = [
        r for r in master["events"]["suggestions"]
        if r.get("kind") == "activity"
        and "-final-" in r.get("id", "")
        and r.get("plan") in (None, "ロジック")
    ]
    cost80 = [r for r in final_rows if r.get("p_point_cost") == 80]
    cost0 = [r for r in final_rows if not r.get("p_point_cost")]
    tips = [
        cost80[0]["text"].replace(" / ", " "),
        cost80[1]["text"].replace(" / ", " "),
        cost0[0]["text"].replace(" / ", " "),
    ]

    st = produce.ProduceState(
        run_id="wave72z-unit",
        week=13,
        idol="篠澤広【光景】",
        plan="ロジック",
        family="card_play_aggressive",
        stamina=27,
        max_stamina=27,
        p_points=80,
        stats={"vo": 991, "da": 958, "vi": 854},
    )

    # Step 1: unselected frame -> recovers 1-char 猫, previews slot 0.
    r1 = produce.scout_scene(_wave72z_outing_view(), st)
    assert r1["screen"] == "event_choice"
    assert r1["recommendation"]["action"] == "preview_choice"
    assert r1["recommendation"]["review"]["labels"] == ["フクロウ", "カピバラ", "猫"]
    assert r1["planned_tap"] is not None
    assert r1["planned_tap"]["label"] == "フクロウ"
    st.history.append(r1)

    # Step 2: slot 0 selected -> previews slot 1.
    r2 = produce.scout_scene(_wave72z_outing_view(selected=0, tooltip=tips[0]), st)
    assert r2["recommendation"]["action"] == "preview_choice"
    assert r2["recommendation"]["choice"] == "カピバラ"
    assert r2["planned_tap"]["label"] == "カピバラ"
    st.history.append(r2)

    # Step 3: slot 1 selected -> previews slot 2 (1-char 猫).
    r3 = produce.scout_scene(_wave72z_outing_view(selected=1, tooltip=tips[1]), st)
    assert r3["recommendation"]["action"] == "preview_choice"
    assert r3["recommendation"]["choice"] == "猫"
    assert r3["planned_tap"]["label"] == "猫"
    st.history.append(r3)

    # Step 4: slot 2 (1-char 猫 as primary) selected -> scores all 3 and selects winner.
    r4 = produce.scout_scene(_wave72z_outing_view(selected=2, tooltip=tips[2]), st)
    assert r4["recommendation"]["action"] in ("preview_choice", "confirm_choice")
    assert len(r4["recommendation"]["ranked"]) == 3
    assert any(row["target"] == "猫" for row in r4["recommendation"]["ranked"])
    st.history.append(r4)

    # Step 5: if winner was not slot 2, re-selecting winner confirms it cleanly.
    if r4["recommendation"]["action"] == "preview_choice":
        win_idx = r4["recommendation"]["choice_index"]
        r5 = produce.scout_scene(_wave72z_outing_view(selected=win_idx, tooltip=tips[win_idx]), st)
        assert r5["recommendation"]["action"] == "confirm_choice"
        assert r5["planned_tap"] is not None
        assert r5["planned_tap"]["label"] == r4["recommendation"]["choice"]


@pytest.mark.parametrize(
    "name,kwargs",
    [
        ("ascii_letter", {"third_el": El(kind="button", box=(0.0741, 0.6750, 0.8519, 0.0583), text="P", state="secondary")}),
        ("digit_char", {"third_el": El(kind="button", box=(0.0741, 0.6750, 0.8519, 0.0583), text="8", state="secondary")}),
        ("excluded_punct", {"third_el": El(kind="button", box=(0.0741, 0.6750, 0.8519, 0.0583), text=">", state="secondary")}),
        ("narrow_pill", {"third_el": El(kind="button", box=(0.0741, 0.6750, 0.3000, 0.0583), text="猫", state="secondary")}),
        ("misaligned_x", {"third_el": El(kind="button", box=(0.2000, 0.6750, 0.7000, 0.0583), text="猫", state="secondary")}),
        ("bad_vertical_spacing", {"third_el": El(kind="button", box=(0.0741, 0.7600, 0.8519, 0.0583), text="猫", state="secondary")}),
        ("text_kind_not_button", {"third_el": El(kind="text", box=(0.0741, 0.6750, 0.8519, 0.0583), text="猫")}),
        ("ambiguous_second_primary", {"selected": 0, "extra_primary_third": True}),
    ],
)
def test_wave72z_short_event_choice_fail_closed_negatives(monkeypatch, name, kwargs):
    """Invalid 1-char candidates must fail closed and never be recovered or tapped."""
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    st = produce.ProduceState(
        run_id=f"wave72z-neg-{name}",
        week=13,
        idol="篠澤広【光景】",
        plan="ロジック",
        stamina=27,
        max_stamina=27,
        p_points=80,
        stats={"vo": 991, "da": 958, "vi": 854},
    )
    report = produce.scout_scene(_wave72z_outing_view(**kwargs), st)
    assert report["screen"] == "event_choice"
    assert report["recommendation"]["action"] == "wait_event_effects"
    assert report["recommendation"]["reason"] == "Event does not match the scheduled activity"
    assert report["planned_tap"] is None


def test_wave72z_saved_frame_paused25_replay(monkeypatch, tmp_path):
    """Replay live paused25 W13 おでかけ scene + restored Hiro campaign state (tmp_path-isolated)."""
    import copy
    import shutil
    from pathlib import Path
    from gk.agent import campaign_state

    scene_path = Path("/tmp/speedrun_paused25_scene.json")
    run_id = "20261230-181153-初-legend-篠澤広_光景_"
    data = CONFIG.data
    src_runs = data / "produce/runs"
    if not scene_path.is_file() or not (src_runs / f"{run_id}.json").is_file():
        pytest.skip("requires live paused25 evidence and campaign snapshot")
    monkeypatch.setenv("GK_DATA", str(data))

    iso_runs = tmp_path / "produce/runs"
    iso_runs.mkdir(parents=True)
    for path in sorted(src_runs.glob("*.json")):
        if path.stem <= run_id and "篠澤広_光景_" in path.stem:
            shutil.copy2(path, iso_runs / path.name)

    st = produce.ProduceState("wave72z-replay", idol="篠澤広【光景】", dry_run=False)
    campaign_state.restore(tmp_path, st, expected_id=run_id)
    raw = json.loads(scene_path.read_text())["payload"]

    # Tap 1 (preview): recovers 1-char 猫, plans preview tap on フクロウ.
    r1 = produce.scout_scene(raw, st)
    assert r1["screen"] == "event_choice"
    assert r1["recommendation"]["action"] == "preview_choice"
    assert r1["recommendation"]["review"]["labels"] == ["フクロウ", "カピバラ", "猫"]
    assert r1["planned_tap"] is not None
    assert r1["planned_tap"]["label"] == "フクロウ"

    # Tap 2 (preview -> next choice): selecting フクロウ with masterdata tooltip advances to カピバラ.
    master = produce.produce_master.load_hajime_legend()
    cost80_tip = next(
        r["text"].replace(" / ", " ")
        for r in master["events"]["suggestions"]
        if r.get("kind") == "activity"
        and "-final-" in r.get("id", "")
        and r.get("plan") in (None, st.resolve_plan())
        and r.get("p_point_cost") == 80
    )
    st.history.append(r1)
    raw2 = copy.deepcopy(raw)
    raw2["elements"] = [el for el in raw2["elements"] if el.get("text") != "P -80"]
    for el in raw2["elements"]:
        if el.get("kind") == "button" and el.get("text") == "フクロウ":
            el["state"] = "primary"
    raw2["elements"].append(
        {"kind": "button", "box": [0.08, 0.405, 0.84, 0.055], "text": cost80_tip, "score": 0.99, "state": "secondary"}
    )
    r2 = produce.scout_scene(raw2, st)
    assert r2["recommendation"]["action"] == "preview_choice"
    assert r2["recommendation"]["choice"] == "カピバラ"
    assert r2["planned_tap"] is not None
    assert r2["planned_tap"]["label"] == "カピバラ"


def test_wave72z_short_primary_choice_preserves_restored_target_and_raw_tap(state):
    """`_reconcile_short_primary_choice()` keeps restored full label in `target`/`choice` while tapping raw OCR."""
    # Step 1: review all 3 normal choices so slot 0 is the verified winner and ready to confirm.
    state.history.append(produce.scout_scene(frame(), state))
    state.history.append(produce.scout_scene(frame(selected=0, tip=EFFECTS[0]), state))
    state.history.append(produce.scout_scene(frame(selected=1, tip=EFFECTS[1]), state))
    r4 = produce.scout_scene(frame(selected=2, tip=EFFECTS[2]), state)
    state.history.append(r4)
    win_idx = r4["recommendation"]["choice_index"]
    win_label = r4["recommendation"]["review"]["labels"][win_idx]

    # Step 2: on the confirm frame, the selected primary pill's OCR collapses to 1 char from its label.
    collapsed_char = win_label[-1]
    collapsed_labels = list(LABELS)
    collapsed_labels[win_idx] = collapsed_char
    v = frame(selected=win_idx, tip=EFFECTS[win_idx], labels=collapsed_labels)
    res = produce.scout_scene(v, state)
    rec = res["recommendation"]
    assert rec["action"] == "confirm_choice"
    assert rec["choice_index"] == win_idx
    assert rec["choice"] == win_label
    win_row = next(r for r in rec["ranked"] if r["choice_index"] == win_idx)
    assert win_row["target"] == win_label
    assert res["planned_tap"] is not None
    assert res["planned_tap"]["label"] == collapsed_char


def _wave73e_activity_view(
    *,
    selected: int = 1,
    tip_button_text: str = "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得",
    nested_text: str | None = "やる気関係のスキルカードを選択して獲得",
    nested_box: tuple[float, float, float, float] = (0.1741, 0.4583, 0.713, 0.0208),
    cost_badge_text: str | None = "-80",
    extra_tip_button: bool = False,
) -> View:
    elements = [
        El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="おでかけ", state="secondary"),
        El(kind="button", box=(0.7333, 0.0292, 0.2222, 0.0917), text="審査基準 300", state="secondary"),
        El(kind="text", box=(0.4463, 0.05, 0.1519, 0.0281), text="22/31"),
        El(kind="text", box=(0.5093, 0.0823, 0.1019, 0.0302), text="150"),
        El(kind="button", box=(0.1407, 0.374, 0.7815, 0.125), text=tip_button_text, state="secondary"),
        El(kind="button", box=(0.0741, 0.5167, 0.8519, 0.0583), text="コンセプトカフェに", state="primary" if selected == 0 else "secondary"),
        El(kind="button", box=(0.0593, 0.5958, 0.8815, 0.0583), text="アイドルのライブに", state="primary" if selected == 1 else "secondary"),
        El(kind="button", box=(0.0741, 0.675, 0.8519, 0.0583), text="水石展に", state="primary" if selected == 2 else "secondary"),
        El(kind="button", box=(0.7889, 0.9187, 0.1741, 0.0375), text="早送り", state="primary"),
    ]
    if nested_text is not None:
        elements.append(El(kind="text", box=nested_box, text=nested_text))
    if cost_badge_text is not None:
        elements.append(El(kind="button", box=(0.8019, 0.5771, 0.1407, 0.0344), text=cost_badge_text, state="dim"))
    if extra_tip_button:
        elements.append(El(kind="button", box=(0.1407, 0.30, 0.7815, 0.06), text="最大体力の40%分回復", state="secondary"))
    return View(elements, ts=1)


def _wave73e_state(monkeypatch) -> produce.ProduceState:
    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))
    st = produce.ProduceState(
        run_id="wave73e-unit",
        week=5,
        plan="ロジック",
        family="motivation",
        stamina=22,
        max_stamina=31,
        p_points=150,
    )
    st.stats = dict(vo=233, da=566, vi=505)
    st.history.append({
        "screen": "event_choice",
        "recommendation": {
            "action": "preview_choice",
            "choice_index": 1,
            "review": {
                "week": 5,
                "plan": "ロジック",
                "labels": ["コンセプトカフェに", "アイドルのライブに", "水石展に"],
                "enabled": [True, True, True],
                "previews": [
                    "最大体力の40%分回復Pドリンク(SR以上)を選択して獲得好印象関係のスキルカードを選択して獲得",
                    None,
                    None,
                ],
                "expected": 1,
            },
        },
    })
    return st


def test_wave73e_split_tooltip_and_bare_activity_cost_badge(monkeypatch):
    """Fold nested tooltip text and strip masterdata-verified `-80` activity cost badge."""
    st = _wave73e_state(monkeypatch)
    report = produce.scout_scene(_wave73e_activity_view(), st)
    rec = report["recommendation"]
    assert report["screen"] == "event_choice"
    assert rec["action"] == "preview_choice"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "水石展に"
    row1 = next(r for r in rec["ranked"] if r["choice_index"] == 1)
    assert row1["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan2-get_card_play_aggressive"
    assert row1["score"] is not None


@pytest.mark.parametrize(
    "kwargs",
    [
        # Text outside tooltip button bounds must NOT be folded.
        {"nested_box": (0.1741, 0.78, 0.713, 0.0208)},
        # Mismatched cost badge (`-50` vs masterdata `80`) must NOT be stripped.
        {"cost_badge_text": "-50"},
        # Ambiguous multiple tooltip buttons must fail closed.
        {"extra_tip_button": True},
        # Pure numeric token inside tooltip box must NOT be folded as effect text.
        {"nested_text": "22/31"},
    ],
)
def test_wave73e_split_tooltip_and_cost_badge_fail_closed(monkeypatch, kwargs):
    """Reject out-of-box text, mismatched cost badges, ambiguous tooltip buttons, and numeric tokens."""
    st = _wave73e_state(monkeypatch)
    report = produce.scout_scene(_wave73e_activity_view(**kwargs), st)
    assert report["screen"] == "event_choice"
    assert report["recommendation"]["action"] == "wait_event_effects"
    assert report["planned_tap"] is None


def test_wave73e_saved_frame_paused30_replay(monkeypatch, tmp_path):
    """Replay live paused30 W5 おでかけ scene + restored Sena campaign state (tmp_path-isolated)."""
    import shutil
    from pathlib import Path
    from gk.agent import campaign_state
    from gk.agent.produce_guard import ProduceGuard

    scene_path = Path("/tmp/speedrun_paused30_scene.json")
    run_id = "20261230-191428-初-legend-十王星南_赤裸々_"
    data = CONFIG.data
    src_runs = data / "produce/runs"
    if not scene_path.is_file() or not (src_runs / f"{run_id}.jsonl").is_file():
        pytest.skip("requires live paused30 evidence and campaign log")
    monkeypatch.setenv("GK_DATA", str(data))

    iso_runs = tmp_path / "produce/runs"
    iso_runs.mkdir(parents=True)
    for ext in ("*.json", "*.jsonl"):
        for path in sorted(src_runs.glob(ext)):
            if path.stem <= run_id and "十王星南_赤裸々_" in path.stem:
                shutil.copy2(path, iso_runs / path.name)

    st = produce.ProduceState("wave73e-replay", idol="十王星南【赤裸々】", dry_run=False)
    campaign_state.restore(tmp_path, st, expected_id=run_id)
    raw = json.loads(scene_path.read_text())["payload"]
    v = View.parse(raw)

    report = produce.scout_scene(v, st)
    rec = report["recommendation"]
    assert report["screen"] == "event_choice"
    assert rec["action"] == "preview_choice"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "水石展に"
    by_idx = {r["choice_index"]: r for r in rec["ranked"]}
    assert by_idx[0]["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan2-get_review"
    assert by_idx[1]["matched_effect_id"] == "p_s_e_s-event-detail-produce_006-activity-early-plan2-get_card_play_aggressive"
    assert by_idx[1]["score"] is not None

    verdict = ProduceGuard().check_tap(v, report["planned_tap"]["label"], report["planned_tap"]["reason"])
    assert verdict["decision"] == "allow"


def test_wave73p_event_choice_icon_delimiter_prefix_unit_and_fail_closed():
    """Wave 73P: `<non-digit><closing-delim>` and 1-char-vs-icon-punct prefixes converge cleanly while semantic/numeric/opening-quote/1-char diffs fail closed."""
    from gk.agent import terminal

    for a, b, expected in (
        ("息 」トリ", "ßトリ", "トリ"),
        ("息」トリ", "トリ", "トリ"),
        ("息」トリ", "日」トリ", "トリ"),
        ("息』トリ", "ßトリ", "トリ"),
        ("鳥]トリ", "ßトリ", "トリ"),
        ("鳥|トリ", "トリ", "トリ"),
        ("嬰千秋楽", "ß千秋楽", "千秋楽"),
        ("嬰千秋楽", "千秋楽", "千秋楽"),
    ):
        assert produce._converge_choice_icon_prefix(a, b) == expected, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) == expected, (b, a)
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    assert produce._converge_choice_icon_prefix("赤にする", "日にする") is None
    assert produce._converge_choice_icon_prefix("日にする", "赤にする") is None

    for a, b in (
        ("赤にする", "青にする"),
        ("息「トリ", "トリ"),
        ("息「トリ", "ßトリ"),
        ("1)テスト", "テスト"),
        ("1)テスト", "ßテスト"),
        ("息」星", "ß星"),
        ("息」トリ", "青トリ"),
        ("息テスト", "青テスト"),
        ("金星", "水星"),
    ):
        assert produce._converge_choice_icon_prefix(a, b) is None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is None, (b, a)
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert not terminal._event_choice_labels_equivalent(b, a), (b, a)


def test_wave73p_saved_frame_paused41_replay_and_fail_closed(monkeypatch, tmp_path):
    """Wave 73P: tmp_path-isolated replay of W6 授業 paused41 (`["千秋楽", "息」トリ", "こけら落とし"]` -> `ßトリ` / `嬰千秋楽`)."""
    from dataclasses import replace
    from gk.agent.produce_guard import ProduceGuard

    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    paused41_payload = {
        "ms": 517,
        "size": [540, 960],
        "misses": 24,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0292, 0.2222, 0.0917], "text": "授業", "score": 1.0, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0292, 0.2222, 0.0917], "text": "審查基准 300", "score": 0.905, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.049, 0.1519, 0.0292], "text": "6", "score": 0.888, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "icon", "box": [0.2111, 0.1865, 0.1481, 0.1052], "text": "350", "score": 0.999},
            {"kind": "icon", "box": [0.4593, 0.2, 0.1222, 0.0906], "text": "311", "score": 1.0},
            {"kind": "button", "box": [0.1407, 0.4073, 0.7815, 0.0917], "text": "ボーカル上昇+150 やる気関係のスキルカードを選択して獲得", "score": 0.983, "fill": [246, 245, 245], "state": "secondary"},
            {"kind": "button", "box": [0.8259, 0.499, 0.1204, 0.0333], "text": "6", "score": 0.998, "fill": [76, 70, 71], "state": "dim"},
            {"kind": "button", "box": [0.0556, 0.5167, 0.8889, 0.0583], "text": "千秋楽", "score": 0.998, "fill": [242, 53, 132], "state": "primary"},
            {"kind": "button", "box": [0.0741, 0.5958, 0.8519, 0.0583], "text": "ßトリ", "score": 0.688, "fill": [213, 201, 194], "state": "secondary"},
            {"kind": "button", "box": [0.0741, 0.675, 0.8519, 0.0583], "text": "こけら落とし", "score": 1.0, "fill": [213, 196, 184], "state": "secondary"},
            {"kind": "button", "box": [0.7889, 0.9187, 0.1741, 0.0375], "text": "Ⅷ早送り", "score": 0.777, "fill": [233, 110, 31], "state": "primary"},
            {"kind": "text", "box": [0.4444, 0.049, 0.1556, 0.0302], "text": "31/31", "score": 0.996},
            {"kind": "text", "box": [0.5352, 0.0833, 0.0741, 0.0292], "text": "75", "score": 0.998},
            {"kind": "text", "box": [0.2111, 0.1427, 0.1352, 0.0302], "text": "+150", "score": 0.984},
            {"kind": "text", "box": [0.6833, 0.2573, 0.1185, 0.0333], "text": "500", "score": 0.997},
            {"kind": "text", "box": [0.6907, 0.6604, 0.2278, 0.026], "text": "国トラブル追加", "score": 0.747},
        ],
        "ts": 1798673046.6909268,
    }
    scene_file = tmp_path / "paused41_scene.json"
    scene_file.write_text(json.dumps({"topic": "scene", "payload": paused41_payload}, ensure_ascii=False), encoding="utf-8")
    step291_view = View.parse(json.loads(scene_file.read_text(encoding="utf-8"))["payload"])

    step290_view = View(
        [
            El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="授業", state="secondary"),
            El(kind="button", box=(0.7889, 0.9187, 0.1741, 0.0375), text="Ⅷ早送り", state="primary"),
            El(kind="button", box=(0.0741, 0.5167, 0.8519, 0.0583), text="千秋楽", state="secondary"),
            El(kind="button", box=(0.0741, 0.5958, 0.8519, 0.0583), text="息 」トリ", state="secondary"),
            El(kind="button", box=(0.0741, 0.675, 0.8519, 0.0583), text="こけら落とし", state="secondary"),
        ],
        1798672875.1,
    )

    st = produce.ProduceState(
        run_id="wave73p-replay",
        week=6,
        plan="ロジック",
        stamina=31,
        max_stamina=31,
        p_points=75,
        stats={"vo": 350, "da": 311, "vi": 489},
    )
    rep290 = produce.scout_scene(step290_view, st)
    assert rep290["recommendation"]["action"] == "preview_choice"
    assert rep290["recommendation"]["choice_index"] == 0
    assert rep290["recommendation"]["review"]["labels"] == ["千秋楽", "息」トリ", "こけら落とし"]
    st.history.append(rep290)

    # Step 291 (`ßトリ` with `千秋楽` selected) converges cleanly and advances to choice 1 (`ßトリ`).
    rep291 = produce.scout_scene(step291_view, st)
    rec291 = rep291["recommendation"]
    assert rep291["screen"] == "event_choice"
    assert rec291["action"] == "preview_choice"
    assert rec291["choice_index"] == 1
    assert rec291["review"]["labels"] == ["千秋楽", "トリ", "こけら落とし"]
    assert rec291["review"]["previews"][0] == "ボーカル上昇+150やる気関係のスキルカードを選択して獲得"
    assert rep291["planned_tap"] is not None
    assert rep291["planned_tap"]["label"] == "ßトリ"
    assert produce._anchored_tap(step291_view, rep291["planned_tap"])
    assert ProduceGuard().check_tap(step291_view, rep291["planned_tap"]["label"])["decision"] == "allow"

    # Step 292 variant (`嬰千秋楽` + `ßトリ`) also converges cleanly.
    step292_view = View(
        [replace(e, text="嬰千秋楽") if e.text == "千秋楽" else e for e in step291_view.elements],
        step291_view.ts + 1.0,
    )
    rep292 = produce.scout_scene(step292_view, st)
    assert rep292["recommendation"]["action"] == "preview_choice"
    assert rep292["recommendation"]["choice_index"] == 1
    assert rep292["recommendation"]["review"]["labels"] == ["千秋楽", "トリ", "こけら落とし"]
    assert rep292["planned_tap"] is not None and rep292["planned_tap"]["label"] == "ßトリ"

    # Fail-closed negative: genuine choice change (`青トリ` or `水星`) still stops safely.
    for changed in ("青トリ", "水星"):
        bad_view = View(
            [replace(e, text=changed) if e.text == "ßトリ" else e for e in step291_view.elements],
            step291_view.ts + 2.0,
        )
        rep_bad = produce.scout_scene(bad_view, st)
        assert rep_bad["recommendation"]["action"] == "wait_event_effects", changed
        assert rep_bad["recommendation"]["reason"] == "Event or selection changed unexpectedly", changed
        assert rep_bad["planned_tap"] is None, changed


def test_wave73w_event_choice_small_kana_prefix_and_truncation_unit_and_fail_closed():
    """Wave 73W: small/large kana + circular-icon prefix drift and frosted-pill right-tail truncation converge cleanly while semantic/numeric/negated/short diffs fail closed."""
    from gk.agent import ocr_norm, terminal

    assert ocr_norm.fold_small_kana("ァィゥェォャュョッぁぃぅぇぉゃゅょっ") == "アイウエオヤユヨツあいうえおやゆよつ"
    assert ocr_norm.fold_small_kana("がだぱ") == "がだぱ"

    for a, b, expected in (
        ("日アンノ・ドミニ", "県ァンノ・ドミニ", "アンノ・ドミニ"),
        ("日アンノ・ドミニ", "嬰ァンノ・ドミニ", "アンノ・ドミニ"),
        ("アンノ・ドミニ", "嬰ァンノ・ドミニ", "アンノ・ドミニ"),
        ("日アンノ・ドミニ", "日ァンノ・ドミニ", "日アンノ・ドミニ"),
        ("ファッション", "日ファッション", "ファッション"),
    ):
        assert produce._converge_choice_icon_prefix(a, b) == expected, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) == expected, (b, a)
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    for a, b, expected in (
        ("アシスタント・ディレクタ", "アシスタント", "アシスタント・ディレクタ"),
        ("アシスタント・ディレクター", "アシスタント・ディレクタ", "アシスタント・ディレクター"),
        ("ァシスタント・ディレクタ", "アシスタント", "アシスタント・ディレクタ"),
        ("ボーカル・ダンス", "ボーカル", "ボーカル・ダンス"),
    ):
        assert produce._converge_truncated_choice_label(a, b) == expected, (a, b)
        assert produce._converge_truncated_choice_label(b, a) == expected, (b, a)
        assert terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert terminal._event_choice_labels_equivalent(b, a), (b, a)

    for a, b in (
        ("がを選ぶ", "かを選ぶ"),
        ("だを選ぶ", "たを選ぶ"),
        ("白シャツを着る", "黒シャツを着る"),
        ("赤にする", "日にする"),
        ("月村さんとは", "月村さんとは?"),
    ):
        assert produce._converge_choice_icon_prefix(a, b) is None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is None, (b, a)
        assert produce._converge_truncated_choice_label(a, b) is None, (a, b)
        assert produce._converge_truncated_choice_label(b, a) is None, (b, a)

    for a, b in (
        ("選択肢1", "選択肢10"),
        ("ポイント10", "ポイント100"),
        ("カード強化", "カード強化+"),
        ("体力回復", "体力回復-"),
        ("プラン選択", "プラン選択A"),
        ("体力回復", "体力回復しない"),
        ("選択する", "選択するな"),
        ("はい", "はい、そうです"),
        ("休む", "休むことにする"),
        ("ボーカルの", "ボーカルの特別なレッスンを受ける"),
    ):
        assert produce._converge_choice_icon_prefix(a, b) is None, (a, b)
        assert produce._converge_choice_icon_prefix(b, a) is None, (b, a)
        assert produce._converge_truncated_choice_label(a, b) is None, (a, b)
        assert produce._converge_truncated_choice_label(b, a) is None, (b, a)
        assert not terminal._event_choice_labels_equivalent(a, b), (a, b)
        assert not terminal._event_choice_labels_equivalent(b, a), (b, a)


def test_wave73w_saved_frame_paused48_replay_and_fail_closed(monkeypatch, tmp_path):
    """Wave 73W: tmp_path-isolated replay of W6 授業 paused48 (`日 アンノ・ドミニ` -> `嬰ァンノ・ドミニ`/`県ァンノ・ドミニ`, `アシスタント・ディレクタ` -> `アシスタント`)."""
    from dataclasses import replace
    from gk.agent.produce_guard import ProduceGuard

    data = CONFIG.data
    if not (data / "master/produce_hajime_legend.json").exists():
        pytest.skip("requires produce-006 extract")
    monkeypatch.setenv("GK_DATA", str(data))

    paused48_payload = {
        "ms": 586,
        "size": [540, 960],
        "misses": 26,
        "elements": [
            {"kind": "button", "box": [0.0444, 0.0292, 0.2222, 0.0917], "text": "授業", "score": 1.0, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "button", "box": [0.7333, 0.0292, 0.2222, 0.0917], "text": "審查基準 300", "score": 0.932, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "button", "box": [0.2593, 0.049, 0.1519, 0.0292], "text": "6", "score": 0.848, "fill": [255, 255, 255], "state": "secondary"},
            {"kind": "button", "box": [0.6944, 0.2031, 0.0574, 0.0385], "text": "D", "score": 0.519, "fill": [255, 232, 173], "state": "secondary"},
            {"kind": "icon", "box": [0.2111, 0.1865, 0.1463, 0.1062], "text": "251", "score": 0.999},
            {"kind": "icon", "box": [0.4333, 0.1865, 0.1481, 0.1052], "text": "320", "score": 0.998},
            {"kind": "icon", "box": [0.6537, 0.1865, 0.15, 0.1052], "text": "620", "score": 0.999},
            {"kind": "button", "box": [0.1407, 0.4073, 0.7815, 0.0917], "text": "ボーカル上昇+150 やる気関係のスキルカードを選択して獲得", "score": 0.984, "fill": [244, 244, 244], "state": "secondary"},
            {"kind": "button", "box": [0.0556, 0.5167, 0.8889, 0.0583], "text": "嬰ァンノ・ドミニ", "score": 0.893, "fill": [242, 53, 132], "state": "primary"},
            {"kind": "button", "box": [0.0741, 0.5958, 0.8519, 0.0583], "text": "ßアフター・デス", "score": 0.956, "fill": [213, 195, 186], "state": "secondary"},
            {"kind": "button", "box": [0.0741, 0.675, 0.8519, 0.0583], "text": "アシスタント", "score": 0.991, "fill": [217, 196, 189], "state": "secondary"},
            {"kind": "button", "box": [0.7889, 0.9187, 0.1741, 0.0375], "text": "早送り", "score": 0.993, "fill": [232, 108, 16], "state": "primary"},
            {"kind": "text", "box": [0.4481, 0.049, 0.15, 0.0312], "text": "33/33", "score": 0.931},
            {"kind": "text", "box": [0.5389, 0.0844, 0.0741, 0.0281], "text": "70", "score": 0.996},
            {"kind": "text", "box": [0.213, 0.1427, 0.1333, 0.0302], "text": "+150", "score": 0.978},
            {"kind": "text", "box": [0.9056, 0.5062, 0.0315, 0.0187], "text": "6", "score": 0.996},
            {"kind": "text", "box": [0.7556, 0.5844, 0.1611, 0.0208], "text": "トラプル追加", "score": 0.919},
        ],
        "ts": 1798679812.5136237,
    }
    scene_file = tmp_path / "paused48_scene.json"
    scene_file.write_text(json.dumps({"topic": "scene", "payload": paused48_payload}, ensure_ascii=False), encoding="utf-8")
    step66_view = View.parse(json.loads(scene_file.read_text(encoding="utf-8"))["payload"])

    step65_view = View(
        [
            El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="授業", state="secondary"),
            El(kind="button", box=(0.7889, 0.9187, 0.1741, 0.0375), text="早送り", state="primary"),
            El(kind="button", box=(0.0741, 0.5167, 0.8519, 0.0583), text="日 アンノ・ドミニ", state="secondary"),
            El(kind="button", box=(0.0741, 0.5958, 0.8519, 0.0583), text="』アフター・デス", state="secondary"),
            El(kind="button", box=(0.0741, 0.675, 0.8519, 0.0583), text="アシスタント・ディレクタ", state="secondary"),
        ],
        1798679776.6,
    )

    st = produce.ProduceState(
        run_id="wave73w-replay",
        week=6,
        plan="ロジック",
        stamina=33,
        max_stamina=33,
        p_points=70,
        stats={"vo": 251, "da": 320, "vi": 620},
    )
    rep65 = produce.scout_scene(step65_view, st)
    assert rep65["recommendation"]["action"] == "preview_choice"
    assert rep65["recommendation"]["choice_index"] == 0
    assert rep65["recommendation"]["review"]["labels"] == ["日アンノ・ドミニ", "』アフター・デス", "アシスタント・ディレクタ"]
    st.history.append(rep65)

    # Step 66 (`嬰ァンノ・ドミニ` + `ßアフター・デス` + truncated `アシスタント`) converges cleanly and advances to choice 1.
    rep66 = produce.scout_scene(step66_view, st)
    rec66 = rep66["recommendation"]
    assert rep66["screen"] == "event_choice"
    assert rec66["action"] == "preview_choice"
    assert rec66["choice_index"] == 1
    assert rec66["review"]["labels"] == ["アンノ・ドミニ", "アフター・デス", "アシスタント・ディレクタ"]
    assert rec66["ranked"][0]["effect_source"] == "master"
    assert rec66["ranked"][0]["score"] is not None
    assert rep66["planned_tap"] is not None
    assert rep66["planned_tap"]["label"] == "ßアフター・デス"
    assert produce._anchored_tap(step66_view, rep66["planned_tap"])
    assert ProduceGuard().check_tap(step66_view, rep66["planned_tap"]["label"], rep66["planned_tap"]["reason"])["decision"] == "allow"

    # Step 68 variant (`県ァンノ・ドミニ` + truncated `アシスタント`) also converges cleanly.
    step68_view = View(
        [replace(e, text="県ァンノ・ドミニ") if e.text == "嬰ァンノ・ドミニ" else e for e in step66_view.elements],
        step66_view.ts + 1.0,
    )
    rep68 = produce.scout_scene(step68_view, st)
    assert rep68["recommendation"]["action"] == "preview_choice"
    assert rep68["recommendation"]["choice_index"] == 1
    assert rep68["recommendation"]["review"]["labels"] == ["アンノ・ドミニ", "アフター・デス", "アシスタント・ディレクタ"]

    # Step 70 continuation: after tapping choice 1, choice 0 unselects back to `日 アンノ・ドミニ` without breaking review.
    st.history.append(rep66)
    step70_view = View(
        [
            El(kind="button", box=(0.0444, 0.0292, 0.2222, 0.0917), text="授業", state="secondary"),
            El(kind="button", box=(0.7889, 0.9187, 0.1741, 0.0375), text="早送り", state="primary"),
            El(kind="button", box=(0.1407, 0.4864, 0.7815, 0.0917), text="ダンス上昇+150 やる気関係のスキルカードを選択して獲得", state="secondary"),
            El(kind="button", box=(0.0741, 0.5167, 0.8519, 0.0583), text="日 アンノ・ドミニ", state="secondary"),
            El(kind="button", box=(0.0556, 0.5958, 0.8889, 0.0583), text="ßアフター・デス", state="primary"),
            El(kind="button", box=(0.0741, 0.675, 0.8519, 0.0583), text="アシスタント", state="secondary"),
        ],
        step66_view.ts + 2.0,
    )
    rep70 = produce.scout_scene(step70_view, st)
    assert rep70["recommendation"]["action"] == "preview_choice"
    assert rep70["recommendation"]["choice_index"] == 2
    assert rep70["recommendation"]["review"]["labels"] == ["アンノ・ドミニ", "アフター・デス", "アシスタント・ディレクタ"]
    assert rep70["planned_tap"] is not None and rep70["planned_tap"]["label"] == "アシスタント"

    # Fail-closed negatives against step 65 prior: genuine change, numeric/sign/negated/short tail, or zero matched siblings.
    st.history.pop()
    for bad_choice2 in ("別の選択肢", "アシスタント1", "アシスタント+", "アシスタントしない", "アシス"):
        bad_view = View(
            [replace(e, text=bad_choice2) if e.text == "アシスタント" else e for e in step66_view.elements],
            step66_view.ts + 3.0,
        )
        rep_bad = produce.scout_scene(bad_view, st)
        assert rep_bad["recommendation"]["action"] == "wait_event_effects", bad_choice2
        assert rep_bad["recommendation"]["reason"] == "Event or selection changed unexpectedly", bad_choice2
        assert rep_bad["planned_tap"] is None, bad_choice2

    all_different_view = View(
        [
            replace(e, text="全く別の選択肢A") if e.text == "嬰ァンノ・ドミニ" else (
                replace(e, text="全く別の選択肢B") if e.text == "ßアフター・デス" else e
            )
            for e in step66_view.elements
        ],
        step66_view.ts + 4.0,
    )
    rep_zero_siblings = produce.scout_scene(all_different_view, st)
    assert rep_zero_siblings["recommendation"]["action"] == "wait_event_effects"
    assert rep_zero_siblings["recommendation"]["reason"] == "Event or selection changed unexpectedly"
    assert rep_zero_siblings["planned_tap"] is None
