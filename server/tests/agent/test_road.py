"""アイドルへの道 readers: the pure parsing parts, on OCR elements shaped like the live screens'."""
import random
from itertools import chain, repeat
from unittest.mock import AsyncMock, create_autospec

import pytest

from gk.agent import road
from gk.agent.road import wait_ready as real_wait_ready
from gk.exam import sim

DECK = ["本番前夜", "鮮やかに咲く花+", "幸せのおまじない+", "手拍子", "手拍子+", "POW!+", "輝くキミへ"]


def scripted_wait_ready(huds):
    """Validate calls against the real signature and report battle end once the HUDs run out."""
    return create_autospec(real_wait_ready, side_effect=chain(huds, repeat(None)))


# The state-machine tests stub the click transport. Image-target tests exercise the real resolvers.
def mock_card_transport(monkeypatch):
    async def confirm(r, x, meant):
        await r.poke(x, 748)

    async def clear(r):
        await r.poke(220, 280)

    async def motion(r, x, **kwargs):
        return 748, 362

    monkeypatch.setattr(road, "_confirm_lift", confirm)
    monkeypatch.setattr(road, "_deselect_lift", clear)
    monkeypatch.setattr(road, "_card_motion", motion)


def el(text, x, y, w=80, h=24):
    return {"text": text, "box": (x, y, w, h)}


def test_split_names_runs_two_labels_together():
    assert road.split_names("鮮やかに咲く花幸せのおまじない+", DECK) == ["鮮やかに咲く花+", "幸せのおまじない+"]


def test_read_hand_splits_cut_off_labels_of_a_crowded_hand():
    deck = ["シュプレヒコール+", "立ち位置チェック+", "リアクションの基本", "スリリング+", "花萌ゆ季節+", "存在感+", "眠気"]
    hand = road.read_hand([{"text": "シプレヒリクションスリリン花萌季立ち位置チェック", "box": (13, 818, 520, 30)}], deck)
    assert [n for n, _ in hand] == ["シュプレヒコール+", "リアクションの基本", "スリリング+", "花萌ゆ季節+", "立ち位置チェック+"]
    for (_, x), want in zip(hand, (60, 155, 245, 340, 455)):  # the cards' centres on screen
        assert abs(x - want) < 30


def test_read_hand_places_a_label_whose_box_ran_left_by_its_right_edge():
    hand = road.read_hand([{"text": "SELECT", "box": (153, 824, 74, 29)},
                           {"text": "振る舞いの基本", "box": (230, 815, 185, 40)}], ["覚醒", "振る舞いの基本"])
    assert [n for n, _ in hand] == ["振る舞いの基本"] and abs(hand[0][1] - 350) < 15


def test_read_hand_splits_a_merged_box_by_length():
    hand = road.read_hand([el("本番前夜", 45, 824, 68), el("鮮やかに咲く花幸せのおまじない+", 280, 824, 240)], DECK)
    assert [n for n, _ in hand] == ["本番前夜", "鮮やかに咲く花+", "幸せのおまじない+"]
    assert hand[1][1] < hand[2][1]


def test_customised_takes_the_battle_numbers():
    entry = {"name": "手拍子+", "effects": ["好印象の200％分パラメータ上昇"]}
    got = road.customised(entry, "好印象の270%分スコア上昇試験・ステージ中1回")
    assert got["source"] == "read"
    assert got["effects"] == [{"kind": "value", "line": "好印象の200％分パラメータ上昇", "to": "好印象の270%分パラメータ上昇"}]
    assert road.customised(entry, "好印象の200%分スコア上昇試験・ステージ中1回") is None


def test_customised_reads_an_added_clause():
    entry = {"name": "テスト+", "effects": ["やる気消費4", "以降、スキルカード使用時、好印象の50％分パラメータ上昇"]}
    got = road.customised(entry, "やる気消費4🌟以降、スキルカード使用時、好印象の50%分スコア上昇・好印象+1試験・ステージ中1回")
    assert got["effects"] == [{"kind": "change", "line": "以降、スキルカード使用時、好印象の50％分パラメータ上昇",
                               "to": "以降、スキルカード使用時、好印象の50%分パラメータ上昇・好印象+1"}]


def test_customised_base_card_read_as_plus_is_not_custom():
    base = {"name": "テストドリーマ一", "effects": ["好印象+1"]}
    plus = {"name": "テストドリーマー+", "effects": ["好印象+4"]}
    assert road.customised(plus, "好印象+1試験・ステージ中1回", [base, plus]) is None


def test_clean_drops_icon_reads():
    assert road.clean("やる気+2・9スキルカード使用数追加+1") == "やる気+2・スキルカード使用数追加+1"
    assert road.clean("MM)メンタルスキルカード使用時") == "メンタルスキルカード使用時"


def test_parse_statuses():
    page = [el("好印象", 104, 46), el("おすすめ効果", 175, 50), el("33ターン", 105, 73),
            el("パラメータ上昇量減少", 106, 213, 214, 26), el("20%", 104, 238, 59, 27), el("1ターン", 167, 241)]
    st = road.parse_statuses([page])
    assert st["好印象"]["n"] == 33
    assert st["パラメータ上昇量減少"]["pct"] == 20 and st["パラメータ上昇量減少"]["turns"] == 1


def test_parse_schedule_orders_event_text_by_line():
    page = [el("現在1ターン目", 40, 100), el("3位以上で合格", 40, 128), el("346% 1129% 1905%", 60, 170, 420, 30),
            el("9ターン後", 48, 240), el("ビジュアル", 190, 240),
            el("スコアが6900未満の場合、", 125, 285, 220), el("不調4ターン", 380, 285, 100),
            el("10ターン後", 48, 395), el("ボーカル", 190, 395)]
    s = road.parse_schedule([page])
    assert s["current"] == 1 and s["pass_rank"] == 3
    assert s["pct"] == {"vo": 346, "da": 1129, "vi": 1905}
    assert s["later"] == {9: "vi", 10: "vo"}
    assert s["events"][9] == "スコアが6900未満の場合、不調4ターン"


def test_parse_schedule_infers_a_lost_turn_number():
    page = [el("ターン後", 48, 240), el("ボーカル", 190, 240),
            el("2ターン後", 48, 395), el("ビジュアル", 190, 395),
            el("8ターン後", 48, 550), el("ダンス", 190, 550),  # misread 「3」
            el("4ターン後", 48, 705), el("ボーカル", 190, 705)]
    assert road.parse_schedule([page])["later"] == {1: "vo", 2: "vi", 3: "da", 4: "vo"}


def test_parse_items_excludes_challenge_summary_before_loose_matching():
    for header in ("通常・SPレッスン上限", "通常・ＳＰレッスン上限 合計 ＋90", "通常SPレッスン上限"):
        page = [el(header, 147, 100, 200), el("未知のお守り", 147, 160, 120),
                el("通常・SPレッスン上限+30", 202, 190, 240), el("メイクアップミラー", 147, 260, 220)]
        assert road.parse_items([page], ["メイクアップミラー"]) == {
            "未知のお守り": "通常・SPレッスン上限+30", "メイクアップミラー": ""}


def test_parse_items_with_a_name_not_in_the_catalogue():
    page = [el("すべてを超えた先へ", 147, 100, 200, 28), el("試験・ステージ開始時、", 147, 130, 200),
            el("スコア上昇量減少20%(4ターン)", 210, 160, 260),
            el("初星ライト(オレンジ)", 147, 460, 200, 28), el("MM)メンタルスキルカード使用時、直前に", 150, 490, 300),
            el("好印象+4", 210, 575)]
    items = road.parse_items([page], ["すべてを超えた先へ"])
    assert items["すべてを超えた先へ"] == "試験・ステージ開始時、スコア上昇量減少20%(4ターン)"
    assert items["初星ライト(オレンジ)"] == "メンタルスキルカード使用時、直前に好印象+4"


def test_parse_schedule_keeps_the_whole_event_and_drops_the_type_word():
    """A row at the foot of one page is cut off; the next page (scrolled) shows it whole."""
    top = [el("1ターン後", 48, 240), el("ボーカル", 190, 240),
           el("ボーカルボーカル集中が17以上の場合、除外にあるスキル", 125, 285, 300)]
    whole = [el("1ターン後", 48, 100), el("ボーカル", 190, 100),
             el("ボーカル集中が17以上の場合、除外にあるスキル", 125, 145, 300),
             el("カードを山札の一番下に移動", 125, 170, 200),
             el("2ターン後", 48, 255), el("ビジュアル", 190, 255),
             el("ビジュアルターンなら、固定元気+2", 125, 300, 300)]
    ev = road.parse_schedule([top, whole])["events"]
    assert ev[1] == "集中が17以上の場合、除外にあるスキルカードを山札の一番下に移動"
    assert ev[2] == "ビジュアルターンなら、固定元気+2"


def test_parse_schedule_keeps_an_event_on_its_own_row():
    page1 = [el("14ターン後", 48, 314), el("ボーカル", 190, 314),
             el("集中が12以下の場合、不調5ターン", 200, 424, 260),  # 15ターン後 (y 376) unseen on this page
             el("16ターン後", 48, 532), el("ボーカル", 190, 532)]
    page2 = [el("15ターン後", 48, 200), el("ボーカル", 190, 200), el("集中が12以下の場合、不調5ターン", 200, 248, 260),
             el("16ターン後", 48, 356), el("ボーカル", 190, 356)]
    assert road.parse_schedule([page1, page2])["events"] == {15: "集中が12以下の場合、不調5ターン"}


def test_which_landed_follows_the_card_the_tap_played():
    """Stage 19 T11: the agent meant リアクションの基本, the game played コール&レスポンス+ beside it (the
    turn's last play, so the next read is turn 12's start: score 53328 from 20413)."""
    import random

    from gk.exam import sim
    from gk.exam.effects import load_cards

    lib = load_cards()
    names = ["表情の基本", "リアクションの基本", "コール&レスポンス+"]
    s = sim.new_state([lib[n] for n in names] + [lib["表情の基本"]] * 6, [34.83] * 11 + [12.73] * 9, 36,
                      random.Random(0), lib=lib, start=False)
    s.turn, s.hand, s.deck = 11, [0, 1, 2], list(range(3, 9))
    s.score, s.focus, s.good, s.genki, s.stamina, s.meta = 20413, 67, 11, 36, 29, sim.META_SHOW
    s.pct = {"score_boost": ((100, None),), "boost_focus": ((20, 2),)}
    hud = {"score": 53328, "hp": 29, "genki": None}
    st = {"集中": {"n": 67}, "好調": {"turns": 10}}
    assert road.which_landed(s, 1, hud, st, 1) == 2
    # the read agrees with the card meant: it stays
    meant = s.copy()
    sim.apply(meant, 1, random.Random(0))
    assert road.which_landed(s, 1, {"score": meant.score, "hp": meant.stamina, "genki": None}, None, 0) == 1


def test_sequence_heads_fixes_a_misread_first_header():
    assert [k for _, k in road.sequence_heads([(100, 1), (200, 3), (300, 4)])] == [2, 3, 4]
    assert [k for _, k in road.sequence_heads([(100, None), (200, None), (300, 3)])] == [1, 2, 3]


def test_rival_columns_skip_ours_and_the_divider():
    import numpy as np

    f = np.zeros((960, 540, 3), np.uint8)
    for x in (328, 329, 330, 443, 533):  # the 3rd/4th divider, then our frame as 6th
        f[12:118, x] = 255
    assert road.rival_columns(f) == [(166, 219), (219, 272), (272, 325), (332, 386), (386, 441)]
    f = np.zeros((960, 540, 3), np.uint8)
    for x in (166, 257, 371):  # ours 1st: the divider moves right
        f[12:118, x] = 255
    assert len(road.rival_columns(f)) == 5 and road.rival_columns(f)[0][0] >= 259


def test_setup_event_icons():
    import cv2
    import numpy as np

    f = np.full((960, 540, 3), 255, np.uint8)
    for x in (306, 362):
        cv2.circle(f, (x, 57), 20, (230, 160, 30), -1)
    assert road.setup_event_icons(f) == [(306, 57), (362, 57)]


def test_parse_setup_events_by_turn_header():
    page = [el("応援", 40, 200), el("1ターン目", 60, 240), el("以降、アクティブスキルカード使用後、", 60, 270, 300),
            el("スランプ2ターン", 60, 296, 200), el("3ターン目", 60, 340),
            el("集中が6以上の場合、以降、ターン開始後、スキルカードを引く", 60, 370, 400)]
    got = road.parse_setup_events([page])
    assert got == {1: "以降、アクティブスキルカード使用後、スランプ2ターン",
                   3: "集中が6以上の場合、以降、ターン開始後、スキルカードを引く"}


def test_merge_setup_events_fills_turn_one_and_keeps_the_schedule():
    events = {3: "集中が6以上の場合、以降、ターン開始後、スキルカードを引く"}
    setup = {1: "以降、アクティブスキルカード使用後、スランプ2ターン", 3: "全然違うイベントのテキスト"}
    got, notes = road.merge_setup_events(events, setup, 1)
    assert got[1].startswith("以降") and got[3] == events[3]
    assert any("T1 from the setup" in n for n in notes) and any("T3 schedule" in n for n in notes)


def test_rivals_target_beats_every_result_seen():
    seen = [{"rivals": [64495, 48919, 33772, 16947, 16935]}, {"rivals": [64800, 48000, 33000, 16000, 15000]}]
    assert road.rivals_target(seen) == 64801
    assert road.rivals_target(seen, 3) == 33773
    assert road.rivals_target([]) is None


STAGE25_REF = {"rivals": [{"place": 1, "min": 490267, "max": 492267}, {"place": 2, "min": 349905, "max": 351905},
                          {"place": 3, "min": 209543, "max": 211543}, {"place": 4, "min": 104272, "max": 106272},
                          {"place": 5, "min": 104272, "max": 106272}], "target": 492268}


def test_stage_target_takes_the_read_only_when_master_agrees():
    # 氷渡香名江 stage 25 (2026-12-10): a result read 491,263 / 350,818 / 550 made the rank-3 target 551
    seen = [{"ours": None, "rivals": [491263, 350818, 550]}]
    assert road.stage_target(road.rivals_target(seen, 3), STAGE25_REF, 3) == (211544, "master")
    assert road.stage_target(road.rivals_target(seen, 1), STAGE25_REF, 1) == (491264, "read")
    assert road.stage_target(None, STAGE25_REF, 1) == (492268, "master")  # no result seen yet
    assert road.stage_target(492269, STAGE25_REF, 1) == (492268, "master")  # above every 1st master allows
    assert road.stage_target(551, None, 3) == (551, "read")  # no master data: the read stands
    assert road.stage_target(None, None, 1) == (None, "none")


def test_result_scores_finds_our_row():
    from gk.agent.scene import El, View

    rows = [("64,495Pt", 0.30), ("48,919pt", 0.41), ("33,772Pt", 0.52), ("16,947Pt", 0.63), ("16,935Pt", 0.75),
            ("12,000Pt", 0.86)]
    els = [El("text", (0.3, y, 0.17, 0.028), t) for t, y in rows]
    ours, others = road.result_scores(View(els + [El("button", (0.85, 0.858, 0.1, 0.03), "ログ")], 0))
    assert ours == 12000 and others == [64495, 48919, 33772, 16947, 16935]
    ours, others = road.result_scores(View(els, 0), hint=11800)  # ログ not read: the mirror's score picks ours
    assert ours == 12000 and len(others) == 5
    ours, others = road.result_scores(View(els[:5], 0))  # our row under the buttons
    assert ours is None and others[0] == 64495


def test_parse_schedule_drops_a_cut_off_copy_above():
    page = [el("9ターン後", 48, 200), el("ボーカル", 190, 200), el("集中が27以上の場合、4ターン後、次に", 200, 248, 260),
            el("10ターン後", 48, 356), el("ビジュアル", 190, 356),
            el("集中が27以上の場合、4ターン後、次に使用するアクティブスキルカードの効果をもう1回発動", 200, 404, 260)]
    assert list(road.parse_schedule([page])["events"]) == [10]


def test_parse_schedule_drops_a_noisy_cut_off_copy():
    page = [el("9ターン後", 48, 200), el("ボーカル", 190, 200), el("`集中が27以上の場合、4夕ーン後、次に", 200, 248, 260),
            el("10ターン後", 48, 356), el("ビジュアル", 190, 356),
            el("集中が27以上の場合、4ターン後、次に`使用するアクティブスキルカードの効果をもう1回発動(10回)", 200, 404, 260)]
    assert list(road.parse_schedule([page])["events"]) == [10]


def test_loose_name_rejects_effect_lines():
    from gk.agent.road import loose_name
    assert loose_name("初星オブジェ(銀)")
    assert not loose_name("眠気を捨札に生成")
    assert not loose_name("トラブルカードを除外に移動")


def test_idol_name_takes_ocr_fragments():
    assert road.idol_name("麻央") == "有村麻央"
    assert road.idol_name("葛城リ") == "葛城リーリヤ"
    assert road.idol_name("永渡香名江") == "氷渡香名江"
    assert road.idol_name("花海") is None  # 咲季 or 佑芽
    assert road.idol_name("29/81") is None


def test_road_cards_reads_cleared_stage_and_stars():
    from gk.agent.scene import View

    px = lambda t, x, y, w=80, h=24, kind="text": {"kind": kind, "text": t,  # noqa: E731
                                                  "box": ((x - w / 2) / 540, (y - h / 2) / 960, w / 540, h / 960)}
    v = View.parse({"ts": 0, "elements": [
        px("STAGE10", 102, 497, kind="button"), px("花海咲季", 102, 655), px("29/81", 130, 700),
        px("STAGE -", 271, 544, kind="button"), px("紫雲清夏", 271, 703), px("0/81", 290, 748),
        px("STAGE 24", 439, 622, kind="button"), px("氷渡香名江", 439, 780)]})
    got = road.road_cards(v)
    assert got["花海咲季"] == {"cleared": 10, "stars": 29, "locked": False}
    assert got["紫雲清夏"]["locked"] and got["紫雲清夏"]["cleared"] is None
    assert got["氷渡香名江"] == {"cleared": 24, "stars": None, "locked": False}


def test_parse_piles_drops_an_empty_piles_copy_of_the_tail_above():
    names = ["私がスター", "イメトレ", "リズミカル", "手拍子+"]
    page1 = [el("山札(4)", 40, 100), el("手拍子+", 140, 160), el("私がスター", 140, 260), el("イメトレ", 140, 360),
             el("リズミカル", 140, 460)]
    page2 = [el("除外(0)", 40, 100), el("私がスター", 140, 160), el("イメトレ", 140, 260), el("リズミカル", 140, 360)]
    got = road.parse_piles([page1, page2], names)
    assert got["山札"] == ["手拍子+", "私がスター", "イメトレ", "リズミカル"]
    assert got["除外"] == []


def test_selected_stage_with_unread_number():
    from gk.agent.road import selected_stage
    from gk.agent.scene import El, View
    els = [El("text", (0.5, 0.32, 0.09, 0.04), "25"), El("text", (0.6, 0.51, 0.1, 0.02), "STAGE"),
           El("button", (0.48, 0.74, 0.35, 0.06), "挑戦する"), El("text", (0.51, 0.85, 0.1, 0.04), "23")]
    assert selected_stage(View(els, 0)) == 24


def test_status_check_due():
    from gk.agent.road import status_check_due
    from gk.exam import sim

    s = sim.State.__new__(sim.State)
    s.stamina, s.genki, s.score = 30, 5, 1000
    hud = {"hp": 30, "genki": 5, "score": 1010}
    assert status_check_due(s, hud, 6, set(), 4, None) == ""
    assert status_check_due(s, hud, 6, {6}, 4, None) == "stage event"
    # Modeled gimmick (not partial) with verified matching scalars skips redundant T+1 status read.
    assert status_check_due(s, hud, 7, {6}, 4, None) == ""
    assert status_check_due(s, hud, 7, {6}, 4, None, partial=True) == "stage event"
    assert status_check_due(s, {**hud, "score": None}, 7, {6}, 4, None) == "stage event"
    assert status_check_due(s, {**hud, "hp": 28}, 7, {6}, 4, None).startswith("体力")
    assert status_check_due(s, hud, 8, set(), 4, None) == ""
    assert status_check_due(s, hud, 9, set(), 4, None) == ""
    assert status_check_due(s, hud, 10, set(), 4, None) == ""
    assert status_check_due(s, hud, 11, set(), 4, None) == ""
    assert status_check_due(s, hud, 12, set(), 4, None) == "periodic check"
    assert status_check_due(s, hud, 8, set(), 4, None, partial=True) == "periodic check"
    assert status_check_due(s, {**hud, "score": None}, 8, set(), 4, None) == "periodic check"
    assert status_check_due(s, {**hud, "hp": 28}, 6, set(), 4, None).startswith("体力")
    assert status_check_due(s, {**hud, "genki": 7}, 6, set(), 4, None).startswith("元気")
    assert status_check_due(s, {**hud, "score": 1200}, 6, set(), 4, None).startswith("score")
    assert status_check_due(s, hud, 6, set(), 4, {"meant": "a"}) == "misplay"


def test_choice_tile_maps_an_option_to_the_popup_tile():
    from gk.agent.road import choice_tile
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    a, b = mk("a", ["パラメータ+1"]), mk("b", ["パラメータ+2"])
    s, _ = state((a, b, a, b))
    s.hand = [1, 0, 3]   # the hud's order; playing 0 leaves tiles [1, 3]
    assert choice_tile(s, 0, sim.option_key(s, 3)) == 0
    s.mods[3] = (5, 0, 0, 0)
    assert choice_tile(s, 0, sim.option_key(s, 3)) == 1
    assert choice_tile(s, 0, None) is None
    assert choice_tile(s, 0, ("missing", (0, 0, 0, 0))) == 0
    assert choice_tile(None, None, ("b", (0, 0, 0, 0))) == 0


def test_tile_answers_reads_the_taps_for_the_card_that_played():
    from gk.agent.road import choice_tile, tile_answers
    from gk.exam import sim
    from tests.exam.test_sim import mk, state

    x, y, z = mk("x", ["パラメータ+1"]), mk("y", ["パラメータ+2"]), mk("z", ["パラメータ+3"])
    s, _ = state((x, y, z))
    s.hand = [0, 1, 2]
    k = choice_tile(s, 0, sim.option_key(s, 1))   # meant x, copy y: tile 0 of [y, z]
    assert tile_answers(s, 0, [k]) == (sim.option_key(s, 1),)
    assert tile_answers(s, 2, [k]) == (sim.option_key(s, 0),)
    assert tile_answers(s, 0, [None]) == (None,)
    assert tile_answers(s, 0, [5])[0] not in (None, sim.option_key(s, 1), sim.option_key(s, 2))


def test_trace_replays_take_a_misplays_popup_answers():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from fidelity import answers

    row = {"play": "x", "choices": [["copy_hand_bottom", "y"]]}
    assert answers(row, None) == ("y",)
    assert answers({"play": "x", "choices": [["copy_hand_bottom", "なし"]]}, None) == (None,)
    mis = {"misplay": {"meant": "x", "played": "z", "choices": [["copy_hand_bottom", "x"]]}}
    assert answers(row, mis) == ("x",)
    assert answers(row, {"misplay": {"meant": "x", "played": "z"}}) == ("y",)


def test_customised_rejects_glued_digits():
    from gk.agent.road import customised
    e = {"name": "表情の基本", "effects": ["元気+1", "集中+2"]}
    assert customised(e, "元気+1集中+217061567") is None
    assert customised(e, "元気+1集中+3")["effects"] == [{"kind": "value", "line": "集中+2", "to": "集中+3"}]


def test_results_ranking():
    from gk.agent.road import results_ranking
    from gk.agent.scene import El, View
    els = [El("button", (0.24, 0.24, 0.43, 0.1), "葛城リーリヤ 211,104Pt"), El("button", (0.67, 0.24, 0.29, 0.1), "ログ"),
           El("text", (0.29, 0.41, 0.2, 0.03), "148,958Pt"), El("text", (0.3, 0.52, 0.2, 0.03), "104,682Pt")]
    assert results_ranking(View(els, 0))
    assert not results_ranking(View(els[1:2], 0))


def test_items_limit_moves_back():
    from gk.agent import road
    orig = road.join_pages
    road.join_pages = lambda _: [("entry", "A", "ターン終了時、好印象1.5倍", True),
                                 ("entry", "B", "(試験・ステージ内1回)ダンスターンなら、ターン開始時、固定元気+2", True)]
    try:
        out = road.parse_items([[]], [])
    finally:
        road.join_pages = orig
    assert out["A"].endswith("(試験・ステージ内1回)") and out["B"].startswith("ダンスターンなら")


def test_picker_slot():
    from gk.agent.road import picker_slot
    assert [picker_slot(x) for x in ("メイン決定", "イン決定", "サブ1決定", "サブ2決定", "サブ3決定")] == [0, 0, 1, 2, 3]


def test_snap_hand_puts_cards_on_their_label_strips():
    assert road.snap_hand([("a", 211), ("b", 469)], [188.5, 351.5]) == [("a", 188.5), ("b", 351.5)]
    assert road.snap_hand([("b", 270)], [350.5]) == [("b", 350.5)]
    assert road.snap_hand([], [188.5]) == []
    assert road.snap_hand([("a", 60), ("b", 155)], []) == [("a", 60), ("b", 155)]
    assert road.snap_hand([("a", 60), ("b", 155), ("c", 300), ("d", 455)], [440.0]) == [
        ("a", 60), ("b", 155), ("c", 300), ("d", 440.0)]
    assert road.snap_hand([("a", 188), ("眠気", 523)], [188.5]) == [("a", 188.5), ("眠気", 523)]  # no invented slot


def test_best_name_base_card_spelt_with_kanji_one():
    names = ["スタンドプレ一", "スタンドプレー+", "虹色ドリーマ一", "虹色ドリーマー+"]
    assert road.best_name("スタンドプレー", names)[0] == "スタンドプレ一"
    assert road.best_name("スタンドプレー+", names)[0] == "スタンドプレー+"
    assert road.best_name("虹色ドリーマー", names)[0] == "虹色ドリーマ一"


def test_known_idols_lists_unlocked_scouted_idols_then_other_road_data(tmp_path):
    import json
    road_dir = tmp_path / "road"
    for sub in ("scout", "stages", "traces", "memories"):
        (road_dir / sub).mkdir(parents=True)
    (road_dir / "scout" / "list.json").write_text(json.dumps({"idols": {
        "藤田ことね": {"locked": False}, "雨夜燕": {"locked": True}, "氷渡香名江": {"locked": False}}}))
    (road_dir / "stages" / "永渡香名江-24.json").write_text("{}")
    (road_dir / "stages" / "篠澤広-x.json").write_text("{}")
    (road_dir / "traces" / "有村麻央-10-1796778364.jsonl").write_text("")
    (road_dir / "memories" / "葛城リーリヤ.json").write_text("{}")
    assert road.known_idols(tmp_path) == ["藤田ことね", "氷渡香名江", "篠澤広", "葛城リーリヤ", "有村麻央"]
    assert road.known_idols(tmp_path / "none") == []


def stage25_result(rows: int, ts: float, cut_third: bool = False):
    """The 不合格 ranking of 氷渡香名江 stage 25 (2026-12-10, try 2) as OCR elements, its first `rows` rows in."""
    from gk.agent.scene import El, View

    pts = [("491,263 Pt", 0.31), ("350,818 Pt", 0.42), ("210,563 Pt", 0.535), ("203,813 Pt", 0.645),
           ("105,363 Pt", 0.757)]
    els = [El("text", (0.05, 0.13, 0.15, 0.04), "不合格")]
    els += [El("text", (0.3, y - 0.014, 0.18, 0.028), "550 Pt" if cut_third and i == 2 else t)
            for i, (t, y) in enumerate(pts[:rows])]
    if rows >= 4:
        els.append(El("button", (0.83, 0.615, 0.1, 0.03), "ログ"))
    els += [El("button", (0.03, 0.87, 0.25, 0.05), "再挑戦"), El("button", (0.33, 0.87, 0.35, 0.05), "一覧に戻る")]
    return View(els, ts)


class ResultRun:
    """A Run whose scenes come from a list, in order; the last stays on screen, and a wait that it does not
    satisfy fails as Run.scene's does."""

    def __init__(self, views):
        self.views, self.steps = list(views), []

    async def scene(self, want=lambda v: True, what="the screen", timeout=0.0):
        from gk.agent.actions import Failed

        while self.views:
            v = self.views.pop(0) if len(self.views) > 1 else self.views[0]
            if want(v):
                return v
            if len(self.views) == 1 and v is self.views[0]:
                break
        raise Failed(f"waited for {what}")

    async def step(self, text, level="info"):
        self.steps.append((level, text))


def test_settled_result_waits_for_the_ranking_to_stop_moving():
    import asyncio

    from gk.agent.scene import El, View

    title = View([El("text", (0.2, 0.7, 0.6, 0.08), "不合格")], 1)
    r = ResultRun([title, stage25_result(4, 2, cut_third=True), stage25_result(5, 3), stage25_result(5, 4)])
    v = asyncio.run(road.settled_result(r))
    assert v.ts == 4 and not r.steps
    assert road.pt_rows(v) == (491263, 350818, 210563, 203813, 105363)
    assert road.our_rank(v) == 4
    ours, others = road.result_scores(v)
    assert ours == 203813 and others == [491263, 350818, 210563, 105363]


def test_settled_result_falls_back_when_the_ranking_never_settles():
    import asyncio

    from gk.agent.scene import El, View

    r = ResultRun([stage25_result(4, 1, cut_third=True), stage25_result(5, 2)])
    assert asyncio.run(road.settled_result(r)).ts == 2 and r.steps[0][0] == "warn"
    title = View([El("text", (0.2, 0.7, 0.6, 0.08), "CLEAR")], 1)
    r = ResultRun([title])
    assert asyncio.run(road.settled_result(r)).find("CLEAR")


def test_only_a_held_dial_at_one_is_an_added_turn():
    assert road.held_dial_is_added_turn(1, 1)
    assert not road.held_dial_is_added_turn(5, 5)
    assert not road.held_dial_is_added_turn(2, 2)


def test_a_held_dial_with_the_next_turns_type_is_a_turn_change():
    s = sim.new_state([], [1.0] * 4, 30, random.Random(0), start=False)
    s.turn, s.turn_types = 2, ["vo", "da", "vi", "vi"]
    assert road.held_dial_shows_next_turn(s, "vi")
    assert not road.held_dial_shows_next_turn(s, "da")     # this turn's own type: the same turn
    assert not road.held_dial_shows_next_turn(s, None)
    s.turn = 3
    assert not road.held_dial_shows_next_turn(s, "vi")     # the next turn has the same type: no evidence


def test_refused_card_is_dropped_from_the_decision():
    """2026-12-10, 姫崎莉波 stage 16 T7: メンタルスキルカード使用不可 kept 私がスター from playing; the tap
    played nothing and the loop searched, picked and tapped it again for six minutes."""
    from gk.exam import search
    from gk.exam.effects import load_cards

    lib = load_cards()
    m = road.Mirror(["私がスター", "目線の基本", "ラブリーウインク"], [10.0] * 10, 30, lib)
    m.sync_hand(["私がスター", "目線の基本", "ラブリーウインク"])
    stats = search.Stats({0: (900.0, 10), 1: (800.0, 10), 2: (700.0, 10), sim.REST: (500.0, 10)})
    stats.value, stats.samples = {0: 900.0, 1: 800.0, 2: 700.0, sim.REST: 500.0}, {0: [900.0], 1: [800.0]}
    assert road.drop_refused(m.s, stats, {"私がスター": "the tap played nothing"}) == ["私がスター"]
    assert 0 not in stats and 0 not in stats.value and 0 not in stats.samples
    assert m.s.cards[search.best(stats)].name == "目線の基本"


def test_refusal_reason_reads_the_game_notice():
    assert road.refusal_reason(["SKIP", "体力が不足しています"]) == "体力が不足しています"
    assert road.refusal_reason(["私がスター", "スキルカード使用数追加+1"]) is None


def test_card_ban_statuses_sync_the_mirror():
    from gk.exam.effects import load_cards

    page = [el("スキルカード使用不可", 104, 46), el("2ターン", 105, 73)]
    st = road.parse_statuses([page])
    assert st["スキルカード使用不可"]["turns"] == 2  # a known status now, not 「unknown」
    m = road.Mirror(["私がスター"], [10.0] * 10, 30, load_cards())
    m.sync_status(st, 25, 5)
    assert not m.s.tbuff
    m.s.tbuff["no_mental"] = 1
    m.sync_status(st, 25, 5)
    assert m.s.tbuff["no_mental"] == 2
    m.sync_status({"メンタルスキルカード使用不可": {"turns": 1}}, 25, 5)
    assert m.s.tbuff["no_mental"] == 1


def test_hp_box_starts_right_of_the_heart_and_bounds_by_symmetry():
    import cv2
    import numpy as np

    # 1-digit HP shifts the yellow-green heart right to x=412..435; crop must start at 438 and stop before x=460
    f1 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f1, (412, 160), (435, 180), (40, 230, 60), -1)  # bright green in BGR
    box1 = road.hp_box(f1)
    assert box1 is not None and box1[0] == 438 and box1[1] == 156 and box1[3] == 28 and box1[0] + box1[2] <= 460
    # 2-digit HP shifts the heart left to x=405..427; crop starts at 430 and covers two digits (~36 px)
    f2 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f2, (405, 160), (427, 180), (40, 230, 60), -1)
    box2 = road.hp_box(f2)
    assert box2 is not None and box2[0] == 430 and 32 <= box2[2] <= 40
    # no heart: returns None so read_hud falls back to DIGITS["hp"]
    assert road.hp_box(np.full((960, 540, 3), 40, np.uint8)) is None


def test_plausible_hp_rejects_extra_digit_spikes():
    from gk.exam.effects import load_cards

    m = road.Mirror(["私がスター"], [10.0] * 10, 40, load_cards())
    m.s.stamina = 35
    assert road.plausible_hp(0, m.s) and road.plausible_hp(40, m.s)
    assert not road.plausible_hp(135, m.s) and not road.plausible_hp(250, m.s)
    assert not road.status_check_due(m.s, {"hp": 135, "genki": 0, "score": 0}, 2, set(), 1, None)
    m.sync_status(None, 135, None)
    assert m.s.stamina == 35
    m.sync_status(None, 28, None)
    assert m.s.stamina == 28


def test_shield_box_handles_bisected_two_digit_and_background_bleed():
    import cv2
    import numpy as np

    cyan = (255, 240, 60)  # BGR cyan (H≈90, S>80, V>170)
    # 1-digit shield: full 28x24 cyan block at (500, 133)
    f1 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f1, (500, 133), (527, 156), cyan, -1)
    assert road.shield_box(f1) == (497, 131, 34, 28)

    # 2-digit number (e.g. 20 or 32) bisects the cyan shield, leaving only a 6 px top cyan cap
    f2 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f2, (489, 134), (515, 139), cyan, -1)  # 27x6 top cap
    cv2.rectangle(f2, (496, 152), (508, 156), cyan, -1)  # small bottom tip
    assert road.shield_box(f2) == (486, 132, 33, 28)

    # Cyan stage background below the shield must not replace the shield or expand h into preview bubbles
    f3 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f3, (507, 133), (534, 156), cyan, -1)  # real shield
    cv2.rectangle(f3, (465, 138), (502, 167), cyan, -1)  # larger cyan background blob starting at y=138
    assert road.shield_box(f3) == (504, 131, 34, 28)

    # No shield returns None
    assert road.shield_box(np.full((960, 540, 3), 40, np.uint8)) is None


def test_plausible_genki_rejects_extra_digit_spikes_but_allows_real_gains():
    from gk.exam.effects import load_cards

    m = road.Mirror(["私がスター"], [10.0] * 10, 40, load_cards())
    m.s.genki, m.s.motivation = 32, 10
    # Live 藤田ことね S24 try 2 T7 misread: 32 -> 352 (and sibling 3X -> 35X, 22 -> 258)
    assert not road.plausible_genki(352, m.s)
    assert not road.plausible_genki(None, m.s) and not road.plausible_genki(-1, m.s)
    assert not road.status_check_due(m.s, {"hp": 40, "genki": 352, "score": 0}, 2, set(), 1, None)
    m.sync_status(None, None, 352)
    assert m.s.genki == 32
    g = road.turn_change_guess(m.s, {"hp": 40, "genki": 352, "score": 0, "turns_left": 9, "hand": []}, 10, False)
    assert g is not None and g.genki == 32

    # Normal update is accepted
    m.sync_status(None, None, 45)
    assert m.s.genki == 45

    # Legitimate huge やる気/元気 gains (100–999+) and drops to 0 stay accepted
    m.s.genki, m.s.motivation = 385, 72
    assert road.plausible_genki(687, m.s) and road.plausible_genki(0, m.s)
    m.sync_status(None, None, 687)
    assert m.s.genki == 687

    m.s.genki, m.s.motivation = 230, 49
    assert road.plausible_genki(565, m.s)

    m.s.genki, m.s.motivation = 74, 73
    assert road.plausible_genki(312, m.s)


def test_parse_setup_events_handles_ocr_headers_and_excludes_icons_and_footer():
    page = [
        el("1ターン目", 48, 196, 80, 24),
        el("心", 52, 260, 40, 40),  # left circular icon
        el("以降、スキルカードが除外に移動した時、眠気を山札の一番上に生成", 125, 250, 360, 24),
        el("2夕-目", 48, 340, 65, 24),
        el("+1", 52, 395, 42, 42),  # left +1 icon
        el("好印象が5以上の場合、スキルカード使用数追加+1", 125, 395, 360, 24),
        el("12タ-ン目", 48, 660, 95, 24),
        el("元気1.5倍", 125, 720, 120, 24),
        el("1", 46, 808, 16, 20),  # clipped top of 15ターン目 below card 12
        el("X閉じる", 190, 865, 160, 36),  # bottom modal close button
    ]
    got = road.parse_setup_events([page])
    assert got == {
        1: "以降、スキルカードが除外に移動した時、眠気を山札の一番上に生成",
        2: "好印象が5以上の場合、スキルカード使用数追加+1",
        12: "元気1.5倍",
    }


def test_rank_format_trace_feed_and_deals_across_objectives():
    """All four search objectives (including 3-tuple `target` stats) rank, format, trace, feed and explore cleanly."""
    import json

    from gk.exam import deals, search
    from gk.exam.compiler import compile_stage
    from gk.exam.effects import load_cards
    from gk.exam.live import LiveFeed
    from gk.exam.stage import stage_turns
    from gk.proto import envelope

    lib = load_cards()
    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    m = road.Mirror(deck, [10.0] * 6, 30, lib)
    m.sync_hand(["表情の基本", "目線の基本", "ラブリーウインク"])
    cfg = compile_stage({"deck": deck, "mults": {"vo": 10.0, "da": 10.0, "vi": 10.0}, "turns": ["vo"] * 6,
                         "stamina": 30, "events": {}, "items": []})
    feed = LiveFeed("road", cfg, stage_turns(cfg))
    deal = {"tries": [{"plays": [[1, "表情の基本"]], "score": 500}]}

    for obj, goal in (("mean", None), ("target", 500.0), ("upside", None), ("safe", None)):
        stats = search.evaluate(m.s.copy(), 0.2, random.Random(1), max_rollouts=40, target=goal,
                                workers=1, objective=obj)
        assert all(len(v) == (3 if obj == "target" else 2) for v in stats.values())
        ranked = road.rank_stats(stats)
        a = search.best(stats)
        assert ranked[0][0] == a
        assert road.rollouts(stats) > 0

        desc = road.format_ranked(m.s, stats, ranked)
        assert desc
        if obj == "target":
            assert "%)" in desc
        elif obj == "upside":
            assert "(p90 " in desc
        elif obj == "safe":
            assert "(p10 " in desc
        else:
            assert "(" not in desc

        tr = road.trace_ranked(m.s, ranked, search.spread(stats))
        assert len(tr) == min(5, len(ranked)) and all(len(row) == 4 for row in tr)

        payload = feed.decide(m.s, stats, a, 0.05)
        assert payload["recommend"]["ranked"][0]["action"] == ("skip" if a == sim.REST else a)
        if obj == "target":
            assert "p_reach" in payload["recommend"]["ranked"][0]
        json.loads(envelope("exam-live", payload))

        if obj in ("mean", "target"):
            a2, _ = deals.explore(stats, a, lambda x: "SKIP" if x == sim.REST else m.s.cards[x].name,
                                  deal, [], search.RACE_Z, goal)
            assert a2 in stats

    # Forced move (only SKIP legal): upside/safe produce -inf value internally; LiveFeed must emit valid JSON.
    m.s.hand = []
    for obj, goal in (("target", 500.0), ("upside", None), ("safe", None)):
        stats = search.evaluate(m.s.copy(), 0.1, random.Random(1), max_rollouts=10, target=goal,
                                workers=1, objective=obj)
        ranked = road.rank_stats(stats)
        assert road.format_ranked(m.s, stats, ranked).startswith("SKIP=")
        payload = feed.decide(m.s, stats, sim.REST, 0.01)
        assert json.loads(envelope("exam-live", payload))["payload"]["recommend"]["ranked"][0]["action"] == "skip"


def test_rank_stats_orders_by_objective_value_and_drop_refused_handles_3_tuples():
    from gk.exam import search
    from gk.exam.effects import load_cards

    lib = load_cards()
    m = road.Mirror(["私がスター", "目線の基本", "ラブリーウインク"], [10.0] * 10, 30, lib)
    m.sync_hand(["私がスター", "目線の基本", "ラブリーウインク"])

    # target objective: card 1 has higher P(target) despite lower mean
    stats = search.Stats({0: (1000.0, 20, 0.25), 1: (800.0, 20, 0.75), sim.REST: (400.0, 20, 0.0)})
    stats.objective = "target"
    stats.value = {0: 0.25, 1: 0.75, sim.REST: 0.0}
    stats.samples = {0: [1000.0], 1: [800.0], sim.REST: [400.0]}
    ranked = road.rank_stats(stats)
    assert [x for x, _ in ranked] == [1, 0, sim.REST]
    assert road.format_ranked(m.s, stats, ranked) == "目線の基本=800(75%), 私がスター=1000(25%), SKIP=400(0%)"
    assert road.drop_refused(m.s, stats, {"目線の基本": "the tap played nothing"}) == ["目線の基本"]
    assert road.rank_stats(stats)[0][0] == search.best(stats) == 0


def test_decide_choice_formats_target_objective_probabilities():
    import asyncio
    from types import SimpleNamespace

    async def go():
        m = SimpleNamespace(s=SimpleNamespace(copy=lambda: SimpleNamespace()))
        rows = [((("カード", ()),), 12000.0, 30, 0.75), ((None,), 10000.0, 30, 0.25)]
        job = asyncio.get_running_loop().create_future()
        job.set_result(rows)
        steps = []

        async def step(text, kind="info"):
            steps.append(text)
        r = SimpleNamespace(step=step)
        sim_points = road.sim.choice_points
        road.sim.choice_points = lambda *a: [("copy_hand_bottom", None, None)]
        try:
            got = await road.decide_choice(r, m, 3, {}, 2.0, 11000.0, "target", job)
        finally:
            road.sim.choice_points = sim_points
        return got, steps

    got, steps = asyncio.run(go())
    assert got == (("カード", ()),)
    assert "カード=12000(75%)" in steps[0] and "なし=10000(25%)" in steps[0]


def test_play_battle_runs_with_target_and_other_objectives(tmp_path, monkeypatch):
    """End-to-end play_battle on one decision + battle end for every objective (regression for target 3-tuple crash)."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]
    real_eval = search.evaluate

    def fast_eval(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        return real_eval(s, 0.1, random.Random(1), max_rollouts=20, target=target, solver=solver,
                         workers=1, objective=objective)

    async def fake_read_piles(r, cat, items):
        return {"手札": [n for n, _ in hand], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": {1: "da"}, "events": {},
                "pass_rank": 3}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        config["reference"] = {"target": 500, "rivals": [{"place": 1, "min": 400, "max": 499},
                                                          {"place": 2, "min": 300, "max": 399},
                                                          {"place": 3, "min": 200, "max": 299}]}
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_settled_result(r):
        return View([El("text", (0.2, 0.2, 0.6, 0.08), "1位 1000Pt"),
                     El("text", (0.2, 0.7, 0.6, 0.08), "CLEAR")], 1)

    monkeypatch.setattr(search, "evaluate", fast_eval)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "settled_result", fake_settled_result)

    for objective in ("target", "mean", "upside", "safe"):
        huds = iter([
            {"turns_left": 2, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
             "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None},
            {"turns_left": 2, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
             "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None},
            {"turns_left": 2, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
             "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None},
            None,
        ])

        fake_wait_ready = scripted_wait_ready(huds)

        monkeypatch.setattr(road, "wait_ready", fake_wait_ready)

        steps: list[str] = []
        sent: list[str] = []

        async def step(text, kind="info", _steps=steps):
            _steps.append(text)

        async def poke(x, y):
            pass

        async def send(msg, _sent=sent):
            _sent.append(msg)

        async def scene(pred, desc, timeout=12.0):
            return View([], 1)

        r = SimpleNamespace(
            args={"idol": "花海咲季", "rank": "3", "objective": objective, "fast": "1"},
            road_stage=12,
            road_trace=f"test-{objective}.jsonl",
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
            step=step,
            poke=poke,
            _scene=scene,
        )
        res = asyncio.run(road.play_battle(r, budget=0.1))
        assert res.startswith("CLEAR")
        t1_logs = [s for s in steps if s.startswith("T1 ")]
        assert len(t1_logs) == 1
        if objective == "target":
            assert "%)" in t1_logs[0]
        elif objective == "upside":
            assert "(p90 " in t1_logs[0]
        elif objective == "safe":
            assert "(p10 " in t1_logs[0]
        trace_lines = (tmp_path / "road" / "traces" / f"test-{objective}.jsonl").read_text().splitlines()
        play_row = json.loads(trace_lines[0])
        assert play_row["ranked"] and all(len(row) == 4 for row in play_row["ranked"])
        assert len(play_row["ranked_stats"]) == len(play_row["ranked"])
        assert all(row["objective_value"] is not None and row["rollouts"] > 0 for row in play_row["ranked_stats"])
        decide_msgs = [json.loads(m)["payload"] for m in sent if json.loads(m)["payload"].get("event") == "decide"]
        assert len(decide_msgs) == 1 and decide_msgs[0]["recommend"]["ranked"]
        if objective == "target":
            assert "p_reach" in decide_msgs[0]["recommend"]["ranked"][0]


def _make_master_road(commit: str) -> dict:
    ev = lambda t, text: {"turn": t, "priority": t, "positive": True, "cond": None, "text": text}  # noqa: E731
    return {
        "commit": commit,
        "towers": {"fktn": "藤田ことね"},
        "schedules": {
            "exam_review-0001": {
                "24": [
                    ev(2, "好印象が2以上の場合、やる気+10"),
                    ev(5, "好印象が6以下の場合、アクティブスキルカード使用不可（5ターン）"),
                    ev(10, "好印象が24以上の場合、スキルカード使用数追加+1"),
                    ev(13, "好印象が33以上の場合、スキルカード使用数追加+1"),
                    ev(16, "好印象が43以上の場合、パラメータ上昇量増加80%"),
                ],
            },
            "exam_lesson_buff-0001": {
                "24": [
                    ev(2, "集中が2以上の場合、好調3ターン"),
                    ev(5, "集中が6以下の場合、メンタルスキルカード使用不可（5ターン）"),
                    ev(10, "集中が24以上の場合、スキルカード使用数追加+1"),
                    ev(13, "集中が33以上の場合、スキルカード使用数追加+1"),
                    ev(16, "集中が43以上の場合、パラメータ上昇量増加80%"),
                ],
            },
        },
        "stage_items": {},
        "rivals": {"fktn": {"exam_review": {"24": [{"place": 1, "min": 215000, "max": 217031}]}}},
        "constants": {},
    }


def _master_check_run(tmp_path, args: dict | None = None):
    from types import SimpleNamespace

    steps: list[tuple[str, str]] = []

    async def step(text, kind="info"):
        steps.append((kind, text))

    r = SimpleNamespace(
        args=dict(args or {}),
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        step=step,
    )
    return r, steps


def test_master_check_substitutes_clean_events_on_high_fit(tmp_path):
    """High-fit, non-stale match replaces OCR-garbled events with clean master text and keeps `events_ocr`."""
    import asyncio
    import json

    from gk.exam import master
    from gk.exam.compiler import compile_stage

    (tmp_path / "master").mkdir()
    (tmp_path / "road" / "stages").mkdir(parents=True)
    road_data = _make_master_road(master.pin()["commit"])
    (tmp_path / "master" / "road.json").write_text(json.dumps(road_data, ensure_ascii=False))

    ocr_events = {
        "2": "好印象が2以上の場合、やる気+10",
        "5": "アクティブス好印象が6以下の場合、(Aキルカード使用不可(5ターン)",
        "10": "6好印象が24以上の場合、スキルカード使用数追加+1三",
        "13": "に好印象が33以上の場合、スキルカード使用数追加+1",
        "16": "好印象が43以上の場合、←スコア上昇量増加80%",
    }
    cfg = {"idol": "藤田ことね", "stage": 24, "from_turn": 1, "events": dict(ocr_events), "items": [], "custom": {}}
    r, steps = _master_check_run(tmp_path)
    out = asyncio.run(road.master_check(r, cfg))

    assert out["reference"]["schedule"] == "exam_review-0001"
    assert out["reference"]["score"] >= 0.85
    assert out["events_ocr"] == ocr_events
    assert out["events"]["10"] == "好印象が24以上の場合、スキルカード使用数追加+1"
    assert out["events"]["13"] == "好印象が33以上の場合、スキルカード使用数追加+1"
    assert out["events"]["5"] == "好印象が6以下の場合、アクティブスキルカード使用不可（5ターン）"
    assert any("using 5 master events" in msg for _, msg in steps)
    assert any("T10 replaced OCR" in msg for _, msg in steps)
    # Re-matching against the saved config still compares against events_ocr
    rematch = master.match_stage(out, road_data)
    assert rematch and rematch["key"] == "exam_review-0001"
    compiled = compile_stage(out)
    assert compiled["rules"]["partial"] == []


def test_master_check_keeps_ocr_when_master_is_stale(tmp_path):
    """A stale master extract (mismatched pin commit) logs a warning and never overwrites OCR events."""
    import asyncio
    import json

    (tmp_path / "master").mkdir()
    (tmp_path / "road" / "stages").mkdir(parents=True)
    stale_road = _make_master_road("0" * 40)
    (tmp_path / "master" / "road.json").write_text(json.dumps(stale_road, ensure_ascii=False))

    ocr_events = {
        "2": "好印象が2以上の場合、やる気+10",
        "5": "好印象が6以下の場合、アクティブスキルカード使用不可(5ターン)",
        "10": "6好印象が24以上の場合、スキルカード使用数追加+1三",
        "13": "に好印象が33以上の場合、スキルカード使用数追加+1",
        "16": "好印象が43以上の場合、スコア上昇量増加80%",
    }
    cfg = {"idol": "藤田ことね", "stage": 24, "from_turn": 1, "events": dict(ocr_events), "items": [], "custom": {}}
    r, steps = _master_check_run(tmp_path)
    out = asyncio.run(road.master_check(r, cfg))

    assert out["reference"]["schedule"] == "exam_review-0001"
    assert out["events"] == ocr_events
    assert "events_ocr" not in out
    assert any(kind == "warn" and "keeping OCR events" in msg for kind, msg in steps)


def test_master_check_keeps_ocr_when_fit_low_or_stage_unknown(tmp_path):
    """Low-fit matches (< 0.85) or unknown stage numbers keep OCR events untouched."""
    import asyncio
    import json

    from gk.exam import master

    (tmp_path / "master").mkdir()
    (tmp_path / "road" / "stages").mkdir(parents=True)
    road_data = _make_master_road(master.pin()["commit"])
    (tmp_path / "master" / "road.json").write_text(json.dumps(road_data, ensure_ascii=False))

    # 3 of 5 events read cleanly, 2 completely missing/garbled -> matches (< 0.85 fit)
    low_fit_events = {
        "2": "好印象が2以上の場合、やる気+10",
        "5": "好印象が6以下の場合、アクティブスキルカード使用不可(5ターン)",
        "10": "好印象が24以上の場合、スキルカード使用数追加+1",
        "13": "まったく違う内容です",
    }
    cfg_low = {"idol": "藤田ことね", "stage": 24, "from_turn": 1, "events": dict(low_fit_events)}
    r_low, _ = _master_check_run(tmp_path)
    out_low = asyncio.run(road.master_check(r_low, cfg_low))
    assert out_low["reference"]["score"] < 0.85
    assert out_low["events"] == low_fit_events
    assert "events_ocr" not in out_low

    # Unknown stage number (stage=None): even with high fit, do not overwrite OCR
    full_ocr = {
        "2": "好印象が2以上の場合、やる気+10",
        "5": "好印象が6以下の場合、アクティブスキルカード使用不可(5ターン)",
        "10": "6好印象が24以上の場合、スキルカード使用数追加+1三",
        "13": "に好印象が33以上の場合、スキルカード使用数追加+1",
        "16": "好印象が43以上の場合、スコア上昇量増加80%",
    }
    cfg_unknown = {"idol": "藤田ことね", "stage": None, "from_turn": 1, "events": dict(full_ocr)}
    r_unk, _ = _master_check_run(tmp_path)
    out_unk = asyncio.run(road.master_check(r_unk, cfg_unknown))
    assert out_unk["reference"]["stage"] == 24
    assert out_unk["events"] == full_ocr
    assert "events_ocr" not in out_unk


def test_parse_statuses_collects_stackable_pct_and_deduplicates_pages():
    """Stackable % statuses keep all distinct (pct, turns) rows across pages without losing earlier stacks."""
    from gk.exam.effects import load_cards

    page1 = [
        el("好印象強化", 104, 100, 140, 26), el("25%", 105, 130, 50, 24),
        el("好印象強化", 104, 220, 140, 26), el("200%", 105, 250, 60, 24), el("4ターン", 170, 250, 70, 24),
        el("パラメータ上昇量増加", 104, 340, 210, 26), el("50%", 105, 370, 50, 24),
    ]
    page2 = [
        el("好印象強化", 104, 100, 140, 26), el("200%", 105, 130, 60, 24), el("4ターン", 170, 130, 70, 24),
        el("パラメータ上昇量増加", 104, 220, 210, 26), el("80%", 105, 250, 50, 24), el("3ターン", 160, 250, 70, 24),
    ]
    st = road.parse_statuses([page1, page2])
    assert st["好印象強化"]["pct"] == 25 and st["好印象強化"]["n"] == 25 and st["好印象強化"]["line"] == "25%"
    assert st["好印象強化"]["stacks"] == [(25, None), (200, 4)]
    assert st["パラメータ上昇量増加"]["stacks"] == [(50, None), (80, 3)]

    m = road.Mirror(["私がスター"], [10.0] * 10, 30, load_cards())
    m.sync_status(st, 30, 0)
    assert m.s.pct["boost_impression"] == ((25, None), (200, 4))
    assert m.s.pct["score_boost"] == ((50, None), (80, 3))

    # Rust engine sums both stacks on end_turn: 40 * (1 + 2.25) * (1 + 1.30) * 10 = 2990, and ticks timed stacks.
    m.s.impression = 40
    sim.end_turn(m.s, random.Random(0))
    assert m.s.score == 2990
    assert m.s.pct["boost_impression"] == ((25, None), (200, 3))
    assert m.s.pct["score_boost"] == ((50, None), (80, 2))


def test_parse_statuses_overwrites_clipped_empty_row_on_later_page():
    """An empty/clipped status row on an earlier scroll page is replaced when a later page parses its number."""
    page1 = [
        el("好印象", 104, 620, 90, 26),  # value clipped below page 1
        el("好印象強化", 104, 660, 140, 26),  # value clipped below page 1
    ]
    page2 = [
        el("好印象", 104, 100, 90, 26), el("42ターン", 105, 130, 80, 24),
        el("好印象強化", 104, 220, 140, 26), el("25%", 105, 250, 50, 24),
        el("好印象強化", 104, 340, 140, 26), el("200%", 105, 370, 60, 24), el("4ターン", 170, 370, 70, 24),
    ]
    page3 = [
        el("好印象", 104, 620, 90, 26),  # clipped again: must not clobber parsed 42
    ]
    st = road.parse_statuses([page1, page2, page3])
    assert st["好印象"]["n"] == 42 and st["好印象"]["turns"] == 42
    assert st["好印象強化"]["stacks"] == [(25, None), (200, 4)]


def test_sync_status_ignores_blank_entries_but_syncs_explicit_zero():
    """A blank {'line': ''} entry must not wipe resources, tbuff or pct; an explicit 0 still syncs."""
    from gk.exam.effects import load_cards

    m = road.Mirror(["私がスター"], [10.0] * 10, 30, load_cards())
    m.s.impression, m.s.motivation, m.s.focus, m.s.good, m.s.perfect = 42, 15, 10, 5, 3
    m.s.cost_cut = 2
    m.s.tbuff = {"half_cost": 3, "bad": 2, "slump": 2, "no_mental": 2}
    m.s.pct = {"boost_impression": ((25, None), (200, 4)), "score_boost": ((80, 2),)}

    blank = {
        "好印象": {"line": ""}, "やる気": {"line": ""}, "集中": {"line": ""},
        "好調": {"line": ""}, "絶好調": {"line": ""}, "消費体力削減": {"line": ""},
        "消費体力減少": {"line": ""}, "不調": {"line": ""}, "スランプ": {"line": ""},
        "メンタルスキルカード使用不可": {"line": ""},
        "好印象強化": {"line": ""}, "パラメータ上昇量増加": {"line": ""},
    }
    m.sync_status(blank, 30, 0)
    assert (m.s.impression, m.s.motivation, m.s.focus, m.s.good, m.s.perfect) == (42, 15, 10, 5, 3)
    assert m.s.cost_cut == 2
    assert m.s.tbuff == {"half_cost": 3, "bad": 2, "slump": 2, "no_mental": 2}
    assert m.s.pct == {"boost_impression": ((25, None), (200, 4)), "score_boost": ((80, 2),)}

    # Explicit 0 still syncs
    m.sync_status({"好印象": {"line": "0ターン", "turns": 0, "n": 0}, "好印象強化": {"line": ""}}, 30, 0)
    assert m.s.impression == 0
    assert m.s.pct["boost_impression"] == ((25, None), (200, 4))


def test_rivals_advanced():
    assert road.rivals_advanced([1000, 800, 600], [1500, 1200, 900])
    assert road.rivals_advanced([1000, 800], [1500, 800])
    assert road.rivals_advanced([1000, None], [1500, 800])
    assert not road.rivals_advanced([1000, 800], [1000, 800])
    assert not road.rivals_advanced([1000, 800], [900, 1200])
    assert not road.rivals_advanced([], [1000])
    assert not road.rivals_advanced(None, [1000])


def _skip_view():
    from gk.agent.scene import El, View

    return View([El("button", (0.35, 0.44, 0.10, 0.06), "SKIP")], 1.0)


async def _tap_skip(el, reason):
    assert el == _skip_view().elements[0]


def test_battle_skip_requires_unambiguous_current_button():
    from gk.agent.scene import El, View

    skip = _skip_view().elements[0]
    assert road.battle_skip_button(_skip_view()) == skip
    for other in (El("dialog", skip.box, "確認"), El("text", skip.box, "ターン終了"), skip):
        assert road.battle_skip_button(View([skip, other], 1.0)) is None
    for button in (El("button", skip.box, "SKIP", "disabled"), El("text", skip.box, "SKIPする")):
        assert road.battle_skip_button(View([button], 1.0)) is None


def _run_scripted_battle(tmp_path, monkeypatch, *, huds, later, script, trace_name, extra_args=None,
                         deck=None, statuses=None):
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir(exist_ok=True)
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True, exist_ok=True)
    (tmp_path / "road" / "traces").mkdir(parents=True, exist_ok=True)
    (tmp_path / "logs").mkdir(exist_ok=True)

    deck = deck or ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand_names = deck[:4]

    async def fake_read_piles(r, cat, items):
        return {"手札": list(hand_names), "山札": deck[4:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": dict(later), "events": {},
                "pass_rank": 3}

    async def fake_read_statuses(r):
        return statuses or {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_settled_result(r):
        return View([El("text", (0.2, 0.2, 0.6, 0.08), "1位 1000Pt"),
                     El("text", (0.2, 0.7, 0.6, 0.08), "CLEAR")], 1)

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "settled_result", fake_settled_result)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)

    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred, desc, timeout=12.0):
        return _skip_view()

    args = {"idol": "葛城リーリヤ", "rank": "1", "fast": "1", "script": script, **(extra_args or {})}
    r = SimpleNamespace(
        args=args,
        road_stage=24,
        road_trace=trace_name,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        tap=_tap_skip,
        _scene=scene,
    )
    res = asyncio.run(road.play_battle(r, budget=0.1))
    rows = [json.loads(line) for line in (tmp_path / "road" / "traces" / trace_name).read_text().splitlines()]
    return res, steps, rows


@pytest.fixture
def bonus_exam(tmp_path, monkeypatch):
    """A complete local trace with a clamped dial and an independently predicted shield."""
    import json
    from types import SimpleNamespace

    from gk.agent import exam_checkpoint, exam_resume

    spec = dict(kind="final", week=18, turns=12, rank_threshold=3, criteria={"vo": 1, "da": 2, "vi": 3},
                battle_config_id="final-stage", audition_difficulty_id="difficulty",
                mults={"vo": 8.66, "da": 18.5, "vi": 15.03})
    master = SimpleNamespace(schedule_exam_kind=lambda _, title, *args:
                             "midterm" if "中間試験" in title else "final" if "最終試験" in title else None)
    monkeypatch.setattr(exam_resume.produce_master, "_rust_master", lambda: master)
    monkeypatch.setattr(exam_resume.produce_master, "exam_spec", lambda kind, idol:
                        SimpleNamespace(**spec) if kind == "final" else SimpleNamespace(kind=kind, turns=10))
    monkeypatch.setattr(road.resolve, "card_key", lambda name: name)
    schedule = dict(current=14, heading="3位以上で最終試験突破", pass_rank=3, later={1: "da"},
                    pct={"vo": 866, "da": 1850, "vi": 1503}, events={})
    hud = dict(turns_left=2, hp=29, score=78350, genki=2261, skip=True, exact_slots=True,
               type="da", mult=1850, hand=[("a", 1), ("b", 2)])
    current = dict(idol="idol", stage_key="produce-final", trace="exam.jsonl", t=2)
    run = dict(run_id="run", campaign_origin="run", idol="idol", dry_run=False, status="failed",
               started_at=0, updated_at=20, last_battle_spec=spec, history=[dict(screen="lesson_or_exam")])
    runs = tmp_path / "produce/runs"
    runs.mkdir(parents=True)
    (runs / "run.json").write_text(json.dumps(run))
    path = tmp_path / "road/traces" / current["trace"]
    path.parent.mkdir(parents=True)
    cfg = dict(saved=1, idol="idol", stage_key="produce-final", reference={"kind": "final"},
               from_turn=1, turns=["da"] * 12, pass_rank=3, mults=spec["mults"])
    monkeypatch.setattr(road.traces, "compiled", lambda cfg: cfg)
    road.traces.snapshot_path(path).write_text(json.dumps(cfg))
    rows = [dict(t=i+2, turn=i, turns_left=max(1, 13-i), hud={"genki": 13}, play="move")
            for i in range(1, 15)]
    rows[-1]["sim_after"] = dict(genki=142, stamina=29, plays_left=1)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    state = dict(turn=14, max_turns=15, stamina=29, genki=142, score=78350, plays_left=1,
                 is_lesson=False, done=False, turn_over=False, turn_types=["da"] * 15, mults=[18.5] * 15,
                 hand=[0, 1], card_names=["a", "b"], held=[], deck=[], discard=[], removed=[])
    snap = dict(version=1, last_row_t=16, turn=14, turns_left=1, state=state)
    snapshot = road.traces.state_snapshot_path(path)
    snapshot.write_text(json.dumps(snap))

    def replay(actions, cfg, **kwargs):
        assert all(r["hud"]["genki"] is None for r in actions)
        plays = [dict(at="play", ok=True, card="move", turn=i, ended=i < 14) for i in range(1, 15)]
        return plays + [dict(at="stop", state=SimpleNamespace(**dict(state, genki=2261)), rng=None)]

    monkeypatch.setattr(road.traces, "run", replay)

    def verify(first=hud, second=hud):
        return exam_checkpoint.verify_bonus(tmp_path, current, ("run", ["run"]), "run", "idol",
                                            spec, schedule, first, second)

    return SimpleNamespace(schedule=schedule, verify=verify, hud=hud, current=current, snap=snap, snapshot=snapshot)


def test_bonus_exam_identity_requires_matching_master_and_trace(bonus_exam):
    from dataclasses import replace
    from gk.agent import exam_resume

    case = bonus_exam
    bonus = case.verify()
    assert exam_resume.identify("idol", case.schedule, 2, bonus=bonus).kind == "final"
    with pytest.raises(ValueError):
        exam_resume.identify("idol", case.schedule, 2)
    for change in (dict(heading="中間試験突破"), dict(heading=""), dict(heading="最終試験 中間試験"),
                   dict(current=13), dict(pass_rank=2), dict(pct=case.schedule["pct"] | {"da": 185})):
        with pytest.raises(ValueError):
            exam_resume.identify("idol", case.schedule | change, 2, bonus=bonus)
    for change in (dict(kind="midterm"), dict(battle_config_id="other"), dict(criteria={"vo": 1}),
                   dict(audition_difficulty_id="other"), dict(week=10), dict(turns=10)):
        with pytest.raises(ValueError):
            exam_resume.identify("idol", case.schedule, 2, bonus=replace(bonus, spec=bonus.spec | change))
    case.current["stage_key"] = "produce-midterm"
    with pytest.raises(ValueError, match="checkpoint"):
        case.verify()


def test_bonus_exam_rejects_stale_state_and_clipped_shield(bonus_exam):
    import json

    case = bonus_exam
    for value in (26, 2, 226, 22610, None):
        clipped = dict(case.hud, genki=value)
        for before in (case.hud, clipped):
            with pytest.raises(ValueError):
                case.verify(before, clipped)
    for change in (dict(turn=13), dict(max_turns=16), dict(done=True), dict(plays_left=0),
                   dict(is_lesson=True), dict(hand=[1, 0]), dict(deck=[1]), dict(genki=26)):
        case.snapshot.write_text(json.dumps(case.snap | {"state": case.snap["state"] | change}))
        with pytest.raises(ValueError):
            case.verify()
    case.snapshot.write_text(json.dumps(case.snap | {"last_row_t": 15}))
    with pytest.raises(ValueError):
        case.verify()


def test_bonus_exam_restores_only_replay_confirmed_shield(tmp_path, monkeypatch, bonus_exam):
    import asyncio
    from types import SimpleNamespace
    from gk.agent.actions import Failed

    case = bonus_exam
    bonus = case.verify()
    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                          road_trace=case.current["trace"], step=AsyncMock())
    monkeypatch.setattr(sim.State, "from_snapshot", lambda state, lib:
                        SimpleNamespace(**state, lib=lib, triggers=[], delayed=[], motivation=135))
    mirror = road.Mirror.__new__(road.Mirror)
    mirror.s = SimpleNamespace(lib={}, max_turns=15, mults=[], turn_types=[])
    with pytest.raises(Failed, match=r"hud genki 26 != 2261"):
        asyncio.run(road.resume_from_trace(run, mirror, {}, 14, dict(case.hud, genki=26), bonus=bonus))
    with pytest.raises(Failed, match=r"hud score None != 78350"):
        asyncio.run(road.resume_from_trace(run, mirror, {}, 14, dict(case.hud, score=None), bonus=bonus))
    with pytest.raises(Failed, match=r"hud genki conflict"):
        asyncio.run(road.resume_from_trace(run, mirror, {}, 14, dict(case.hud, genki=None, genki_conflict=True), bonus=bonus))
    assert mirror.s.genki == 142 and not road.plausible_genki(2261, mirror.s)
    asyncio.run(road.resume_from_trace(run, mirror, {}, 14, case.hud, bonus=bonus))
    mirror.sync_hud(None, case.hud)
    assert (mirror.s.turn, mirror.s.max_turns, mirror.s.plays_left, mirror.s.genki) == (14, 15, 1, 2261)
    # A snapshot mutation on disk or trace mismatch must still fail closed with an explicit sub-reason.
    import json
    case.snapshot.write_text(json.dumps(case.snap | {"state": case.snap["state"] | {"score": 1}}))
    with pytest.raises(Failed, match=r"state snapshot changed"):
        asyncio.run(road.resume_from_trace(run, mirror, {}, 14, case.hud, bonus=bonus))
    run.road_trace = "other.jsonl"
    with pytest.raises(Failed, match=r"trace 'other.jsonl' != 'exam.jsonl'"):
        asyncio.run(road.resume_from_trace(run, mirror, {}, 14, case.hud, bonus=bonus))


def test_shield_check_keeps_added_turn_extra_play(tmp_path, monkeypatch):
    """Reproduce W18's 1 scheduled turn, 2 on the physical dial, and the post-成長痛+ drop."""
    deck = ["私がスター+", "成長痛+", "きらきら紙吹雪+", "眠気", "目線の基本", "ポーズの基本"]

    def hud(left, shield, names):
        return dict(turns_left=left, hp=29, score=78350, genki=shield, type="da", mult=1850,
                    hand=[(n, i) for i, n in enumerate(names)], rivals=[], frame=None, skip=True)

    opening = hud(1, 13, deck[:4])
    before = hud(2, 13, deck[1:4])
    after = hud(2, 26, deck[2:4])
    # Wave 76R: 142 -> 26 is a >50% drop, so `_verify_shield` requires multi-frame corroboration.
    monkeypatch.setattr(road, "_read_shield_once", AsyncMock(return_value=26))
    monkeypatch.setattr(road, "nap", AsyncMock())
    _, _, rows = _run_scripted_battle(
        tmp_path, monkeypatch, deck=deck, statuses={"好印象": {"n": 29}, "やる気": {"n": 130}},
        huds=[opening, opening, opening, before, after, after.copy(), None], later={},
        script="私がスター+,成長痛+,SKIP", trace_name="extra-shield.jsonl",
    )
    plays = [r for r in rows if "play" in r]
    assert [r["play"] for r in plays] == ["私がスター+", "成長痛+", "SKIP"]
    assert plays[1]["sim_after"]["genki"] > after["genki"]
    assert plays[2]["statuses"] and plays[2]["prev_landed"]
    assert all(r["turn"] == 1 and r["turns_left"] == 1 for r in plays)
    assert after["turns_left"] == 2


@pytest.mark.parametrize("settled", [2, 1])
def test_shield_counter_resettles_before_deciding(tmp_path, monkeypatch, settled):
    opening = dict(turns_left=2, hp=29, score=78350, genki=40, type="da", mult=1000, skip=True,
                   hand=[("成長痛+", 0), ("眠気", 1)], rivals=[], frame=None)
    after = dict(opening, genki=26, hand=opening["hand"][1:])
    fresh = dict(after, turns_left=settled, genki=35)
    late = AsyncMock(return_value=fresh)
    monkeypatch.setattr(road, "observe_late_hud", late)
    _, _, rows = _run_scripted_battle(
        tmp_path, monkeypatch, deck=["成長痛+", "眠気", "目線の基本", "ポーズの基本"],
        huds=[opening, opening, opening, after, dict(after, turns_left=None), *([fresh] if settled == 1 else []), None],
        later={1: "da"}, script="成長痛+,SKIP;SKIP", trace_name="moved-shield.jsonl",
    )
    late.assert_awaited_once()
    plays = [r for r in rows if "play" in r]
    assert [r["play"] for r in plays] == ["成長痛+", "SKIP"]
    assert plays[-1]["turn"] == 3 - settled
    assert plays[-1]["sim_before"]["genki"] == fresh["genki"]


@pytest.mark.parametrize("dials", [[None] * 6, [1, 2] * 3, [3] * 6])
def test_shield_counter_unresolved_blocks_input(monkeypatch, dials):
    import asyncio
    import time
    from types import SimpleNamespace

    from gk.agent.actions import Failed
    from gk.agent.scene import View

    first = dict(turns_left=2, hp=29, score=78350, genki=26, skip=True, hand=[("眠気", 0)])
    monkeypatch.setattr(road, "wait_ready", scripted_wait_ready([dict(first, turns_left=None)]))
    reader = AsyncMock(side_effect=[dict(first, turns_left=n) for n in dials])
    monkeypatch.setattr(road, "read_hud", reader)
    run = SimpleNamespace(scene=AsyncMock(side_effect=[View([], time.time()+i) for i in range(1, 7)]))
    with pytest.raises(Failed, match="unresolved"):
        asyncio.run(road._post_shield_hud(run, [], first, 2, SimpleNamespace(is_lesson=False, genki=142)))
    assert 2 <= reader.await_count <= 6


def test_shield_counter_retry_cannot_sync_clipped_digit(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from gk.agent.actions import Failed

    first = dict(turns_left=2, hp=29, genki=None, genki_conflict=True)
    monkeypatch.setattr(road, "wait_ready", scripted_wait_ready([dict(first, turns_left=1)]))
    monkeypatch.setattr(road, "observe_late_hud", AsyncMock(return_value=dict(turns_left=2, hp=29, genki=5)))
    run = SimpleNamespace(frame=AsyncMock(return_value=np.zeros((80, 100, 3), np.uint8)))
    mirror = road.Mirror(["眠気"], [10.] * 2, 29, road.load_cards())
    mirror.s.genki = 15
    with pytest.raises(Failed, match="元気 unresolved"):
        asyncio.run(road._post_shield_hud(run, [], first, 2, mirror.s))
    run.frame.assert_awaited_once()
    mirror.sync_hud({}, dict(hp=29, genki=5))
    assert mirror.s.genki == 15


def test_exam_shield_digits_extend_beyond_badge():
    import numpy as np

    frame = np.zeros((40, 80, 3), np.uint8)
    box = (24, 6, 32, 28)
    for x in (15, 29, 43, 57):
        frame[12:28, x:x+8] = 255
    assert road.shield_digits(frame, box) == 2
    wide, count = road._exam_shield_region(frame, box)
    assert count == 4 and wide[2] > box[2]
    clipped = {"genki": [{"text": "26"}]}
    assert road._shield_fields(clipped, count)["genki_conflict"]
    assert road.shield_value({"genki": [{"text": "2261"}]}, count) == 2261
    frame[12:28, 57:65] = 200
    _, disputed = road._exam_shield_region(frame, box)
    assert road._shield_fields(clipped, disputed)["genki_conflict"]


def test_exam_shield_mask_rejects_warm_sunset_background():
    """White shield digits over a warm golden sunset (high R, low B) must stay separated from the
    border in both `_exam_shield_region` and `ocr_regions` inverse masking (`reg[5] == 2`), while
    genuine achromatic ambiguity still fails closed."""
    import numpy as np

    frame = np.zeros((40, 80, 3), np.uint8)
    # Cyan badge on the left (high B/G, low R) and warm sunset sky on the right (high R=205, low B=130).
    frame[8:34, 8:42] = (230, 210, 60)
    frame[:, 42:] = (130, 180, 205)
    box = (24, 6, 32, 28)
    for x in (15, 29, 43, 57):
        frame[12:28, x:x+8] = (255, 255, 255)
    wide, count = road._exam_shield_region(frame, box)
    assert count == 4 and wide[2] > box[2]
    # Shared achromatic mask keeps all 4 digits disconnected from the bright sunset border.
    wx, wy, ww, wh = wide
    bright = road._shield_bright_mask(frame[wy:wy+wh, wx:wx+ww], 195)
    import cv2
    n_labels, labels = cv2.connectedComponents(bright)
    border = np.unique(np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]]))
    interior = [lbl for lbl in range(1, n_labels) if lbl not in border]
    assert len(interior) == 4
    # Genuine achromatic (gray-white) ambiguity on one digit still triggers _SHIELD_COUNT_CONFLICT.
    frame[12:28, 57:65] = (200, 200, 200)
    _, disputed = road._exam_shield_region(frame, box)
    assert road._shield_fields({"genki": [{"text": "26"}]}, disputed)["genki_conflict"]


def test_wait_ready_produce_exam_does_not_settle_on_transient_score_drop_or_genki_conflict(monkeypatch):
    """Wave 76P regression: a transient `score=None` (live seq 242 -> 244) or `genki_conflict=True`
    on read 2 of a Produce exam must not match `sig == last` and discard the valid read 1 scalars,
    while a persistent `genki_conflict=True` still settles fail-closed without timing out."""
    import asyncio
    from types import SimpleNamespace

    hand = [("きらきら紙吹雪+", 188.0), ("眠気", 351.0)]
    good = dict(turns_left=2, mult=1850, type="da", hp=29, genki=2261, score=78350,
                hand=hand, select=False, skip=True, exact_slots=True, rivals=[], frame=None)
    dropped_score = dict(good, score=None)
    conflict = dict(good, genki=None, genki_conflict=True)

    async def fake_nap(_r, _secs):
        return None

    monkeypatch.setattr(road, "nap", fake_nap)

    def run_seq(seq):
        calls = 0

        async def fake_read_hud(_r, _names):
            nonlocal calls
            out = dict(seq[min(calls, len(seq) - 1)])
            calls += 1
            return out

        monkeypatch.setattr(road, "read_hud", fake_read_hud)
        got = asyncio.run(road._wait_ready(SimpleNamespace(road_produce=True), ["きらきら紙吹雪+", "眠気"], timeout=10))
        return got, calls

    # 1. Exact live sequence (good -> transient score=None -> good -> good) recovers score=78350.
    got, calls = run_seq([good, dropped_score, good, good])
    assert got["score"] == 78350 and got["genki"] == 2261 and calls == 4

    # 2. Alternating score=None still settles via loose and preserves score=78350.
    got_alt, calls_alt = run_seq([good, dropped_score, good, dropped_score])
    assert got_alt["score"] == 78350 and got_alt["genki"] == 2261 and calls_alt == 4

    # 3. Transient genki_conflict on read 2 is rejected until two consecutive clean reads agree.
    got_gc, calls_gc = run_seq([good, conflict, good, good])
    assert got_gc["genki"] == 2261 and not got_gc.get("genki_conflict") and calls_gc == 4

    # 4. Persistent genki_conflict still settles fail-closed so downstream verification stops cleanly.
    got_bad, calls_bad = run_seq([conflict, conflict])
    assert got_bad["genki"] is None and got_bad.get("genki_conflict") and calls_bad == 2


def test_play_battle_added_turn_same_hand_after_skip(tmp_path, monkeypatch):
    """When turns_left stays 1 after SKIP and the added turn draws the exact same 4 cards, turn still advances."""
    hand = [("表情の基本", 80.0), ("目線の基本", 200.0), ("ラブリーウインク", 340.0), ("表現の基本", 460.0)]
    h1 = {"turns_left": 1, "mult": 1000, "type": "da", "hp": 30, "genki": 0, "score": 0, "hand": hand,
          "rivals": [10000, 8000], "hand_count": 4, "hand_partial": False, "frame": None}
    h2 = {**h1, "hp": 32, "rivals": [12000, 9500]}  # same hand, turns_left still 1 (added turn)
    res, steps, rows = _run_scripted_battle(
        tmp_path, monkeypatch,
        huds=[h1, h1, h1, h2, h2, None],  # 2 setup reads + T1 + T2 (added) + T2 second read + end
        later={},
        script="SKIP;SKIP",
        trace_name="added-same-hand.jsonl",
    )
    assert res.startswith("CLEAR")
    assert any("a turn was added (now 2)" in s for s in steps)
    play_turns = [row["turn"] for row in rows if row.get("kind") != "final"]
    assert play_turns == [1, 2]


def test_play_battle_swallowed_play_on_last_turn_not_added_turn(tmp_path, monkeypatch):
    """A played_nothing swallow when turns_left == 1 and turn_over is True must NOT trigger an added turn."""
    hand = [("表情の基本", 80.0), ("目線の基本", 200.0), ("ラブリーウインク", 340.0), ("表現の基本", 460.0)]
    h1 = {"turns_left": 1, "mult": 1000, "type": "da", "hp": 30, "genki": 0, "score": 0, "hand": hand,
          "rivals": [10000, 8000], "hand_count": 4, "hand_partial": False, "frame": None}
    res, steps, rows = _run_scripted_battle(
        tmp_path, monkeypatch,
        huds=[h1, h1, h1, h1, None],  # 2 setup reads + T1 play + same HUD (swallowed) -> SKIP + end
        later={},
        script="表情の基本",
        trace_name="swallow-last-turn.jsonl",
    )
    assert res.startswith("CLEAR")
    assert not any("a turn was added" in s for s in steps)
    assert any("the tap played nothing" in s for s in steps)
    play_turns = [row["turn"] for row in rows if row.get("kind") != "final"]
    assert play_turns == [1, 1]


def test_play_battle_stale_dial_same_type_rivals_advance(tmp_path, monkeypatch):
    """Stale dial (> 1) across consecutive same-type turns (da -> da) advances when rival scores strictly increase."""
    hand1 = [("表情の基本", 80.0), ("目線の基本", 200.0), ("ラブリーウインク", 340.0), ("表現の基本", 460.0)]
    hand2 = [("アピールの基本", 80.0), ("ポーズの基本", 200.0), ("表情の基本", 340.0), ("目線の基本", 460.0)]
    t1 = {"turns_left": 2, "mult": 1000, "type": "da", "hp": 30, "genki": 0, "score": 0, "hand": hand1,
          "rivals": [10000, 8000], "hand_count": 4, "hand_partial": False, "frame": None}
    # Dial stays stuck at 2 on both first read and re-read, type is still "da", but rivals strictly increased
    t2_stale = {"turns_left": 2, "mult": 1000, "type": "da", "hp": 32, "genki": 0, "score": 0, "hand": hand2,
                "rivals": [15000, 12000], "hand_count": 4, "hand_partial": False, "frame": None}
    res, steps, rows = _run_scripted_battle(
        tmp_path, monkeypatch,
        huds=[t1, t1, t1, t2_stale, t2_stale, t2_stale, None],  # 2 setup + T1 + T2 + re-read + second read + end
        later={1: "da"},
        script="SKIP;SKIP",
        trace_name="stale-dial-same-type.jsonl",
    )
    assert res.startswith("CLEAR")
    assert any("rival scores advanced: a turn change" in s for s in steps)
    play_turns = [row["turn"] for row in rows if row.get("kind") != "final"]
    assert play_turns == [1, 2]


def test_trace_rankings_preserve_objective_gaps_and_counts():
    from gk.exam import search
    from gk.exam.effects import load_cards

    m = road.Mirror(["表情の基本"], [1.0], 30, load_cards(), drinks=["初星水", "初星水"])
    first, second = sim.drink_action(0), sim.drink_action(1)
    stats = search.Stats({first: (515.0, 7), second: (515.0, 11), sim.REST: (420.0, 2, 0.5)})
    stats.value = {first: 880.0625, second: 1161.9025, sim.REST: float("-inf")}
    fields = road._trace_rankings(m.s, road.rank_stats(stats), {}, stats)
    assert [row[0] for row in fields["ranked"]] == ["drink:初星水", "drink:初星水", "SKIP"]
    assert fields["ranked_stats"] == [
        {"objective_value": 1161.9025, "rollouts": 11},
        {"objective_value": 880.0625, "rollouts": 7},
        {"objective_value": None, "rollouts": 2},
    ]
    scripted = {sim.REST: (100, 0)}
    assert road._trace_rankings(m.s, list(scripted.items()), {}, scripted)["ranked_stats"] == [
        {"objective_value": None, "rollouts": 0},
    ]


def test_format_and_trace_ranked_with_p_drinks():
    """P-drink actions (`a = -2, -3`) format as `drink:<name>` in format_ranked and trace_ranked without crashing."""
    from gk.exam import search
    from gk.exam.effects import load_cards

    lib = load_cards()
    drinks = ["ブーストエキス", "センブリソーダ"]
    m = road.Mirror(["表情の基本", "目線の基本", "ラブリーウインク"], [10.0] * 6, 30, lib, drinks=drinks)
    m.sync_hand(["表情の基本", "目線の基本", "ラブリーウインク"])

    d0 = sim.drink_action(0)
    d1 = sim.drink_action(1)
    assert d0 == -2 and d1 == -3
    stats = search.Stats({d0: (950.0, 20), d1: (900.0, 20), 0: (700.0, 20), sim.REST: (300.0, 20)})
    stats.objective = "lesson"
    stats.value = {d0: 950.0, d1: 900.0, 0: 700.0, sim.REST: 300.0}
    stats.samples = {d0: [900.0, 1000.0], d1: [850.0, 950.0], 0: [650.0, 750.0], sim.REST: [300.0]}

    ranked = road.rank_stats(stats)
    assert [x for x, _ in ranked] == [d0, d1, 0, sim.REST]

    desc = road.format_ranked(m.s, stats, ranked)
    assert desc == "drink:ブーストエキス=950, drink:センブリソーダ=900, 表情の基本=700, SKIP=300"

    tr = road.trace_ranked(m.s, ranked, search.spread(stats))
    assert [row[0] for row in tr] == ["drink:ブーストエキス", "drink:センブリソーダ", "表情の基本", "SKIP"]
    assert all(len(row) == 4 for row in tr)

    # drop_refused also handles P-drink action keys safely
    dropped = road.drop_refused(m.s, stats, {"drink:ブーストエキス": "P-drink confirm not shown"})
    assert dropped == ["drink:ブーストエキス"]
    assert d0 not in stats and d1 in stats


def test_play_battle_executes_p_drink_without_ending_turn(tmp_path, monkeypatch):
    """When search picks a P-drink (`a = -2`), play_battle taps the drink slot + 使う (guarded) without ending the turn."""
    import asyncio
    import json
    import time
    from types import SimpleNamespace

    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]

    eval_calls = 0

    def fake_eval(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        nonlocal eval_calls
        eval_calls += 1
        if eval_calls == 1:
            # First decision on T1: pick P-drink slot 0 (`a = -2`).
            st = search.Stats({sim.drink_action(0): (1500.0, 20), 0: (900.0, 20), sim.REST: (100.0, 20)})
            st.objective = objective or "mean"
            st.value = {sim.drink_action(0): 1500.0, 0: 900.0, sim.REST: 100.0}
            st.samples = {sim.drink_action(0): [1500.0], 0: [900.0], sim.REST: [100.0]}
            return st
        # Second decision STILL on T1 (turn did not end!): pick SKIP.
        st = search.Stats({sim.REST: (1500.0, 20)})
        st.objective = objective or "mean"
        st.value = {sim.REST: 1500.0}
        st.samples = {sim.REST: [1500.0]}
        return st

    async def fake_read_piles(r, cat, items):
        return {"手札": [n for n, _ in hand], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": {1: "da"}, "events": {},
                "pass_rank": 3}

    async def fake_read_statuses(r):
        return {"パラメータ上昇量増加": {"pct": 30}, "消費体力減少": {"turns": 3}} if "使う" in taps else {}

    original_drinks = road.read_battle_drinks

    def post_use_bar(source, **kwargs):
        if "使う" in taps and isinstance(source, road.np.ndarray):
            return [(i, name, None) for i, name in enumerate(["センブリソーダ"])]
        return original_drinks(source, **kwargs)

    monkeypatch.setattr(road, "read_battle_drinks", post_use_bar)
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: "使う" in taps)

    async def fake_master_check(r, config):
        return config

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_settled_result(r):
        return View([El("text", (0.2, 0.2, 0.6, 0.08), "1位 1500Pt"),
                     El("text", (0.2, 0.7, 0.6, 0.08), "CLEAR")], 1)

    hud_t1 = {"turns_left": 2, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
              "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None}
    # 2 setup reads + T1 (drink) + T1 again (same turns_left=2, after drink) + end
    huds = iter([hud_t1, hud_t1, hud_t1, hud_t1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    async def fake_read_hud(r, names):
        return dict(hud_t1, skip=True, frame=road.np.zeros((road.H, road.W, 3), dtype=road.np.uint8))

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(search, "evaluate", fake_eval)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "settled_result", fake_settled_result)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)

    pokes: list[tuple[int, int]] = []
    taps: list[str] = []
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def poke(x, y):
        pokes.append((round(x), round(y)))

    async def tap(el, reason=""):
        taps.append(el.text)

    async def send(msg):
        pass

    async def _scene(pred, desc, timeout=12.0):
        if "confirm" in desc:
            return View([El("text", (0.2, 0.2, 0.6, 0.06), "Pドリンク詳細"),
                         El("text", (0.2, 0.3, 0.6, 0.06), "ブーストエキス"),
                         El("button", (0.35, 0.72, 0.3, 0.08), "使う", state="primary")], time.time())
        return View([El("text", (0.05, 0.04, 0.3, 0.05), "残りターン 2"),
                     El("tile", (0.85, 0.39, 0.1, 0.08), "ブーストエキス", tile_class="drink"),
                     El("tile", (0.85, 0.49, 0.1, 0.08), "センブリソーダ", tile_class="drink"),
                     El("button", (0.85, 0.58, 0.12, 0.05), "SKIP")], time.time())

    guard = ProduceGuard()
    r = SimpleNamespace(
        args={"idol": "花海咲季", "rank": "1", "fast": "1"},
        road_stage=None,
        road_trace="test-drink.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        tap=tap,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=["ブーストエキス", "センブリソーダ"],
        battle_spec={"kind": "final", "turns": 2},
        guard=guard,
    ))

    assert res.startswith("CLEAR")
    # Drink slot 0 coordinate was tapped and `使う` was confirmed
    assert (486, 413) in pokes
    assert "使う" in taps
    # Guard audited both drink selection and confirmation taps
    assert len(guard.audit_log) >= 2
    assert all(entry["decision"] == "allow" for entry in guard.audit_log)
    # Mirror consumed slot 0 and preserved slot 1; both actions occurred on turn 1
    assert r.battle_result["drinks"] == ["センブリソーダ"]
    assert r.road_saved["drinks"] == ["ブーストエキス", "センブリソーダ"]
    assert r.road_saved["stage"] is None and r.road_saved["from_turn"] == 1
    assert r.road_saved["stage_key"] == "produce-final"
    rows = [json.loads(line) for line in (tmp_path / "road" / "traces" / "test-drink.jsonl").read_text().splitlines()]
    play_rows = [row for row in rows if row.get("kind") != "final"]
    assert [(row["turn"], row["play"]) for row in play_rows] == [(1, "drink:ブーストエキス"), (1, "SKIP")]


@pytest.mark.parametrize("skip_wins", [False, True])
def test_play_battle_lesson_mode_exits_cleanly_on_perfect(tmp_path, monkeypatch, skip_wins):
    """Lesson mode (`is_lesson=True`, `perfect_score`, `objective='lesson'`) exits cleanly on PERFECT."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]

    seen_eval: list[dict] = []
    real_eval = search.evaluate

    def capture_eval(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        seen_eval.append({
            "is_lesson": s.is_lesson,
            "clear_score": s.clear_score,
            "perfect_score": s.perfect_score,
            "objective": objective,
            "drinks": [d.name if d else None for d in s.drinks],
        })
        if skip_wins:
            stats = search.Stats({sim.drink_action(0): (410., 20), 0: (380., 20), sim.REST: (160., 20)})
            stats.objective = "lesson"
            stats.value = {sim.drink_action(0): 160., 0: 180.05, sim.REST: 180.08}
            return stats
        return real_eval(s, 0.1, random.Random(1), max_rollouts=20, target=target, solver=solver,
                         workers=1, objective=objective)

    async def fake_read_piles(r, cat, items):
        return {"手札": [n for n, _ in hand], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": {1: "vo", 2: "vo"},
                "events": {}, "pass_rank": None}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    hud_t1 = {"turns_left": 3, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
              "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None}
    # Early exit after T1 play (turns_left was 3, battle ends on PERFECT before turns_left == 0)
    huds = iter([hud_t1, hud_t1, hud_t1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(search, "evaluate", capture_eval)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)

    perfect_view = View([
        El("text", (0.2, 0.25, 0.6, 0.08), "PERFECT"),
        El("text", (0.2, 0.40, 0.6, 0.06), "レッスン終了"),
        El("text", (0.2, 0.50, 0.6, 0.06), "獲得パラメータ Vo +90"),
    ], 10.0)
    assert road.battle_over(perfect_view)
    assert road.lesson_over(perfect_view)

    async def step(text, kind="info"):
        pass

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return perfect_view

    skip_taps = []

    async def tap(el, why):
        skip_taps.append(el)

    async def _scene(pred, desc, timeout=12.0):
        return _skip_view()

    r = SimpleNamespace(
        args={"idol": "花海咲季", "fast": "1"},
        road_stage=None,
        road_trace="test-lesson-perfect.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        tap=tap,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=["ブーストエキス"],
        is_lesson=True,
        clear_score=80,
        perfect_score=160,
    ))

    assert res.startswith("PERFECT:")
    assert len(seen_eval) == 1
    assert seen_eval[0] == {
        "is_lesson": True,
        "clear_score": 80,
        "perfect_score": 160,
        "objective": "lesson",
        "drinks": ["ブーストエキス"],
    }
    if skip_wins:
        assert skip_taps == _skip_view().elements
    assert r.battle_result["outcome"] == "PERFECT"
    assert r.battle_result["is_lesson"] is True
    assert r.battle_result["drinks"] == ["ブーストエキス"]


def test_lesson_over_rejects_garbled_clear_hud_and_turn_end_modal():
    """Regression for live Week-14 lesson: PP-OCR `172 CLEARIで` + `夕ーン終了` modal must NOT
    trigger `lesson_over()` / `battle_over()`, while real end-of-lesson screens still trigger."""
    from gk.agent.scene import El, View

    live_week14_modal = View([
        El("dialog", (0.037, 0.5865, 0.9278, 0.3208), "夕ーン終了"),
        El("button", (0.3852, 0.0448, 0.2333, 0.1323), "172 CLEARIで", state="secondary"),
        El("button", (0.037, 0.5865, 0.7667, 0.049), "夕ーン終了", state="dim"),
        El("button", (0.2407, 0.876, 0.2407, 0.0625), "いいえ", state="secondary"),
        El("button", (0.5204, 0.8781, 0.3537, 0.0583), "はい", state="primary"),
        El("text", (0.10, 0.66, 0.80, 0.03), "まだスキルカードを使用することができますが"),
        El("text", (0.10, 0.70, 0.80, 0.03), "本当にターン終了しますか?"),
        El("text", (0.10, 0.74, 0.50, 0.03), "(体力が2回復します)"),
    ], 1.0)
    assert road.is_turn_end_modal(live_week14_modal)
    assert not road.lesson_over(live_week14_modal)
    assert not road.battle_over(live_week14_modal)

    # Top target counter variants (even without a modal open) must never trigger lesson_over/battle_over.
    for hud_text in ("172 CLEARIで", "CLEAR 172", "172 CLEAR", "240 PERFECTIで", "CLEAR"):
        top_hud_only = View([
            El("button", (0.3852, 0.0448, 0.2333, 0.1323), hud_text, state="secondary"),
        ], 2.0)
        assert not road.lesson_over(top_hud_only), f"false positive on top HUD {hud_text!r}"
        assert not road.battle_over(top_hud_only), f"false positive on top HUD {hud_text!r}"

    # Card description mentioning `ターン終了時` is NOT a turn-end confirm modal.
    card_desc_view = View([
        El("text", (0.20, 0.40, 0.60, 0.04), "以降、ターン終了時、集中+1"),
    ], 2.5)
    assert not road.is_turn_end_modal(card_desc_view)

    # Real lesson completion screens MUST still be detected.
    for real_end in (
        View([El("text", (0.2, 0.25, 0.6, 0.08), "PERFECT")], 3.0),
        View([El("text", (0.2, 0.35, 0.6, 0.08), "CLEAR")], 3.1),
        View([El("text", (0.2, 0.40, 0.6, 0.06), "レッスン終了")], 3.2),
        View([El("text", (0.2, 0.50, 0.6, 0.06), "ボーカルが90上昇した")], 3.3),
        View([El("text", (0.2, 0.50, 0.6, 0.06), "155 UP!")], 3.4),
    ):
        assert road.lesson_over(real_end), f"missed real end: {[e.text for e in real_end.elements]}"
        assert road.battle_over(real_end), f"missed real end: {[e.text for e in real_end.elements]}"


def test_card_bands_splits_merged_hand_and_probe_uses_observed_positions_only():
    """Crowded 4–5 card hands merge into one wide label band (> 170 px) and must be split into card centres,
    and wrong-lift probes must stay within the positions actually read."""
    import numpy as np

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    # Simulate a 5-card crowded label strip spanning x=30..510 (width 480 > 170):
    # mostly bright (>200) with dark text pixels (<120) in every column.
    frame[824:852, 30:511] = 240
    frame[834:840, 30:511] = 40

    bands = road.card_bands(frame)
    assert len(bands) == 5
    assert bands[0] < 100 and bands[-1] > 440

    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]
    xs = road.probe_xs(hand, [], tried=270.0, lifted="タイミングの基本", names=["表情の基本", "目線の基本", "ラブリーウインク", "タイミングの基本"])
    assert set(xs) == {107.0, 433.0}
    assert all(abs(x - 270.0) > 30 for x in xs)


def test_play_battle_wrong_lifts_never_confirms_wrong_card_and_returns_deck_items(tmp_path, monkeypatch):
    """When `select_card` repeatedly returns `wrong` (reaching `wrong_lifts >= 2`), `play_battle` must NEVER
    fall through to confirming the wrong card with `poke(x, the detected card height)`; it must deselect and refuse the card
    instead. Also verifies `r.battle_result` includes `deck`, `items`, and `turns`."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]
    items_read = {"初星ブレス": "ターン開始時、好調+1"}

    async def fake_read_piles(r, cat, items):
        return {
            "手札": [n for n, _ in hand],
            "山札": deck[3:],
            "捨札": [],
            "除外": [],
            "counts": {},
            "items": dict(items_read),
        }

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": {1: "vo", 2: "vo"},
                "events": {}, "pass_rank": None}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_nap(r, secs):
        return None

    # Force search to strongly prefer index 2 (ラブリーウインク) first, then index 0 (表情の基本).
    def fake_evaluate(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        out = {}
        for idx in s.hand:
            name = s.cards[idx].name
            val = 1000.0 if name == "ラブリーウインク" else (500.0 if name == "表情の基本" else 100.0)
            out[idx] = (val, 10)
        out[road.sim.REST] = (0.0, 10)
        return out

    pokes: list[tuple[float, float]] = []
    selects: list[tuple[float, str, str]] = []
    wrong_card_confirmed = False

    async def fake_poke(x, y):
        nonlocal wrong_card_confirmed
        pokes.append((float(x), float(y)))
        # If the most recent select_card returned "wrong", a confirming poke at the detected card height is a bug!
        if selects and selects[-1][2] == "wrong" and abs(y - 748.0) < 1e-6:
            wrong_card_confirmed = True

    async def fake_select_card(r, x, meant, cat):
        if meant == "ラブリーウインク":
            selects.append((float(x), meant, "wrong"))
            return ("wrong", "未知カードXYZ")
        selects.append((float(x), meant, "ok"))
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    hud_t1 = {
        "turns_left": 3, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0,
        "hand": hand, "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None,
    }
    # 2 setup reads + 3 wrong-lift retries (wrong_lifts 0, 1, 2 -> refused) + 1 verified play (表情の基本) + end
    huds = iter([hud_t1, hud_t1, hud_t1, hud_t1, hud_t1, hud_t1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(search, "evaluate", fake_evaluate)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    perfect_view = View([
        El("text", (0.2, 0.25, 0.6, 0.08), "PERFECT"),
        El("text", (0.2, 0.40, 0.6, 0.06), "レッスン終了"),
    ], 10.0)

    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return perfect_view

    async def _scene(pred, desc, timeout=12.0):
        return View([], 1.0)

    r = SimpleNamespace(
        args={"idol": "花海咲季", "fast": "1"},
        road_stage=None,
        road_trace="test-wrong-lifts.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=fake_poke,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=[],
        is_lesson=True,
        clear_score=80,
        perfect_score=160,
    ))

    assert res.startswith("PERFECT:")
    assert not wrong_card_confirmed, "play_battle confirmed a card whose select_card verdict was 'wrong'"
    # Verify it hit the 3rd attempt (refusal) and then played the verified fallback card (表情の基本).
    assert any("refusing ラブリーウインク" in s for s in steps), f"expected refusal step in {steps}"
    assert any(meant == "表情の基本" and v == "ok" for _, meant, v in selects), f"expected fallback play in {selects}"
    # Verify r.battle_result exposes real deck, items, and turns.
    assert r.battle_result["deck"] == deck
    assert r.battle_result["items"] == ["初星ブレス"]
    assert r.battle_result["turns"] == 3


def test_play_battle_lesson_advances_turns_with_unreadable_hud(tmp_path, monkeypatch):
    """Regression for Run #2 Week 12 lesson: produce lessons have no exam dial/rivals/score HUD, so
    `read_hud` returns `turns_left=None, hp=None, genki=None, score=None, type=None, mult=None`.
    After a turn-ending card play or `SKIP`, `play_battle` must advance the mirror's turn (`turns_left`
    8 -> 7 -> 6 -> 5, `m.end_turn()` called, `prev_landed=True`) instead of staying stuck on T3 forever."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]

    def lesson_hud(hand_names, rivals=None):
        return {
            "turns_left": None, "mult": None, "type": None, "hp": None, "genki": None, "score": None,
            "hand": [(n, 107.0 + i * 163.0) for i, n in enumerate(hand_names)],
            "rivals": rivals if rivals is not None else [None, None, None, None, None, 2],
            "hand_count": len(hand_names), "hand_partial": False, "frame": None,
        }

    h1 = lesson_hud(["表情の基本", "目線の基本", "ラブリーウインク"])
    h2 = lesson_hud(["表現の基本", "アピールの基本", "ポーズの基本"])
    h3 = lesson_hud(["目線の基本", "ラブリーウインク", "表現の基本"])
    h4 = lesson_hud(["アピールの基本", "ポーズの基本", "表情の基本"])

    async def fake_read_piles(r, cat, items):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, secs):
        return None

    # 2 setup reads + T1 + T2(first+second) + T3(first+second) + T4(first+second) + end
    huds = iter([h1, h1, h1, h2, h2, h3, h3, h4, h4, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    perfect_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "PERFECT")], 10.0)
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return perfect_view

    async def _scene(pred, desc, timeout=12.0):
        return _skip_view()

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1", "script": "表情の基本;SKIP;SKIP;アピールの基本"},
        road_stage=None,
        road_trace="test-lesson-turns.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        tap=_tap_skip,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=[],
        is_lesson=True,
        clear_score=140,
        perfect_score=250,
        battle_spec={"kind": "lesson", "turns": 8, "clear_score": 140, "perfect_score": 250},
    ))

    assert res.startswith("PERFECT:")
    rows = [json.loads(line) for line in (tmp_path / "road" / "traces" / "test-lesson-turns.jsonl").read_text().splitlines()]
    play_rows = [row for row in rows if row.get("kind") != "final"]
    assert [(row["turn"], row["turns_left"], row["play"], row["prev_landed"]) for row in play_rows] == [
        (1, 8, "表情の基本", None),
        (2, 7, "SKIP", True),
        (3, 6, "SKIP", True),
        (4, 5, "アピールの基本", True),
    ]


def test_play_battle_lesson_extra_play_and_swallowed_play_stay_on_same_turn(tmp_path, monkeypatch):
    """On a produce lesson with `turns_left=None`:
    - playing an extra-play card (`大胆不敵`, `turn_over=False`) stays on the same turn;
    - a swallowed turn-ending card play (`played_nothing=True`, even with noisy `rivals` increasing)
      does NOT falsely advance the turn."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["大胆不敵", "表情の基本", "目線の基本", "表現の基本", "アピールの基本", "ポーズの基本"]

    def lesson_hud(hand_names, rivals):
        return {
            "turns_left": None, "mult": None, "type": None, "hp": None, "genki": None, "score": None,
            "hand": [(n, 107.0 + i * 163.0) for i, n in enumerate(hand_names)],
            "rivals": rivals,
            "hand_count": len(hand_names), "hand_partial": False, "frame": None,
        }

    h1 = lesson_hud(["大胆不敵", "表情の基本", "目線の基本"], [None, 10, None, None, None, 0])
    # After 大胆不敵 (+1 play): same turn, remaining 2 cards
    h1_after_extra = lesson_hud(["表情の基本", "目線の基本"], [None, 10, None, None, None, 0])
    # Swallowed play of 表情の基本: same 2 cards still in hand, noisy rivals jumped 0 -> 9
    h1_swallowed = lesson_hud(["表情の基本", "目線の基本"], [None, 19, None, None, None, 9])
    # After SKIP: Turn 2 new hand
    h2 = lesson_hud(["表現の基本", "アピールの基本", "ポーズの基本"], [None, 19, None, None, None, 2])

    async def fake_read_piles(r, cat, items):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, secs):
        return None

    # 2 setup + T1(大胆不敵) + T1(表情の基本 -> swallowed) + T1(SKIP) + T2(first+second, 表現の基本) + end
    huds = iter([h1, h1, h1, h1_after_extra, h1_swallowed, h2, h2, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    perfect_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "CLEAR")], 10.0)
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return perfect_view

    async def _scene(pred, desc, timeout=12.0):
        return _skip_view()

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1", "script": "大胆不敵,表情の基本,SKIP;表現の基本"},
        road_stage=None,
        road_trace="test-lesson-extra-swallow.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        tap=_tap_skip,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=[],
        is_lesson=True,
        clear_score=80,
        perfect_score=160,
        battle_spec={"kind": "lesson", "turns": 8, "clear_score": 80, "perfect_score": 160},
    ))

    assert res.startswith("CLEAR:")
    assert any("the tap played nothing" in s for s in steps)
    rows = [json.loads(line) for line in (tmp_path / "road" / "traces" / "test-lesson-extra-swallow.jsonl").read_text().splitlines()]
    play_rows = [row for row in rows if row.get("kind") != "final"]
    assert [(row["turn"], row["turns_left"], row["play"]) for row in play_rows] == [
        (1, 8, "大胆不敵"),
        (1, 8, "表情の基本"),
        (1, 8, "SKIP"),
        (2, 7, "表現の基本"),
    ]


def test_play_battle_lesson_real_search_advances_and_scores_instead_of_skip_loop(tmp_path, monkeypatch):
    """With real `search.evaluate(..., objective='lesson')` and unreadable lesson HUD (`turns_left=None`),
    advancing turns properly prevents the mirror from thinking 6 turns remain forever and looping `SKIP`."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = [
        "思考の基本+", "成功への道筋", "存在感+", "スタンドプレー+",
        "ステージングの基本", "花萌ゆ季節+", "願いの力+", "眠気", "眠気",
    ]

    def lesson_hud(hand_names):
        return {
            "turns_left": None, "mult": None, "type": None, "hp": None, "genki": None, "score": None,
            "hand": [(n, 107.0 + i * 163.0) for i, n in enumerate(hand_names)],
            "rivals": [None, None, None, None, None, None],
            "hand_count": len(hand_names), "hand_partial": False, "frame": None,
        }

    h1 = lesson_hud(["思考の基本+", "眠気", "眠気"])
    h2 = lesson_hud(["スタンドプレー+", "ステージングの基本", "眠気"])
    h3 = lesson_hud(["願いの力+", "スタンドプレー+", "眠気"])

    async def fake_read_piles(r, cat, items):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, secs):
        return None

    # 3-turn lesson: 2 setup + T1 + T2(first+second) + T3(first+second) + end
    huds = iter([h1, h1, h1, h2, h2, h3, h3, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    perfect_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "PERFECT")], 10.0)

    async def step(text, kind="info"):
        pass

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return perfect_view

    async def _scene(pred, desc, timeout=12.0):
        return View([], 1.0)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1"},
        road_stage=None,
        road_trace="test-lesson-real-search.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.15,
        drinks=[],
        is_lesson=True,
        clear_score=30,
        perfect_score=60,
        battle_spec={"kind": "lesson", "turns": 3, "clear_score": 30, "perfect_score": 60},
    ))

    assert res.startswith("PERFECT:")
    rows = [json.loads(line) for line in (tmp_path / "road" / "traces" / "test-lesson-real-search.jsonl").read_text().splitlines()]
    play_rows = [row for row in rows if row.get("kind") != "final"]
    assert [row["turn"] for row in play_rows] == [1, 2, 3]
    assert [row["turns_left"] for row in play_rows] == [3, 2, 1]
    assert any(row["play"] != "SKIP" for row in play_rows)
    assert play_rows[-1]["sim_after"]["score"] > 0


def test_read_battle_drinks_extracts_scene_tiles_and_frame_icons(tmp_path):
    """read_battle_drinks reads right-side and bottom-left tile scenes plus circular battle frame icons."""
    import json

    import cv2
    import numpy as np

    from gk.agent.scene import El, View

    # 1. Right-side battle drink column (x >= 0.80, 0.35 <= y <= 0.65), sorted top-to-bottom.
    right_view = View([
        El("tile", (0.86, 0.53, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
        El("tile", (0.86, 0.40, 0.09, 0.06), "ミックススムージー", tile_class="drink"),
        El("tile", (0.86, 0.46, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
        El("tile", (0.86, 0.25, 0.09, 0.06), "ブーストエキス", tile_class="drink"),  # outside y range
        El("tile", (0.86, 0.43, 0.09, 0.06), "表情の基本", tile_class="card"),  # non-drink tile
    ], 1.0)
    got_right = road.read_battle_drinks(right_view)
    assert [(idx, name) for idx, name, _ in got_right] == [
        (0, "ミックススムージー"),
        (1, "ビタミンドリンク"),
        (2, "ビタミンドリンク"),
    ]
    assert got_right[0][2][1] < got_right[1][2][1] < got_right[2][2][1]

    # 2. Bottom-left battle drink bar (y >= 0.85, x <= 0.45), sorted left-to-right.
    bottom_view = View([
        El("tile", (0.28, 0.90, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
        El("tile", (0.04, 0.90, 0.09, 0.06), "初星ホエイプロテイン", tile_class="drink"),
        El("tile", (0.16, 0.90, 0.09, 0.06), "ブーストエキス", tile_class="drink"),
    ], 2.0)
    got_bottom = road.read_battle_drinks(bottom_view)
    assert [(idx, name) for idx, name, _ in got_bottom] == [
        (0, "初星ホエイプロテイン"),
        (1, "ブーストエキス"),
        (2, "ビタミンドリンク"),
    ]
    assert got_bottom[0][2][0] < got_bottom[1][2][0] < got_bottom[2][2][0]

    # 3. Synthetic 540x960 BGR frame with icons away from the usual drink bar.
    slots = [(217, 352), (280, 352)]
    zroot = tmp_path / "zukan"
    (zroot / "icons").mkdir(parents=True)
    icon_a = np.zeros((96, 96, 3), np.uint8)
    cv2.circle(icon_a, (48, 48), 32, (220, 120, 40), -1)
    cv2.rectangle(icon_a, (30, 26), (66, 70), (240, 240, 240), -1)
    icon_b = np.zeros((96, 96, 3), np.uint8)
    cv2.circle(icon_b, (48, 48), 32, (40, 60, 220), -1)
    cv2.line(icon_b, (24, 24), (72, 72), (255, 255, 0), 8)
    cv2.imwrite(str(zroot / "icons" / "a.png"), icon_a)
    cv2.imwrite(str(zroot / "icons" / "b.png"), icon_b)
    (zroot / "zukan.json").write_text(json.dumps({
        "kinds": {
            "drink": [
                {"id": "d1", "name": "ミックススムージー", "icon": "icons/a.png"},
                {"id": "d2", "name": "ビタミンドリンク", "icon": "icons/b.png"},
            ]
        }
    }))
    frame = np.full((960, 540, 3), 128, np.uint8)
    for icon, (cx, cy) in ((icon_a, slots[0]), (icon_b, slots[1])):
        patch = cv2.resize(icon, (52, 52), interpolation=cv2.INTER_AREA)
        frame[cy - 26:cy + 26, cx - 26:cx + 26] = patch
    got_frame = road.read_battle_drinks(frame, zukan_root=zroot)
    assert got_frame == [
        (0, "ミックススムージー", slots[0]),
        (1, "ビタミンドリンク", slots[1]),
    ]


def test_play_battle_populates_drinks_from_live_screen_when_caller_passes_empty(tmp_path, monkeypatch):
    """When produce.py passes drinks=[] on resume/after 相談, play_battle populates drinks from live battle tiles."""
    import asyncio
    import json
    import time
    from types import SimpleNamespace

    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]
    seen_drinks: list[list[str | None]] = []

    def fake_eval(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        seen_drinks.append([d.name if d else None for d in s.drinks])
        if len(seen_drinks) == 1:
            st = search.Stats({sim.drink_action(0): (1800.0, 20), sim.REST: (100.0, 20)})
            st.objective = objective or "mean"
            st.value = {sim.drink_action(0): 1800.0, sim.REST: 100.0}
            st.samples = {sim.drink_action(0): [1800.0], sim.REST: [100.0]}
            return st
        st = search.Stats({sim.REST: (1800.0, 20)})
        st.objective = objective or "mean"
        st.value = {sim.REST: 1800.0}
        st.samples = {sim.REST: [1800.0]}
        return st

    async def fake_read_piles(r, cat, items):
        return {"手札": [n for n, _ in hand], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 1000, "da": 1000, "vi": 1000}, "later": {1: "da"}, "events": {},
                "pass_rank": 3}

    async def fake_read_statuses(r):
        return {"好調": {"turns": 3}} if "使う" in taps else {}

    original_drinks = road.read_battle_drinks

    def post_use_bar(source, **kwargs):
        if "使う" in taps and isinstance(source, road.np.ndarray):
            return [(i, name, None) for i, name in enumerate(["ビタミンドリンク"] * 2)]
        return original_drinks(source, **kwargs)

    monkeypatch.setattr(road, "read_battle_drinks", post_use_bar)
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: "使う" in taps)

    async def fake_master_check(r, config):
        return config

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return False

    async def fake_nap(r, secs):
        pass

    async def fake_settled_result(r):
        return View([El("text", (0.2, 0.2, 0.6, 0.08), "1位 1800Pt"),
                     El("text", (0.2, 0.7, 0.6, 0.08), "CLEAR")], 1)

    hud_t1 = {"turns_left": 2, "mult": 1000, "type": "vo", "hp": 30, "genki": 0, "score": 0, "hand": hand,
              "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None}
    huds = iter([hud_t1, hud_t1, hud_t1, hud_t1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    async def fake_read_hud(r, names):
        return dict(hud_t1, skip=True, frame=road.np.zeros((road.H, road.W, 3), dtype=road.np.uint8))

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(search, "evaluate", fake_eval)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "settled_result", fake_settled_result)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    battle_drinks_view = View([
        El("tile", (0.86, 0.40, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
        El("tile", (0.86, 0.46, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
        El("tile", (0.86, 0.53, 0.09, 0.06), "ビタミンドリンク", tile_class="drink"),
    ], 1.0)

    pokes: list[tuple[int, int]] = []
    taps: list[str] = []

    async def step(text, kind="info"):
        pass

    async def poke(x, y):
        pokes.append((round(x), round(y)))

    async def tap(el, reason=""):
        taps.append(el.text)

    async def send(msg):
        pass

    async def _scene(pred, desc, timeout=12.0):
        if "confirm" in desc:
            return View([El("text", (0.2, 0.2, 0.6, 0.06), "Pドリンク詳細"),
                         El("text", (0.2, 0.28, 0.6, 0.06), "ビタミンドリンク"),
                         El("button", (0.35, 0.72, 0.3, 0.08), "使う", state="primary")], time.time())
        return View([*battle_drinks_view.elements, El("button", (0.85, 0.58, 0.12, 0.05), "SKIP")], time.time())

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "rank": "1", "fast": "1"},
        road_stage=None,
        road_trace="test-live-drink-sync.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None, view=battle_drinks_view),
        step=step,
        poke=poke,
        tap=tap,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(r, budget=0.1, drinks=[]))

    assert res.startswith("CLEAR")
    assert seen_drinks[0] == ["ビタミンドリンク", "ビタミンドリンク", "ビタミンドリンク"]
    assert "使う" in taps
    assert r.battle_result["drinks"] == ["ビタミンドリンク", "ビタミンドリンク"]


def test_drink_screen_coord_and_mirror_slot_compaction_any_order():
    """Mirror.play_drink tombstones slots while the live UI compacts remaining drinks; drink_screen_coord maps both."""
    from gk.exam.effects import load_cards

    lib = load_cards()
    coords = [(45, 900), (110, 900), (174, 900)]

    def detect(m):
        return [(i, name, coords[i]) for i, name in enumerate(m.remaining_drinks())]

    # Run #2 Week 6 Lesson sequence: ['ミックススムージー', 'ビタミンドリンク', 'ビタミンドリンク'], use slot 1 -> 2 -> 0.
    m = road.Mirror(["表情の基本"], [10.0] * 6, 30, lib, drinks=["ミックススムージー", "ビタミンドリンク", "ビタミンドリンク"])
    assert road.drink_screen_coord(m.s.drinks, 1, live_drinks=detect(m)) == (1, (110, 900))
    assert m.play_drink(1) == "ビタミンドリンク"
    assert [d.name if d else None for d in m.s.drinks] == ["ミックススムージー", None, "ビタミンドリンク"]
    # Slot 2 compacted leftward to screen slot 1 (110, 900), NOT empty slot 2 (174, 900)!
    assert road.drink_screen_coord(m.s.drinks, 2, live_drinks=detect(m)) == (1, (110, 900))
    assert road.drink_screen_coord(m.s.drinks, 0, live_drinks=detect(m)) == (0, (45, 900))
    assert m.play_drink(2) == "ビタミンドリンク"
    assert road.drink_screen_coord(m.s.drinks, 0, live_drinks=detect(m)) == (0, (45, 900))
    assert m.play_drink(0) == "ミックススムージー"
    assert m.remaining_drinks() == []

    # Order: slot 1 -> slot 0 -> slot 2.
    m2 = road.Mirror(["表情の基本"], [10.0] * 6, 30, lib, drinks=["ミックススムージー", "ビタミンドリンク", "ブーストエキス"])
    assert road.drink_screen_coord(m2.s.drinks, 1, live_drinks=detect(m2)) == (1, (110, 900))
    m2.play_drink(1)
    assert road.drink_screen_coord(m2.s.drinks, 0, live_drinks=detect(m2)) == (0, (45, 900))
    m2.play_drink(0)
    assert road.drink_screen_coord(m2.s.drinks, 2, live_drinks=detect(m2)) == (0, (45, 900))
    m2.play_drink(2)
    assert m2.remaining_drinks() == []

    # Live scan override takes exact coordinate by matching drink name.
    m3 = road.Mirror(["表情の基本"], [10.0] * 6, 30, lib, drinks=["ミックススムージー", "ビタミンドリンク", "ビタミンドリンク"])
    m3.play_drink(1)
    live = [(0, "ミックススムージー", (45, 900)), (1, "ビタミンドリンク", (110, 900))]
    assert road.drink_screen_coord(m3.s.drinks, 2, live_drinks=live) == (1, (110, 900))
    assert road.drink_screen_coord(m3.s.drinks, 0, live_drinks=live[1:]) is None
    assert road.drink_screen_coord(m3.s.drinks, 2, live_drinks=[]) is None


def test_use_drink_confirms_secondary_modal_and_dismisses_when_use_missing(monkeypatch):
    """use_drink confirms secondary `決定` modals and dismisses cleanly when `使う` does not appear."""
    import asyncio
    from types import SimpleNamespace

    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View

    async def fake_nap(r, secs):
        pass

    monkeypatch.setattr(road, "nap", fake_nap)

    # Case 1: `使う` followed by a secondary `決定` confirmation modal.
    pokes1: list[tuple[int, int]] = []
    taps1: list[str] = []

    async def poke1(x, y):
        pokes1.append((round(x), round(y)))

    async def tap1(el, reason=""):
        taps1.append(el.text)

    async def scene1(pred, desc, timeout=5.0):
        if "confirm" in desc:
            return View([El("text", (0.20, 0.1, 0.6, 0.06), "Pドリンク詳細"),
                         El("text", (0.20, 0.20, 0.6, 0.06), "ビタミンドリンク"),
                         El("button", (0.35, 0.72, 0.3, 0.08), "使う", state="primary")], 1.0)
        if "post" in desc:
            return View([El("text", (0.20, 0.10, 0.6, 0.06), "Pドリンク詳細"),
                         El("text", (0.20, 0.20, 0.6, 0.06), "ビタミンドリンク"),
                         El("button", (0.35, 0.72, 0.3, 0.08), "決定", state="primary")], 2.0)
        return View([], 3.0)

    guard = ProduceGuard()
    r1 = SimpleNamespace(poke=poke1, tap=tap1, _scene=scene1, service=SimpleNamespace(view=None))
    ok1 = asyncio.run(road.use_drink(
        r1, 1, "ビタミンドリンク", coord=(110, 900), guard=guard, cur_view=View([], 0.0)
    ))
    assert ok1 is True
    assert pokes1 == [(110, 900)]
    assert taps1 == ["使う", "決定"]
    assert len(guard.audit_log) == 3

    # Case 2: no confirm or dismiss target means no second tap.
    pokes2: list[tuple[int, int]] = []
    taps2: list[str] = []

    async def poke2(x, y):
        pokes2.append((round(x), round(y)))

    async def tap2(el, reason=""):
        taps2.append(el.text)

    async def scene2(pred, desc, timeout=5.0):
        v = View([El("text", (0.2, 0.4, 0.6, 0.05), "使用できません")], 1.0)
        if not pred(v):
            raise TimeoutError("no 使う")
        return v

    r2 = SimpleNamespace(poke=poke2, tap=tap2, _scene=scene2, service=SimpleNamespace(view=None))
    ok2 = asyncio.run(road.use_drink(r2, 2, "ビタミンドリンク", coord=(174, 900)))
    assert ok2 is False
    assert pokes2 == [(174, 900)]
    assert taps2 == []


def test_read_battle_drinks_handles_android_shift_ssr_rainbow_border_and_empty_slot(tmp_path):
    """read_battle_drinks matches Android-shifted and DMM-PC slot centres, ignores SSR rainbow borders, and rejects empty slots."""
    import json

    import cv2
    import numpy as np

    zroot = tmp_path / "zukan"
    (zroot / "icons").mkdir(parents=True)

    # Square P図鑑 templates (96x96) with distinct inner drink art + outer square rarity border.
    icon_a = np.full((96, 96, 3), 240, np.uint8)
    cv2.rectangle(icon_a, (0, 0), (95, 95), (200, 120, 60), 10)  # square outer border
    cv2.rectangle(icon_a, (30, 22), (66, 74), (210, 90, 20), -1)  # blue shaker body
    cv2.circle(icon_a, (48, 50), 12, (255, 255, 255), 3)

    icon_b = np.full((96, 96, 3), 240, np.uint8)
    cv2.rectangle(icon_b, (0, 0), (95, 95), (40, 180, 250), 10)  # square outer border
    cv2.rectangle(icon_b, (32, 34), (64, 72), (60, 180, 240), -1)  # yellow/orange cup
    cv2.circle(icon_b, (48, 52), 11, (200, 90, 210), -1)  # purple emblem
    cv2.line(icon_b, (52, 34), (68, 18), (220, 80, 80), 4)  # straw

    cv2.imwrite(str(zroot / "icons" / "a.png"), icon_a)
    cv2.imwrite(str(zroot / "icons" / "b.png"), icon_b)
    (zroot / "zukan.json").write_text(json.dumps({
        "kinds": {
            "drink": [
                {"id": "d1", "name": "初星ホエイプロテイン", "icon": "icons/a.png"},
                {"id": "d2", "name": "厳選初星マキアート", "icon": "icons/b.png"},
            ]
        }
    }))

    def draw_battle_circle(canvas: np.ndarray, icon: np.ndarray, center: tuple[int, int], *, ssr_rainbow: bool) -> None:
        cx, cy = center
        sz = 50
        half = sz // 2
        patch = cv2.resize(icon, (sz, sz), interpolation=cv2.INTER_AREA)
        yy, xx = np.ogrid[:sz, :sz]
        c = (sz - 1) / 2.0
        dist = np.hypot(xx - c, yy - c)
        inside = dist <= 23.0
        roi = canvas[cy - half:cy + half, cx - half:cx + half]
        roi[inside] = patch[inside]
        if ssr_rainbow:
            # High-contrast rainbow ring at r in [19.5, 24.0], mimicking live SSR battle P-drink borders.
            ring = (dist >= 19.5) & (dist <= 24.0)
            angles = (np.degrees(np.arctan2(yy - c, xx - c)) + 180.0) / 2.0  # OpenCV hue [0, 180)
            hsv_ring = np.zeros((sz, sz, 3), np.uint8)
            hsv_ring[:, :, 0] = np.clip(angles, 0, 179).astype(np.uint8)
            hsv_ring[:, :, 1] = 255
            hsv_ring[:, :, 2] = 255
            bgr_ring = cv2.cvtColor(hsv_ring, cv2.COLOR_HSV2BGR)
            roi[ring] = bgr_ring[ring]

    def draw_empty_slot(canvas: np.ndarray, center: tuple[int, int]) -> None:
        cx, cy = center
        cv2.circle(canvas, (cx, cy), 22, (150, 150, 150), 2)
        cv2.rectangle(canvas, (cx - 7, cy - 6), (cx + 7, cy + 10), (210, 210, 210), 1)
        cv2.line(canvas, (cx + 2, cy - 6), (cx + 6, cy - 12), (210, 210, 210), 1)

    # 1. Android ADB shifted centres ((52, 898), (114, 899), empty at (176, 899)) with SSR rainbow borders.
    android_frame = np.full((960, 540, 3), 120, np.uint8)
    draw_battle_circle(android_frame, icon_a, (52, 898), ssr_rainbow=True)
    draw_battle_circle(android_frame, icon_b, (114, 899), ssr_rainbow=True)
    draw_empty_slot(android_frame, (176, 899))

    got_android = road.read_battle_drinks(android_frame, zukan_root=zroot)
    assert [(idx, name) for idx, name, _ in got_android] == [
        (0, "初星ホエイプロテイン"),
        (1, "厳選初星マキアート"),
    ]
    assert abs(got_android[0][2][0] - 52) <= 1 and abs(got_android[0][2][1] - 898) <= 1
    assert abs(got_android[1][2][0] - 114) <= 1 and abs(got_android[1][2][1] - 899) <= 1

    # 2. Non-canonical scaled frame (436x778 Android preview) still returns canonical 540x960 coordinates.
    scaled_android = cv2.resize(android_frame, (436, 778), interpolation=cv2.INTER_AREA)
    got_scaled = road.read_battle_drinks(scaled_android, zukan_root=zroot)
    assert [(idx, name) for idx, name, _ in got_scaled] == [
        (0, "初星ホエイプロテイン"),
        (1, "厳選初星マキアート"),
    ]
    assert abs(got_scaled[0][2][0] - 52) <= 2 and abs(got_scaled[0][2][1] - 898) <= 2
    assert abs(got_scaled[1][2][0] - 114) <= 2 and abs(got_scaled[1][2][1] - 899) <= 2

    # 3. DMM PC centres ((45, 900), (110, 900), empty at (174, 900)) also match and refine to PC centres.
    pc_frame = np.full((960, 540, 3), 90, np.uint8)
    draw_battle_circle(pc_frame, icon_b, (45, 900), ssr_rainbow=True)
    draw_battle_circle(pc_frame, icon_a, (110, 900), ssr_rainbow=False)
    draw_empty_slot(pc_frame, (174, 900))

    got_pc = road.read_battle_drinks(pc_frame, zukan_root=zroot)
    assert [(idx, name) for idx, name, _ in got_pc] == [
        (0, "厳選初星マキアート"),
        (1, "初星ホエイプロテイン"),
    ]
    assert abs(got_pc[0][2][0] - 45) <= 1 and abs(got_pc[0][2][1] - 900) <= 1
    assert abs(got_pc[1][2][0] - 110) <= 1 and abs(got_pc[1][2][1] - 900) <= 1


def test_skip_shown_and_skip_region_handle_dmm_pc_and_android_safearea():
    """SKIP button detection must work on both zero-cutout DMM PC (y=592..612) and Android SafeArea
    (+14..+20 px vertical shift), while rejecting blank, dimmed, or solid-white frames."""
    import numpy as np

    def make_skip(dy: int) -> np.ndarray:
        f = np.full((960, 540, 3), 80, np.uint8)
        f[:, :, 0] = 200  # bluish stage background, no dark pixels outside SKIP
        f[592 + dy:612 + dy, 476:524] = 255
        f[592 + dy:612 + dy, 476:482] = 160
        f[598 + dy:604 + dy, 492:506] = 30
        return f

    assert road.skip_shown(make_skip(0))
    assert road.skip_shown(make_skip(14))
    assert road.skip_shown(make_skip(18))
    assert not road.skip_shown(np.full((960, 540, 3), 255, np.uint8))
    assert not road.skip_shown((make_skip(18) * 0.5).astype(np.uint8))
    # HUD["skip"] spans both DMM PC and Android SKIP text bands.
    rx, ry, rw, rh = road.HUD["skip"]
    assert rx <= 471 and rx + rw >= 528 and ry <= 586 and ry + rh >= 630


def test_hp_box_and_shield_box_follow_android_safearea_shift():
    """Android SafeArea shifts the stamina bar, cyan shield (+14 px), and green heart (+16..+20 px)
    downward; `shield_box` and `hp_box` must derive `y` dynamically while keeping DMM PC unchanged."""
    import cv2
    import numpy as np

    cyan = (255, 240, 60)
    green = (40, 230, 60)

    # Android lesson frame geometry: cyan shield at (477..502, 147..169), green stamina bar at y=155..162,
    # green heart at (399..421, 176..193).
    f = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f, (477, 147), (501, 168), cyan, -1)
    cv2.rectangle(f, (390, 155), (444, 161), green, -1)  # stamina bar above heart (h=7, must be ignored)
    cv2.rectangle(f, (399, 176), (420, 192), green, -1)  # heart (w=22, h=17)

    sb = road.shield_box(f)
    assert sb == (474, 145, 31, 28)

    hb = road.hp_box(f)
    assert hb is not None
    assert hb[0] == 423 and hb[1] == 172 and hb[3] == 28 and 40 <= hb[2] <= 55

    # Shifted bisected 2-digit cyan shield on Android (6 px top cap at y=148).
    f2 = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f2, (485, 148), (511, 153), cyan, -1)
    cv2.rectangle(f2, (492, 166), (504, 170), cyan, -1)
    assert road.shield_box(f2) == (482, 146, 33, 28)


def test_card_bands_detects_android_shifted_bright_and_dimmed_cards():
    """Android SafeArea shifts hand label strips to y=832..854, and unplayable cards have dimmed grey
    low-saturation label strips (~118 gray with dark text < 60); all 3 cards must be detected."""
    import numpy as np

    f = np.full((960, 540, 3), 185, np.uint8)
    f[:, :, 0] = 210  # slightly tinted background so gaps aren't achromatic dimmed cards
    # Two bright playable cards at x=50..181 and x=204..335, y=832..855
    for x0, x1 in ((50, 181), (204, 335)):
        f[832:856, x0:x1] = 238
        f[840:848, x0 + 10:x1 - 10] = 45
    # Third dimmed/unplayable card at x=358..489, y=832..855 (neutral grey ~118 with dark text)
    f[832:856, 358:489] = 118
    f[840:848, 368:479] = 25

    bands = road.card_bands(f)
    assert len(bands) == 3
    assert abs(bands[0] - 115.5) <= 2 and abs(bands[1] - 269.5) <= 2 and abs(bands[2] - 423.5) <= 2


def test_read_hud_exam_genki_inv_fallback(monkeypatch):
    """A missed exam dial stays unknown and a cyan shield can recover 0 from inverted digits."""
    import asyncio
    from types import SimpleNamespace

    import cv2
    import numpy as np

    f = np.full((960, 540, 3), 40, np.uint8)
    cv2.rectangle(f, (477, 147), (501, 168), (255, 240, 60), -1)  # Android shifted cyan shield
    cv2.rectangle(f, (399, 176), (420, 192), (40, 230, 60), -1)   # Android shifted green heart

    calls = []

    async def fake_ocr_regions(r, frame, regions):
        calls.append(dict(regions))
        assert "skip" in regions and "lesson_turn" not in regions and "genki_inv" in regions
        return {
            "mult": [],
            "score": [],
            "hand": [el("静かな意志", 60, 836, 90, 20)],
            "skip": [el("SKIP", 480, 614, 40, 14)],
            "turn": [el("残口", 40, 76, 30, 19)],
            "hp": [el("28", 425, 172, 30, 22)],
            "genki": [],
            "genki_inv": [el("0", 476, 147, 22, 22)],
            **{k: [] for k in regions if k.startswith("rival")},
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)

    async def get_frame():
        return f

    r = SimpleNamespace(frame=get_frame)
    hud = asyncio.run(road.read_hud(r, ["静かな意志"]))
    assert len(calls) == 1
    assert hud["turns_left"] is None
    assert hud["hp"] == 28
    assert hud["genki"] == 0
    assert hud["skip"] is True
    assert [n for n, _ in hud["hand"]] == ["静かな意志"]


def test_our_column_and_type_by_colour_handle_android_safearea():
    """Shifted exam ranking column white dividers (+18 px) and shifted multiplier colour band (+18 px)
    still match on Android SafeArea while keeping DMM PC behaviour identical."""
    import numpy as np

    f = np.zeros((960, 540, 3), np.uint8)
    for x in (328, 329, 330, 443, 533):
        f[30:136, x] = 255  # shifted +18 px from DMM PC's 12:118
    assert road.our_column(f) == (443, 533)
    assert len(road.rival_columns(f)) == 5

    # Orange (Vi) multiplier text shifted down to y=82..104
    f_vi = np.zeros((960, 540, 3), np.uint8)
    f_vi[84:102, 95:160] = (0, 140, 255)  # BGR orange -> HSV hue ~17 (vi)
    assert road.type_by_colour(f_vi) == "vi"


def test_page_entries_ignores_effect_line_names_like_parameter_plus_13():
    """Corrupted P図鑑 entries shaped like effect lines (`パラメータ+13`) must never match card effect lines
    in `所持スキルカード` (`パラメータ+13`, `パラメータ+6`) as card titles; those lines stay effect text."""
    names = ["ステップの基本", "ステージングの基本+", "パラメータ+13", "国民的アイドル"]
    page = [
        el("手札(2)", 30, 140, 80, 20),
        el("ステップの基本", 142, 180, 110, 20),
        el("パラメータ+6", 142, 210, 95, 18),
        el("集中+1", 142, 232, 60, 18),
        el("ステージングの基本+", 142, 290, 130, 20),
        el("パラメータ+13", 142, 320, 100, 18),
    ]
    piles = road.parse_piles([page], names)
    assert piles["手札"] == ["ステップの基本", "ステージングの基本+"]
    assert "パラメータ+13" not in piles["手札"]
    assert "パラメータ+6" in piles["texts"]["ステップの基本"]
    assert "パラメータ+13" in piles["texts"]["ステージングの基本+"]


def test_tooltip_box_detects_dmm_pc_and_android_safearea():
    """`tooltip_box` finds both DMM PC tooltips (x=68..470, bottom y≈607) and Android SafeArea shifted/inset
    tooltips (x=84..456, bottom y≈640), while returning None on frames with no tooltip."""
    import numpy as np

    # DMM PC tooltip: white box x=68..470, y=420..607
    f_pc = np.full((960, 540, 3), 60, np.uint8)
    f_pc[420:608, 68:470] = 248
    assert road.tooltip_box(f_pc) == (420, 607)

    # Android SafeArea tooltip: shifted down +30 px and inset horizontally to x=84..456, y=450..640
    f_and = np.full((960, 540, 3), 60, np.uint8)
    f_and[450:641, 84:456] = 248
    assert road.tooltip_box(f_and) == (450, 640)

    # Blank stage frame: no tooltip
    assert road.tooltip_box(np.full((960, 540, 3), 60, np.uint8)) is None


def test_snap_hand_preserves_android_narrow_three_card_bands():
    """When all 3 label strips are detected on Android SafeArea ([115.5, 269.5, 423.5]), `snap_hand` keeps
    the actual strip centres instead of overwriting them with DMM PC's 163 px spacing ([107, 270, 433])."""
    hand = [("静かな意志", 112.0), ("ステップの基本", 270.0), ("国民的アイドル", 425.0)]
    bands = [115.5, 269.5, 423.5]
    assert road.snap_hand(hand, bands) == [
        ("静かな意志", 115.5),
        ("ステップの基本", 269.5),
        ("国民的アイドル", 423.5),
    ]


def test_drag_card_emits_upward_swipe_sequence(monkeypatch):
    """`drag_card` sends a clean upward touch/mouse drag (`down` at the detected card height -> rising `move` -> `up` at the release height)."""
    import asyncio
    from types import SimpleNamespace

    events: list[tuple[str, float, float]] = []

    async def fake_poke(x, y, kind="tap", **extra):
        events.append((kind, float(x), float(y)))

    async def fake_nap(r, secs):
        return None

    monkeypatch.setattr(road, "nap", fake_nap)
    r = SimpleNamespace(poke=fake_poke)
    asyncio.run(road.drag_card(r, 270.0, 748, 362, steps=4, duration=0.1))

    assert events[0] == ("down", 270.0, 748.0)
    assert events[-1] == ("up", 270.0, 362.0)
    moves = [y for kind, x, y in events if kind == "move"]
    assert len(moves) == 4
    assert all(a > b for a, b in zip(moves, moves[1:]))
    assert moves[-1] == 362.0


def test_play_battle_falls_back_to_drag_and_remembers_for_battle(tmp_path, monkeypatch):
    """When tap-confirm fails to land on Android (attempt 0), `play_battle` falls back to upward `drag_card`
    on attempt 1, and once drag lands it remembers `prefer_drag=True` for subsequent plays in the same battle."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    zukan_dir = tmp_path / "zukan"
    zukan_dir.mkdir(parents=True)
    (zukan_dir / "zukan.json").write_text(json.dumps({"kinds": {"item": [], "card": []}}))

    deck = ["表現の基本", "アピールの基本", "ポーズの基本", "大胆不敵", "表情の基本", "ステップの基本"]

    def lesson_hud(hand_names, turns_left):
        xs = [115.5, 269.5, 423.5][:len(hand_names)]
        return {
            "turns_left": turns_left,
            "mult": 100,
            "type": "vo",
            "hp": 28,
            "genki": 0,
            "score": None,
            "hand": list(zip(hand_names, xs)),
            "select": False,
            "skip": True,
            "rivals": [None, None, None, None, None, None],
            "frame": None,
        }

    h1 = lesson_hud(["表現の基本", "アピールの基本", "ポーズの基本"], 8)
    h2 = lesson_hud(["アピールの基本", "ポーズの基本", "ステップの基本"], 7)

    async def fake_read_piles(r, cat, items):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_select_card(r, x, meant, cat):
        return ("ok", meant)

    async def fake_read_refusal(r):
        return None

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, secs):
        return None

    pokes: list[tuple[str, float, float]] = []

    async def fake_poke(x, y, kind="tap", **extra):
        pokes.append((kind, round(float(x), 1), round(float(y), 1)))

    async def fake_landed(r, names, sig):
        # Simulate Android: only an upward drag (`up` at the release height) lands a card play; tap-confirm never does.
        return bool(pokes) and pokes[-1][0] == "up" and pokes[-1][2] == 362.0

    # 2 setup + T1 (表現の基本) + T2 (first+second, アピールの基本) + end
    huds = iter([h1, h1, h1, h2, h2, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "read_refusal", fake_read_refusal)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    clear_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "CLEAR")], 10.0)
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return clear_view

    async def _scene(pred, desc, timeout=12.0):
        return View([], 1.0)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1", "script": "表現の基本;アピールの基本"},
        road_stage=None,
        road_trace="test-android-drag-fallback.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=fake_poke,
        scene=scene,
        _scene=_scene,
    )
    res = asyncio.run(road.play_battle(
        r,
        budget=0.1,
        drinks=[],
        is_lesson=True,
        clear_score=80,
        perfect_score=160,
        battle_spec={"kind": "lesson", "turns": 8, "clear_score": 80, "perfect_score": 160},
    ))

    assert res.startswith("CLEAR:")
    # Turn 1 retried once via drag and learned prefer_drag=True; Turn 2 landed on attempt 0 with zero retries.
    assert sum("the play did not land; again" in s for s in steps) == 1
    assert any("using drag-to-play for this battle" in s for s in steps)
    up_events = [e for e in pokes if e[0] == "up"]
    assert len(up_events) == 2


def test_android_exam_hud_detectors_find_shifted_column_dial_hp_and_shield(monkeypatch):
    """Regression for live Android Week-10 中間試験: display-cutout SafeArea shifts the exam ranking row
    to y=55..165, the dark-blue turn dial to (x=23..93, y=56..147), the cyan shield to y=176, and the
    green HP heart to y=204. All four detectors must locate them and `read_hud` must NOT add `lesson_turn`."""
    import asyncio
    from types import SimpleNamespace

    import cv2
    import numpy as np

    f = np.full((960, 540, 3), 40, np.uint8)
    # Shifted Android exam ranking row (y=55..165): white divider at x=325 and 6th-place frame at x=433..519
    for x in (325, 326, 433, 434, 519):
        f[55:165, x] = 250
    # Shifted Android exam dark-blue circular turn dial at x=23..93, y=56..147
    cv2.circle(f, (58, 102), 34, (100, 50, 30), -1)  # BGR dark blue -> HSV H~110, S~178, V=100
    # Shifted Android exam cyan shield at (477, 176) and green heart at (398, 204)
    cv2.rectangle(f, (477, 176), (501, 196), (255, 240, 60), -1)
    cv2.rectangle(f, (398, 204), (419, 219), (40, 230, 60), -1)

    assert road.our_column(f) == (433, 519)
    assert len(road.rival_columns(f)) == 5
    tb = road.turn_dial_box(f)
    assert tb is not None and 28 <= tb[0] <= 40 and 70 <= tb[1] <= 90 and tb[2:] == (48, 52)
    sb = road.shield_box(f)
    assert sb is not None and 170 <= sb[1] <= 178
    hb = road.hp_box(f)
    assert hb is not None and 196 <= hb[1] <= 204

    seen_regions: dict = {}
    calls = 0

    async def fake_ocr_regions(r, frame, regions):
        nonlocal calls
        calls += 1
        seen_regions.update(regions)
        return {
            "mult": [el("ビジュアル696%", 92, 88, 76, 36)],
            "score": [el("0", 442, 140, 20, 22)],
            "hand": [el("軌道修正", 390, 838, 72, 18)],
            "skip": [el("SKIP", 480, 610, 40, 16)],
            "turn": [el("4", 46, 90, 24, 30)],
            "hp": [el("36", 425, 200, 28, 22)],
            "genki": [el("0", 480, 176, 18, 20)],
            "genki_inv": [el("0", 480, 176, 18, 20)],
            **{k: [] for k in regions if k.startswith("rival")},
        }

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)

    async def get_frame():
        return f

    hud = asyncio.run(road.read_hud(SimpleNamespace(frame=get_frame), ["軌道修正"]))
    assert calls == 1
    assert "lesson_turn" not in seen_regions
    assert seen_regions["turn"][:4] == tb
    assert seen_regions["score"][1] == 136
    assert hud["turns_left"] == 4
    assert hud["hp"] == 36
    assert hud["genki"] == 0
    assert hud["score"] == 0
    assert hud["mult"] == 696
    assert hud["type"] == "vi"


def test_wait_ready_settles_quickly_with_transient_none_turns_or_hand_flicker(monkeypatch):
    """Regression for T2 39.40s / 146-OCR settle spin: when `turns_left` transiently reads `None` and a 2-char
    card (`覚醒`) flickers in/out of `hand`, `_wait_ready` must settle in <= 4 `read_hud` calls and preserve
    the non-None `turns_left` and full 3-card hand instead of resetting `loose` and spinning."""
    import asyncio
    from types import SimpleNamespace

    hand3 = [("覚醒", 116.0), ("ステップの基本+", 270.0), ("国民的アイドル", 424.0)]
    hand2 = [("ステップの基本+", 270.0), ("国民的アイドル", 424.0)]

    reads = [
        {"turns_left": 3, "mult": 722, "type": "vo", "hp": 36, "genki": 0, "score": 0,
         "hand": hand3, "select": False, "skip": True, "rivals": [], "frame": None},
        {"turns_left": None, "mult": 722, "type": "vo", "hp": None, "genki": 0, "score": 0,
         "hand": hand2, "select": False, "skip": True, "rivals": [], "frame": None},
        {"turns_left": 3, "mult": 722, "type": "vo", "hp": 36, "genki": 0, "score": 0,
         "hand": hand3, "select": False, "skip": True, "rivals": [], "frame": None},
        {"turns_left": None, "mult": 722, "type": "vo", "hp": 36, "genki": 0, "score": 0,
         "hand": hand2, "select": False, "skip": True, "rivals": [], "frame": None},
    ]
    calls = 0

    async def fake_read_hud(r, names):
        nonlocal calls
        out = reads[min(calls, len(reads) - 1)]
        calls += 1
        return out

    async def fake_nap(r, secs):
        return None

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", fake_nap)

    hud = asyncio.run(road._wait_ready(SimpleNamespace(), ["覚醒", "ステップの基本+", "国民的アイドル"], timeout=10))
    assert hud is not None
    assert calls <= 4
    assert hud["turns_left"] == 3
    assert hud["hp"] == 36
    assert [n for n, _ in hud["hand"]] == ["覚醒", "ステップの基本+", "国民的アイドル"]


def test_drag_card_includes_press_and_release_holds_and_skips_select_card(tmp_path, monkeypatch):
    """`drag_card` must dwell briefly after `down` (`press_hold`) and before `up` (`release_hold`) so Unity
    processes `OnPointerDown` and the final play-zone `OnDrag` frame cleanly, and `play_battle` must skip
    `select_card` on drag attempts so it drags a clean unselected card."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    events: list[tuple[str, float]] = []

    async def fake_poke(x, y, kind="tap", **extra):
        events.append((kind, float(y)))

    async def fake_nap(r, secs):
        events.append(("sleep", float(secs)))

    monkeypatch.setattr(road, "nap", fake_nap)
    asyncio.run(road.drag_card(SimpleNamespace(poke=fake_poke), 270.0, 748, 362, steps=4, duration=0.16,
                               press_hold=0.04, release_hold=0.05))
    assert events[0] == ("down", 748.0)
    assert events[1] == ("sleep", 0.04)
    assert events[-2] == ("sleep", 0.05)
    assert events[-1] == ("up", 362.0)

    # Also verify play_battle does NOT call select_card when use_drag is True (attempt 1 fallback & T2 prefer_drag).
    zukan_dir = tmp_path / "zukan"
    zukan_dir.mkdir(parents=True)
    (zukan_dir / "zukan.json").write_text(json.dumps({"kinds": {"item": [], "card": []}}))
    deck = ["表現の基本", "アピールの基本", "ポーズの基本", "大胆不敵", "表情の基本", "ステップの基本"]
    h1 = {"turns_left": 8, "mult": 100, "type": "vo", "hp": 28, "genki": 0, "score": None,
          "hand": [("表現の基本", 115.5), ("アピールの基本", 269.5), ("ポーズの基本", 423.5)],
          "select": False, "skip": True, "rivals": [], "frame": None}
    h2 = {**h1, "turns_left": 7, "hand": [("アピールの基本", 115.5), ("ポーズの基本", 269.5), ("ステップの基本", 423.5)]}

    select_calls = 0

    async def fake_select_card(r, x, meant, cat):
        nonlocal select_calls
        select_calls += 1
        return ("ok", meant)

    pokes: list[tuple[str, float, float]] = []

    async def fake_poke_battle(x, y, kind="tap", **extra):
        pokes.append((kind, round(float(x), 1), round(float(y), 1)))

    async def fake_landed(r, names, sig):
        return bool(pokes) and pokes[-1][0] == "up" and pokes[-1][2] == 362.0

    huds = iter([h1, h1, h1, h2, h2, None])

    fake_wait_ready = scripted_wait_ready(huds)

    async def fake_read_piles(r, cat, items):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}

    async def fake_noop(*a, **kw):
        return {}

    async def fake_none(*a, **kw):
        return None

    async def fake_true(*a, **kw):
        return True

    async def fake_master(r, cfg):
        return cfg

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_noop)
    monkeypatch.setattr(road, "read_statuses", fake_noop)
    monkeypatch.setattr(road, "master_check", fake_master)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "read_refusal", fake_none)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_true)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_none)

    clear_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "CLEAR")], 10.0)

    async def fake_scene(*a, **kw):
        return clear_view

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1", "script": "表現の基本;アピールの基本"},
        road_stage=None,
        road_trace="test-skip-select-on-drag.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=fake_none, reader=None),
        step=fake_none,
        poke=fake_poke_battle,
        scene=fake_scene,
        _scene=fake_scene,
    )
    res = asyncio.run(road.play_battle(r, budget=0.1, drinks=[], is_lesson=True, clear_score=80, perfect_score=160,
                                       battle_spec={"kind": "lesson", "turns": 8, "clear_score": 80, "perfect_score": 160}))
    assert res.startswith("CLEAR:")
    # select_card ran ONLY on T1 attempt 0 (tap-confirm), NEVER on T1 attempt 1 (drag) or T2 attempt 0 (prefer_drag).
    assert select_calls == 1


def test_landed_ignores_upward_turns_left_misread_and_single_frame_hand_flicker(monkeypatch):
    """Regression for T2 fake 0.95s landing: a misread higher `turns_left` (3 -> 17) or a single-frame hand
    flicker while `SKIP` stays shown must NOT return True from `_landed`, while a real turn decrement or
    disappearing `SKIP` still returns True immediately."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    blank = np.zeros((960, 540, 3), np.uint8)
    hand3 = [("覚醒", 116.0), ("ステップの基本+", 270.0), ("国民的アイドル", 424.0)]
    hand2 = [("ステップの基本+", 270.0), ("国民的アイドル", 424.0)]
    sig = (["覚醒", "ステップの基本+", "国民的アイドル"], 3)

    # Sequence: 1) upward turns_left misread (17), 2) single-frame hand drop (hand2), 3) hand back to hand3
    seq = iter([
        {"turns_left": 17, "hand": hand3, "skip": True, "select": False, "frame": blank},
        {"turns_left": 3, "hand": hand2, "skip": True, "select": False, "frame": blank},
        {"turns_left": 3, "hand": hand3, "skip": True, "select": False, "frame": blank},
    ])
    t = [0.0]

    def fake_time():
        return t[0]

    async def fake_read_hud(r, names):
        t[0] += 1.5
        return next(seq)

    async def fake_skip_changes(r, limit, shown):
        return False

    async def fake_nap(r, secs):
        return None

    monkeypatch.setattr(road.time, "time", fake_time)
    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "skip_shown", lambda f: True)

    assert asyncio.run(road._landed(SimpleNamespace(), ["覚醒", "ステップの基本+", "国民的アイドル"], sig)) is False

    # Real play: turns_left decrements 3 -> 2 -> returns True on the first read
    t[0] = 0.0
    seq2 = iter([{"turns_left": 2, "hand": hand3, "skip": True, "select": False, "frame": blank}])
    monkeypatch.setattr(road, "read_hud", lambda r, names: asyncio.sleep(0, result=next(seq2)))
    assert asyncio.run(road._landed(SimpleNamespace(), ["覚醒", "ステップの基本+", "国民的アイドル"], sig)) is True


def test_use_drink_finds_use_on_live_android_modal_and_dismisses_cancel_when_missing(monkeypatch):
    """Regression for live Android Week 10 中間試験 T2 P-drink modal:
    1) `use_drink` waits >=5s and confirms `使う` on the exact SafeArea-shifted `Pドリンク詳細` scene.
    2) When `使う` is absent/dim, `use_drink` taps `X キャンセル` (not neutral backdrop) so the modal never hangs `wait_ready`.
    3) When the first `_scene` times out on a stale pre-modal `service.view`, the fresh check still catches and dismisses it."""
    import asyncio
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    async def fake_nap(r, secs):
        return None

    monkeypatch.setattr(road, "nap", fake_nap)

    # Exact `/api/scene` elements captured from live Android `/tmp/midterm_t2_stuck.jpg`.
    live_modal_with_use = View([
        El("button", (0.063, 0.6667, 0.8759, 0.0479), "Pドリンク詳細", state="dim"),
        El("button", (0.7463, 0.7302, 0.1574, 0.0323), "捨てる", state="dim"),
        El("button", (0.0963, 0.7354, 0.1611, 0.0906), "初星水", state="secondary"),
        El("button", (0.1463, 0.8823, 0.3352, 0.0563), "X キャンセル", state="secondary"),
        El("button", (0.5185, 0.8833, 0.3352, 0.0583), "使う", state="primary"),
        El("text", (0.2704, 0.7354, 0.1296, 0.0302), "初星水"),
        El("text", (0.2759, 0.7792, 0.163, 0.0208), "スコア+10"),
    ], 100.0)

    # Case 1: Live Android modal with active `使う` button.
    seen_timeouts: list[float] = []
    taps1: list[str] = []
    pokes1: list[tuple[int, int]] = []

    async def poke1(x, y):
        pokes1.append((round(x), round(y)))

    async def tap1(el, reason=""):
        taps1.append(el.text)

    async def scene1(pred, desc, timeout=5.0):
        if "confirm" in desc:
            seen_timeouts.append(timeout)
            assert pred(live_modal_with_use)
            return live_modal_with_use
        return View([], 101.0)

    r1 = SimpleNamespace(poke=poke1, tap=tap1, _scene=scene1, service=SimpleNamespace(view=None))
    assert asyncio.run(road.use_drink(r1, 0, "初星水", coord=(49, 899))) is True
    assert seen_timeouts and seen_timeouts[0] >= 5.0
    assert pokes1 == [(49, 899)]
    assert taps1 == ["使う"]
    taps1.clear()
    assert not asyncio.run(road.use_drink(r1, 0, "ビタミンドリンク", coord=(49, 899)))
    assert taps1 == ["X キャンセル"]

    # Case 2: Modal opens with dimmed `使う` and active `X キャンセル` -> must tap `X キャンセル`, not backdrop.
    live_modal_dim_use = View([
        El("button", (0.063, 0.6667, 0.8759, 0.0479), "Pドリンク詳細", state="dim"),
        El("button", (0.1463, 0.8823, 0.3352, 0.0563), "X キャンセル", state="secondary"),
        El("button", (0.5185, 0.8833, 0.3352, 0.0583), "使う", state="dim"),
    ], 102.0)
    taps2: list[str] = []
    pokes2: list[tuple[int, int]] = []

    async def poke2(x, y):
        pokes2.append((round(x), round(y)))

    async def tap2(el, reason=""):
        taps2.append(el.text)

    async def scene2(pred, desc, timeout=5.0):
        assert pred(live_modal_dim_use)
        return live_modal_dim_use

    r2 = SimpleNamespace(poke=poke2, tap=tap2, _scene=scene2, service=SimpleNamespace(view=None))
    assert asyncio.run(road.use_drink(r2, 0, "初星水", coord=(49, 899))) is False
    assert pokes2 == [(49, 899)]
    assert taps2 == ["X キャンセル"]

    # Case 3: First `_scene` times out while `service.view` is stale pre-modal; fresh dismiss check catches modal.
    taps3: list[str] = []
    pokes3: list[tuple[int, int]] = []

    async def poke3(x, y):
        pokes3.append((round(x), round(y)))

    async def tap3(el, reason=""):
        taps3.append(el.text)

    async def scene3(pred, desc, timeout=5.0):
        if "confirm" in desc:
            raise TimeoutError("slow ADB popup")
        if "dismiss check" in desc:
            return live_modal_dim_use
        return View([], 104.0)

    r3 = SimpleNamespace(
        poke=poke3,
        tap=tap3,
        _scene=scene3,
        service=SimpleNamespace(view=View([El("text", (0.1, 0.1, 0.2, 0.05), "battle")], 99.0)),
    )
    assert asyncio.run(road.use_drink(r3, 0, "初星水", coord=(49, 899))) is False
    assert pokes3 == [(49, 899)]
    assert taps3 == ["X キャンセル"]


def test_wait_ready_dismisses_stale_pdrink_detail_modal(monkeypatch):
    """If `Pドリンク詳細` is left open (or present on battle resume), `_wait_ready` taps `X キャンセル` to clear it."""
    import asyncio
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    modal_view = View([
        El("button", (0.063, 0.6667, 0.8759, 0.0479), "Pドリンク詳細", state="dim"),
        El("button", (0.1463, 0.8823, 0.3352, 0.0563), "X キャンセル", state="secondary"),
        El("button", (0.5185, 0.8833, 0.3352, 0.0583), "使う", state="primary"),
    ], 10.0)
    blurred_hud = {
        "turns_left": None, "mult": None, "type": "da", "hp": None, "genki": None, "score": None,
        "hand": [], "select": False, "skip": False, "rivals": [None] * 7, "frame": None,
    }
    clean_hud = {
        "turns_left": 8, "mult": 897, "type": "da", "hp": 36, "genki": 0, "score": 0,
        "hand": [("視線の基本", 116.0), ("ステップの基本", 270.0)], "select": False, "skip": True,
        "rivals": [], "frame": None,
    }
    dismissed = False
    tapped: list[str] = []

    async def fake_read_hud(r, names):
        return clean_hud if dismissed else blurred_hud

    async def fake_skip_changes(r, limit, shown):
        return False

    async def fake_nap(r, secs):
        return None

    async def fake_scene(timeout=10):
        return modal_view

    async def fake_tap(el, why=""):
        nonlocal dismissed
        tapped.append(el.text)
        if "キャンセル" in el.text:
            dismissed = True

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "nap", fake_nap)

    r = SimpleNamespace(scene=fake_scene, tap=fake_tap)
    hud = asyncio.run(road._wait_ready(r, ["視線の基本", "ステップの基本"], timeout=10))
    assert hud is not None
    assert tapped == ["X キャンセル"]
    assert [n for n, _ in hud["hand"]] == ["視線の基本", "ステップの基本"]


def test_play_battle_wrong_lift_updates_verified_slot_and_researches(tmp_path, monkeypatch):
    """Regression for Week 10 中間試験 T2 (`lifted 視線の基本, not 思考の基本` loop):
    When hand-row OCR repeatedly misreads slot x=116 as `思考の基本`, lifting it reads `視線の基本`
    from the crisp tooltip; `play_battle` must remember `(116, 視線の基本)` for the turn and
    immediately re-search with `視線の基本` instead of looping on `思考の基本`."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View
    from gk.exam import search

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "road" / "stages").mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    deck = ["視線の基本", "ステップの基本", "表現の基本", "思考の基本", "アピールの基本", "ポーズの基本"]
    # Blurry hand-row OCR keeps misreading x=116.0 as 思考の基本.
    misread_hand = [("思考の基本", 116.0), ("ステップの基本", 270.0), ("表現の基本", 424.0)]

    async def fake_read_piles(r, cat, items):
        return {
            "手札": ["視線の基本", "ステップの基本", "表現の基本"],
            "山札": deck[3:],
            "捨札": [],
            "除外": [],
            "counts": {},
            "items": {},
        }

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return {"current": 1, "pct": {"vo": 884, "da": 897, "vi": 1221}, "later": {1: "da", 2: "vi"},
                "events": {}, "pass_rank": None}

    async def fake_read_statuses(r):
        return {}

    async def fake_master_check(r, config):
        return config

    async def fake_nap(r, secs):
        return None

    searched_hands: list[list[str]] = []

    def fake_evaluate(s, budget=1.0, rng=None, max_rollouts=None, target=None, solver=None, workers=None, objective=None):
        names_in_hand = [s.cards[i].name for i in s.hand]
        searched_hands.append(names_in_hand)
        out = {}
        for idx in s.hand:
            name = s.cards[idx].name
            # Rank 思考の基本 highest if present, else 視線の基本 highest.
            val = 1748.0 if name == "思考の基本" else (1600.0 if name == "視線の基本" else 1400.0)
            out[idx] = (val, 10)
        out[road.sim.REST] = (0.0, 10)
        return out

    selects: list[tuple[float, str, str]] = []

    async def fake_poke(x, y):
        return None

    async def fake_select_card(r, x, meant, cat):
        if abs(x - 116.0) < 20.0:
            verdict = "ok" if meant == "視線の基本" else "wrong"
            selects.append((float(x), meant, verdict))
            return (verdict, "視線の基本")
        if abs(x - 270.0) < 20.0:
            selects.append((float(x), meant, "wrong"))
            return ("wrong", "ステップの基本")
        selects.append((float(x), meant, "wrong"))
        return ("wrong", "表現の基本")

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    hud_t1 = {
        "turns_left": 8, "mult": 897, "type": "da", "hp": 36, "genki": 0, "score": 0,
        "hand": misread_hand, "rivals": [], "hand_count": 3, "hand_partial": False, "frame": None, "skip": True,
    }
    # 2 setup reads + 1 wrong lift + 1 corrected play (視線の基本) + end
    huds = iter([hud_t1, hud_t1, hud_t1, hud_t1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(search, "evaluate", fake_evaluate)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "master_check", fake_master_check)
    mock_card_transport(monkeypatch)
    monkeypatch.setattr(road, "select_card", fake_select_card)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    done_view = View([
        El("text", (0.2, 0.25, 0.6, 0.08), "CLEAR"),
        El("text", (0.2, 0.40, 0.6, 0.06), "試験終了"),
    ], 10.0)
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return done_view

    async def _scene(pred, desc, timeout=12.0):
        return View([], 1.0)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ", "fast": "1"},
        road_stage=None,
        road_trace="test-verified-slot.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=fake_poke,
        scene=scene,
        _scene=_scene,
    )
    asyncio.run(road.play_battle(r, budget=0.1, drinks=[], is_lesson=False))

    # First search saw the misread hand; second search immediately saw the tooltip-verified 視線の基本!
    assert len(searched_hands) == 2
    assert "思考の基本" in searched_hands[0]
    assert "視線の基本" in searched_hands[1]
    assert "思考の基本" not in searched_hands[1]
    # 思考の基本 was only attempted once (no repeat mismatch loop), then 視線の基本 lifted ok on x=116!
    assert sum(1 for x, meant, v in selects if abs(x - 116.0) < 20.0 and meant == "思考の基本") == 1
    assert any(abs(x - 116.0) < 20.0 and meant == "視線の基本" and v == "ok" for x, meant, v in selects)
    assert any("updating slot x 116 to 視線の基本" in s for s in steps)


def test_parse_schedule_handles_ocr_yu_me_and_toppa():
    """OCR misreads like `現在3夕目`, `現在3タ-目`, `3位以上で中間試験突破`, and `3夕ーン後` parse cleanly."""
    page = [
        el("現在3夕目", 40, 100),
        el("3位以上で中間試験突破", 40, 128),
        el("410% 520% 780%", 60, 170, 420, 30),
        el("1夕ーン後", 48, 240), el("ビジュアル", 190, 240),
        el("2タ後", 48, 395), el("ダンス", 190, 395),
        el("好調が4ターン以上の場合、好調2ターン", 125, 440, 320),
    ]
    s = road.parse_schedule([page])
    assert s["current"] == 3
    assert s["pass_rank"] == 3
    assert s["later"] == {1: "vi", 2: "da"}
    assert s["events"] == {2: "好調が4ターン以上の場合、好調2ターン"}

    for text, want in (("現在3タ目", 3), ("現在3タ-目", 3), ("現在10ターン目", 10), ("現在12ターン", 12)):
        assert road.parse_schedule([[el(text, 40, 100)]])["current"] == want
    for text, want in (("3位以上で突破", 3), ("1位以上で最終試験突破", 1), ("3位以上で合格", 3)):
        assert road.parse_schedule([[el(text, 40, 128)]])["pass_rank"] == want


def test_page_entries_and_parse_items_handle_android_safearea_bounds():
    """Widened `page_entries` x-filter (110..185) and `parse_items` bottom (720) keep Android SafeArea-shifted
    card & P-item rows (like `天性の才能+`) from being clipped."""
    card_page = [
        el("手札(2)", 36, 120, 80, 22),
        el("無自覚チャーム", 115, 165, 130, 22),
        el("好調3ターン", 115, 195, 100, 18),
        el("国民的アイドル+", 180, 260, 140, 22),
        el("次に使用するスキルカードの効果をもう1回発動", 180, 290, 260, 18),
    ]
    piles = road.parse_piles([card_page], ["無自覚チャーム", "国民的アイドル+"])
    assert piles["手札"] == ["無自覚チャーム", "国民的アイドル+"]
    assert "好調3ターン" in piles["texts"]["無自覚チャーム"]
    assert "もう1回発動" in piles["texts"]["国民的アイドル+"]

    item_page = [
        el("天性の才能+", 116, 655, 140, 24),
        el("スキルカード使用後、手札の眠気が1枚以上の場合、", 116, 682, 340, 20),
        el("元気+1好調の50%分パラメータ上昇", 116, 706, 260, 20),
        el("閉じる", 210, 760, 100, 30),  # below y=720: excluded
    ]
    items = road.parse_items([item_page], ["天性の才能", "天性の才能+"])
    assert "天性の才能+" in items
    assert "好調の50%分パラメータ上昇" in items["天性の才能+"]
    assert "閉じる" not in items["天性の才能+"]


def test_read_piles_adb_waits_for_scroll_and_retries_incomplete_deck(monkeypatch):
    """On Android ADB, `read_piles` waits >= 1.4s after top-scroll `-60` and >= 0.65s per page scroll, and
    retries one clean scroll pass when the first pass reads fewer cards than the pile header counts."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from gk.agent.scene import El, View

    naps: list[float] = []
    wheels: list[tuple[float, float, int]] = []
    steps: list[tuple[str, str]] = []

    async def fake_nap(r, secs):
        naps.append(float(secs))

    monkeypatch.setattr(road, "nap", fake_nap)

    def mk_frame(val: int) -> np.ndarray:
        f = np.full((960, 540, 3), val, np.uint8)
        return f

    # Frame sequence:
    # - top scroll 1: f_before(10), after-nap(10), settle(10)
    # - pass 1 (incomplete: only 2/4 cards read before identical page stops to_end):
    #   page0 frame(20), scroll->frame(30) settle(30), scroll->frame(30) unchanged*4 -> page1==page2 stop
    # - top scroll 2 (retry): f_before(30), after-nap(40), settle(40)
    # - pass 2 (complete 4/4):
    #   page0 frame(40), scroll->frame(50) settle(50), scroll->frame(60) settle(60), scroll->frame(60) unchanged*4
    # - Pアイテム tab:
    #   page0 frame(70), scroll->frame(70) unchanged*4
    monkeypatch.setattr(road.pile_scan, "inventory_button", lambda f: (301, 840))
    frames_iter = iter([
        mk_frame(0),  # detect the bag
        mk_frame(10), mk_frame(10), mk_frame(10),
        mk_frame(20),
        mk_frame(30), mk_frame(30),
        mk_frame(30), mk_frame(30), mk_frame(30), mk_frame(30), mk_frame(30),
        mk_frame(30), mk_frame(40), mk_frame(40),
        mk_frame(40),
        mk_frame(50), mk_frame(50),
        mk_frame(60), mk_frame(60),
        mk_frame(60), mk_frame(60), mk_frame(60), mk_frame(60), mk_frame(60),
        mk_frame(70),
        mk_frame(70), mk_frame(70), mk_frame(70), mk_frame(70), mk_frame(70),
    ])
    last_frame = mk_frame(70)

    async def fake_frame(part=None):
        nonlocal last_frame
        last_frame = next(frames_iter, last_frame)
        return last_frame

    def box_norm(x, y, w=120, h=22):
        return (x / 540, y / 960, w / 540, h / 960)

    ocr_by_val = {
        20: {"elements": [
            {"text": "手札(2)", "box": box_norm(40, 120)},
            {"text": "表情の基本", "box": box_norm(120, 160)},
            {"text": "目線の基本", "box": box_norm(120, 240)},
            {"text": "山札(2)", "box": box_norm(40, 320)},
        ]},
        30: {"elements": [
            {"text": "手札(2)", "box": box_norm(40, 120)},
            {"text": "表情の基本", "box": box_norm(120, 160)},
            {"text": "目線の基本", "box": box_norm(120, 240)},
            {"text": "山札(2)", "box": box_norm(40, 320)},
        ]},
        40: {"elements": [
            {"text": "手札(2)", "box": box_norm(40, 120)},
            {"text": "表情の基本", "box": box_norm(120, 160)},
            {"text": "目線の基本", "box": box_norm(120, 240)},
        ]},
        50: {"elements": [
            {"text": "山札(2)", "box": box_norm(40, 120)},
            {"text": "表現の基本", "box": box_norm(120, 160)},
            {"text": "アピールの基本", "box": box_norm(120, 240)},
        ]},
        60: {"elements": [
            {"text": "山札(2)", "box": box_norm(40, 120)},
            {"text": "表現の基本", "box": box_norm(120, 160)},
            {"text": "アピールの基本", "box": box_norm(120, 240)},
        ]},
        70: {"elements": [
            {"text": "天性の才能+", "box": box_norm(116, 655)},
            {"text": "スキルカード使用後、手札の眠気が1枚以上の場合、元気+1好調の50%分パラメータ上昇", "box": box_norm(116, 685, 340, 22)},
        ]},
    }

    def fake_reader(frame):
        return ocr_by_val[int(frame[0, 0, 0])]

    panel = [El("text", (0.2, 0.05, 0.5, 0.04), "所持スキルカード"),
             El("button", (0.6, 0.85, 0.25, 0.05), "Pアイテム")]
    views = iter([
        View(panel, 1.0),
        View(panel + [El("button", (0.12, 0.85, 0.4, 0.05), "スキルカード(4)")], 2.0),
        View(panel, 3.0),
        View([El("button", (0.4, 0.90, 0.2, 0.05), "閉じる")], 4.0),
        View([], 5.0),
    ])

    async def fake_scene(pred=None, what="", timeout=10):
        return next(views, View([], 6.0))

    async def fake_poke(*a, **kw):
        pass

    async def fake_tap(*a, **kw):
        pass

    async def fake_wheel(x, y, notches):
        wheels.append((x, y, notches))

    async def fake_step(msg, level="info"):
        steps.append((level, msg))

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(backend="adb"), reader=fake_reader),
        frame=fake_frame,
        scene=fake_scene,
        poke=fake_poke,
        tap=fake_tap,
        wheel=fake_wheel,
        step=fake_step,
    )
    names = ["表情の基本", "目線の基本", "表現の基本", "アピールの基本"]
    piles = asyncio.run(road.read_piles(r, names, ["天性の才能", "天性の才能+"]))

    assert piles["手札"] == ["表情の基本", "目線の基本"]
    assert piles["山札"] == ["表現の基本", "アピールの基本"]
    assert "天性の才能+" in piles["items"]
    assert any("retrying one clean scroll pass" in msg for _, msg in steps)
    # Top-scroll `-60` ran twice (initial + retry) and waited >= 1.4s each time; page scrolls waited >= 0.65s.
    assert wheels.count((324, 451, -60)) == 2
    assert piles["deck_read"]["complete"]
    assert len(piles["deck_read"]["passes"]) == 2
    assert sum(1 for t in naps if t >= 1.4) >= 2
    assert any(0.65 <= t < 1.0 for t in naps)


def test_merge_spec_items_injects_missing_signature_item_and_skips_non_battle(tmp_path):
    """`merge_spec_items` injects missed battle-active P-items (`天性の才能+` / `天性の才能`), skips
    produce-map-only items (`きらめきリボン`), and never duplicates an already-read item family."""
    import json

    master_dir = tmp_path / "master"
    master_dir.mkdir()
    (master_dir / "items.json").write_text(json.dumps([
        {
            "id": "pitem_01-3-346-0",
            "name": "天性の才能",
            "lines": ["スキルカード使用後、手札の眠気が1枚以上の場合、", "好調の30%分パラメータ上昇"],
        },
        {
            "id": "pitem_01-3-346-1",
            "name": "天性の才能+",
            "lines": ["スキルカード使用後、手札の眠気が1枚以上の場合、", "元気+1", "好調の50%分パラメータ上昇"],
        },
        {
            "id": "pitem_prod_only",
            "name": "きらめきリボン",
            "lines": ["相談選択時、ほしのきらめき+35（プロデュース中1回）"],
        },
    ], ensure_ascii=False))

    # 1) Missed on screen: merges battle-active `天性の才能+`, skips non-battle `きらめきリボン`.
    items: dict[str, str] = {}
    merged = road.merge_spec_items(
        items,
        battle_spec={"kind": "midterm", "items": ["天性の才能+", "きらめきリボン"]},
        data_dir=tmp_path,
    )
    assert [n for n, _ in merged] == ["天性の才能+"]
    assert "好調の50%分パラメータ上昇" in items["天性の才能+"]
    assert "きらめきリボン" not in items

    # 2) Already read on screen (`天性の才能+`): passing base `天性の才能` does NOT duplicate it.
    merged2 = road.merge_spec_items(
        items,
        battle_spec={"kind": "midterm", "signature_item": "天性の才能"},
        passed_items=["天性の才能"],
        data_dir=tmp_path,
    )
    assert merged2 == []
    assert list(items) == ["天性の才能+"]

    # 3) Clipped empty text on screen gets completed from zukan when master/items.json is absent.
    items_clipped = {"天性の才能": ""}
    zukan_items = [{"name": "天性の才能", "effects": ["スキルカード使用後、手札の眠気が1枚以上の場合、", "好調の30％分パラメータ上昇"]}]
    merged3 = road.merge_spec_items(
        items_clipped,
        passed_items=["天性の才能"],
        zukan_items=zukan_items,
    )
    assert [n for n, _ in merged3] == ["天性の才能"]
    assert "好調の30％分パラメータ上昇" in items_clipped["天性の才能"]

    # 4) Fallback via `produce_master.idol_plan` when `battle_spec` has no explicit items list.
    from pathlib import Path
    import os

    gk_data = Path(os.environ.get("GK_DATA", ""))
    if (gk_data / "master" / "produce_hajime_legend.json").is_file():
        items_auto: dict[str, str] = {}
        merged4 = road.merge_spec_items(
            items_auto,
            battle_spec={"kind": "midterm", "turns": 10},
            idol="葛城リーリヤ【Agitato】",
            data_dir=gk_data,
        )
        assert [n for n, _ in merged4] == ["天性の才能"]
        assert "好調の30%分パラメータ上昇" in items_auto["天性の才能"]


def test_stage_history_key_separates_produce_midterm_final_and_lesson(tmp_path):
    """Produce stages key by stage kind (`produce-midterm`, `produce-final`, `produce-lesson`) so Final Exam
    rivals (`175,341`) never poison Midterm (`13,185`), while road stages keep `<idol>-<stage>.json`."""
    from types import SimpleNamespace

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】"},
        road_stage=None,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
    )
    assert road.stage_history_key(r, {"kind": "midterm"}) == "produce-midterm"
    assert road.stage_history_key(r, {"kind": "final"}) == "produce-final"
    assert road.stage_history_key(r, {"kind": "lesson"}, is_lesson=True) == "produce-lesson"
    assert road.stage_history_key(r, {"kind": "exam", "stage_key": "hajime-midterm"}) == "produce-hajime-midterm"
    assert road.stage_history_key(r, None, is_lesson=True) == "produce-lesson"

    r_road = SimpleNamespace(args={"idol": "葛城リーリヤ"}, road_stage=19)
    assert road.stage_history_key(r_road, None) == "19"

    # Save Final Exam rivals -> Midterm must NOT see them.
    r.road_stage_key = "produce-final"
    road.save_stage(r, {"idol": "葛城リーリヤ【Agitato】", "stage": None, "stage_key": "produce-final",
                        "deck": [], "rivals_seen": [{"rivals": [175341, 140000, 100000]}]})
    assert (tmp_path / "road" / "stages" / "葛城リーリヤ【Agitato】-produce-final.json").is_file()
    assert road.previous_stage(r, "produce-final")["rivals_seen"][0]["rivals"][0] == 175341
    assert road.previous_stage(r, "produce-midterm") == {}

    # `known_idols` strips `-produce-final` cleanly.
    assert road.known_idols(tmp_path) == ["葛城リーリヤ【Agitato】"]


def test_apply_battle_spec_gimmicks_and_resolve_battle_target():
    """`apply_battle_spec_gimmicks` substitutes clean master gimmicks over garbled OCR events (`未対応`) and
    `resolve_battle_target` prefers `battle_spec["target_score"]` over out-of-band `rivals_seen`."""
    from gk.exam.compiler import compile_stage

    battle_spec = {
        "kind": "midterm",
        "turns": 10,
        "target_score": 13185,
        "pass_target_score": 8201,
        "rivals": [
            {"place": 1, "min": 12200, "max": 13184},
            {"place": 2, "min": 9800, "max": 10600},
            {"place": 3, "min": 7400, "max": 8200},
        ],
        "gimmicks": [
            {"turn": 3, "priority": 1, "positive": True, "text": "好調状態の場合、好調1ターン"},
            {"turn": 5, "priority": 2, "positive": True, "text": "好調が4ターン以上の場合、好調2ターン"},
            {"turn": 7, "priority": 3, "positive": True, "text": "好調が9ターン以上の場合、好調4ターン"},
        ],
    }
    cfg = {
        "deck": ["表情の基本"],
        "mults": {"vo": 4.0, "da": 5.0, "vi": 7.0},
        "turns": ["vi"] * 10,
        "stamina": 28,
        "items": [],
        "events": {
            "4": "好調が4タン以上の場合、2ターン",  # shifted + garbled OCR -> 未対応
            "5": "好調が4タン以上の場合、2ターン",  # same-turn garbled OCR -> 未対応
        },
    }
    out, notes = road.apply_battle_spec_gimmicks(cfg, battle_spec)
    assert out["events"] == {
        "3": "好調状態の場合、好調1ターン",
        "5": "好調が4ターン以上の場合、好調2ターン",
        "7": "好調が9ターン以上の場合、好調4ターン",
    }
    assert out["events_ocr"]["5"] == "好調が4タン以上の場合、2ターン"
    assert any("T5 replaced OCR" in n for n in notes)
    assert any("T4 dropped unparseable OCR" in n for n in notes)

    compiled = compile_stage(out)
    assert not (compiled.get("rules") or {}).get("partial")
    assert set((compiled.get("rules") or {}).get("events") or {}) == {"3", "5", "7"}

    # Stale Final Exam target (175,342) is rejected in favor of Midterm `battle_spec["target_score"]` (13,185).
    assert road.resolve_battle_target(175342, None, battle_spec, rank=1) == (13185, "master", True)
    assert road.resolve_battle_target(12800, None, battle_spec, rank=1) == (13185, "master", False)
    assert road.resolve_battle_target(None, None, battle_spec, rank=1) == (13185, "master", False)
    assert road.resolve_battle_target(175342, None, battle_spec, rank=3) == (8201, "master", True)
    # Without `rivals`, out-of-band `rivals_seen` still prefers `target_score`.
    assert road.resolve_battle_target(175342, None, {"kind": "midterm", "target_score": 13185}, rank=1) == (13185, "master", True)


def test_play_battle_produce_exam_injects_gimmicks_target_and_signature_item(tmp_path, monkeypatch):
    """End-to-end produce Midterm exam in `play_battle`:
    - ignores poisoned `<idol>-x.json` / `<idol>-produce-final.json` rivals (`175,341`),
    - parses `現在3夕目` + `3位以上で中間試験突破` into `now=3, total=10, pass_rank=3`,
    - substitutes clean `battle_spec["gimmicks"]` over garbled OCR (`未対応` == []),
    - merges missed signature P-item `天性の才能+` into battle items and `r.battle_result["items"]`,
    - writes stage history cleanly to `<idol>-produce-midterm.json`."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({
        "kinds": {
            "item": [{
                "name": "天性の才能+",
                "effects": ["スキルカード使用後、手札の眠気が1枚以上の場合、", "元気+1", "好調の50％分パラメータ上昇"],
            }]
        }
    }, ensure_ascii=False))
    stages_dir = tmp_path / "road" / "stages"
    stages_dir.mkdir(parents=True)
    (tmp_path / "road" / "traces").mkdir(parents=True)
    (tmp_path / "logs").mkdir(parents=True)

    # Poisoned legacy `-x.json` and Final Exam `-produce-final.json` files must NOT affect Midterm.
    poison = json.dumps({"idol": "葛城リーリヤ【Agitato】", "rivals_seen": [{"rivals": [175341, 140000, 100000]}]})
    (stages_dir / "葛城リーリヤ【Agitato】-x.json").write_text(poison)
    (stages_dir / "葛城リーリヤ【Agitato】-produce-final.json").write_text(poison)

    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "表現の基本", "アピールの基本", "ポーズの基本"]
    hand = [("表情の基本", 107.0), ("目線の基本", 270.0), ("ラブリーウインク", 433.0)]

    async def fake_read_piles(r, cat, items):
        return {"手札": [n for n, _ in hand], "山札": deck[3:], "捨札": [], "除外": [], "counts": {"手札": 3, "山札": 3}, "items": {}}

    async def fake_read_customs(r, piles, deck_, zukan):
        return {}

    async def fake_read_schedule(r, n):
        return road.parse_schedule([[
            el("現在3夕目", 40, 100),
            el("3位以上で中間試験突破", 40, 128),
            el("400% 500% 700%", 60, 170, 420, 30),
            el("2ターン後", 48, 240), el("ビジュアル", 190, 240),
            el("好調が4タン以上の場合、2ターン", 125, 285, 300),
        ]])

    async def fake_read_statuses(r):
        return {}

    async def fake_nap(r, secs):
        return None

    hud_t3 = {
        "turns_left": 8, "mult": 700, "type": "vi", "hp": 28, "genki": 0, "score": 1500,
        "hand": hand, "rivals": [1200, 900, 800], "hand_count": 3, "hand_partial": False, "frame": None,
    }
    huds = iter([hud_t3, hud_t3, None])

    fake_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_customs", fake_read_customs)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "nap", fake_nap)

    done_view = View([
        El("text", (0.2, 0.20, 0.6, 0.06), "CLEAR"),
        El("button", (0.24, 0.30, 0.43, 0.08), "葛城リーリヤ 15,000Pt"),
        El("button", (0.75, 0.30, 0.15, 0.06), "ログ"),
        El("text", (0.29, 0.42, 0.20, 0.03), "12,500Pt"),
        El("text", (0.29, 0.53, 0.20, 0.03), "9,800Pt"),
        El("text", (0.29, 0.64, 0.20, 0.03), "7,900Pt"),
    ], 10.0)
    steps: list[str] = []

    async def step(text, kind="info"):
        steps.append(text)

    async def poke(x, y):
        pass

    async def send(msg):
        pass

    async def scene(pred=None, desc="", timeout=12.0):
        return done_view

    async def _scene(pred, desc, timeout=12.0):
        return View([], 1.0)

    battle_spec = {
        "kind": "midterm",
        "turns": 10,
        "rank_threshold": 3,
        "target_score": 13185,
        "pass_target_score": 8201,
        "rivals": [
            {"place": 1, "min": 12200, "max": 13184},
            {"place": 2, "min": 9800, "max": 10600},
            {"place": 3, "min": 7400, "max": 8200},
        ],
        "gimmicks": [
            {"turn": 3, "priority": 1, "positive": True, "text": "好調状態の場合、好調1ターン"},
            {"turn": 5, "priority": 2, "positive": True, "text": "好調が4ターン以上の場合、好調2ターン"},
            {"turn": 7, "priority": 3, "positive": True, "text": "好調が9ターン以上の場合、好調4ターン"},
        ],
        "items": ["天性の才能+"],
    }

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1"},
        road_stage=None,
        road_trace="test-midterm-spec.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=send, reader=None),
        step=step,
        poke=poke,
        scene=scene,
        _scene=_scene,
    )
    asyncio.run(road.play_battle(r, budget=0.1, drinks=[], is_lesson=False, battle_spec=battle_spec))

    mid_path = stages_dir / "葛城リーリヤ【Agitato】-produce-midterm.json"
    assert mid_path.is_file()
    saved = json.loads(mid_path.read_text())
    assert r.battle_result["deck"] is None
    assert not r.battle_result["read_deck_complete"]
    assert r.battle_result["battle_deck"] == saved["deck"] == deck
    assert saved["deck_read"]["permanent_inventory"]["status"] == "unknown"
    assert saved["from_turn"] == 3
    assert len(saved["turns"]) == 10
    assert saved["pass_rank"] == 3
    assert saved["target"] == 13185
    assert saved["events"] == {
        "3": "好調状態の場合、好調1ターン",
        "5": "好調が4ターン以上の場合、好調2ターン",
        "7": "好調が9ターン以上の場合、好調4ターン",
    }
    assert saved["events_ocr"]["5"] == "好調が4タン以上の場合、2ターン"
    assert not (saved.get("rules") or {}).get("partial")
    assert any("好調の50％分パラメータ上昇" in txt for txt in saved["items"])
    assert "天性の才能+" in r.battle_result["items"]
    assert not any("未対応" in s for s in steps)
    # Final exam file remained isolated (still only has the original 175,341 rival).
    final_saved = json.loads((stages_dir / "葛城リーリヤ【Agitato】-produce-final.json").read_text())
    assert final_saved["rivals_seen"] == [{"rivals": [175341, 140000, 100000]}]


def test_parse_schedule_unscrambles_wide_pct_box_and_prefers_disjoint_page():
    """Live Midterm Android bug: Page 0 merged `用 1245%` at `x=42, w=458`, making naive `box[0]` put Vi first.
    Interpolating match centers unscrambles Page 0 AND disjoint Page 1 (`max w=165`) wins over `w=458`."""
    noisy_p0 = [
        el("●896%", 72, 204, 108, 38),
        el("863%", 212, 204, 109, 38),
        el("用 1245%", 42, 201, 458, 49),
    ]
    assert road.parse_schedule([noisy_p0])["pct"] == {"vo": 896, "da": 863, "vi": 1245}

    disjoint_p1 = [
        el("796%", 70, 204, 165, 38),
        el("900%", 210, 204, 134, 38),
        el("1245%", 350, 204, 159, 38),
    ]
    swapped_p0 = [
        el("●896%", 72, 204, 108, 38),
        el("863%", 212, 204, 109, 38),
        el("1245% 用", 42, 201, 458, 49),  # left-aligned inside wide box -> would scramble p0 alone
    ]
    assert road.parse_schedule([swapped_p0, disjoint_p1])["pct"] == {"vo": 796, "da": 900, "vi": 1245}


def test_type_by_colour_skips_android_turn_dial():
    """When Android SafeArea places the dark-blue dial at x=23..93, `type_by_colour` must shift right
    and read the Vi orange badge (x=100..170) instead of misreading Da blue from the dial edge."""
    import cv2
    import numpy as np

    f = np.zeros((960, 540, 3), np.uint8)
    # Dark-blue circular turn dial at (23..93, 56..147) so `turn_dial_box(f)` detects it (V < 130).
    cv2.circle(f, (58, 102), 34, (110, 60, 10), -1)  # BGR dark blue (H≈105, S>60, V=110 < 130)
    # Vi orange multiplier badge just right of the dial at x=100..168, y=70..115.
    f[70:115, 100:168] = (20, 140, 245)  # BGR orange (H≈16 in OpenCV HSV)
    assert road.turn_dial_box(f) is not None
    assert road.type_by_colour(f) == "vi"


def test_page_entries_recovers_wide_container_rows_and_icon_prefix():
    """Short 1-3 line cards & P-items whose white panel was merged at x=15 (`w >= 180`) still parse cleanly."""
    els = [
        {"text": "手札(1)", "box": (40, 120, 80, 24)},
        {"text": "口幸せのおまじない+ 試験・ステージ中1回 好印象+9", "box": (15, 160, 510, 110)},
        {"text": "捨札(1)", "box": (40, 290, 80, 24)},
        {"text": "意地+ パラメータ+6", "box": (15, 340, 480, 105)},
    ]
    piles = road.parse_piles([els], ["幸せのおまじない+", "意地+"])
    assert piles["手札"] == ["幸せのおまじない+"]
    assert piles["捨札"] == ["意地+"]
    assert "好印象+9" in piles["texts"]["幸せのおまじない+"]
    assert "パラメータ+6" in piles["texts"]["意地+"]

    item_els = [
        {"text": "天性の才能 スキルカード使用後、手札の眠気が1枚以上の場合、好調の30%分パラメータ上昇",
         "box": (15, 200, 495, 110)},
    ]
    items = road.parse_items([item_els], ["天性の才能"])
    assert "天性の才能" in items
    assert "好調の30%分パラメータ上昇" in items["天性の才能"]


def test_vision_recogniser_unwraps_list_row_panel_containers():
    """Regression test for `vision.py`: wide white list panels containing thumbnail gap + >=2 stacked lines
    (e.g. short 2-3 line cards in `所持スキルカード`) unwrap into separate `text` elements at their true x."""
    import numpy as np
    from gk.agent import vision

    # Synthetic 540x960 frame with a white panel at (15, 200, 510, 110) and two stacked text boxes at x=145.
    f_arr = np.full((960, 540, 3), 240, np.uint8)
    f_arr[195:320, 10:530] = 248
    # Border around the white card panel so `_button_sized` finds it as a `button`.
    f_arr[198:200, 15:525] = 200
    f_arr[310:312, 15:525] = 200
    f_arr[198:312, 15:17] = 200
    f_arr[198:312, 523:525] = 200

    rec = vision.Recogniser.__new__(vision.Recogniser)
    rec.icons = lambda f: []

    title_el = vision.Element("text", (145, 212, 180, 24), "幸せのおまじない+", 0.99)
    body1_el = vision.Element("text", (145, 246, 260, 22), "試験・ステージ中1回", 0.98)
    body2_el = vision.Element("text", (145, 276, 120, 22), "好印象+9", 0.98)
    # Normal bottom button that MUST stay a button (short, centered text):
    f_arr[790:835, 350:510] = 235
    f_arr[788:790, 350:510] = 160
    f_arr[835:837, 350:510] = 160
    f_arr[788:837, 348:350] = 160
    f_arr[788:837, 510:512] = 160
    btn_el = vision.Element("text", (385, 804, 90, 20), "Pアイテム", 0.99)

    rec.ocr = lambda bgr: [title_el, body1_el, body2_el, btn_el]
    monkey_orig_find_tiles = vision.find_tiles
    try:
        vision.find_tiles = lambda f: []
        out = rec(f_arr)
    finally:
        vision.find_tiles = monkey_orig_find_tiles

    titles = [e for e in out if "幸せのおまじない+" in e.text]
    assert len(titles) == 1
    assert titles[0].kind == "text"
    assert 130 <= titles[0].box[0] <= 165  # NOT merged to x≈15!
    item_btns = [e for e in out if e.text == "Pアイテム"]
    assert len(item_btns) == 1 and item_btns[0].kind == "button"


def test_read_piles_picks_bottom_tab_and_toggles_selected_grid(monkeypatch):
    """`read_piles` never taps top-left `所持スキルカード` as `スキルカード(` tab, detects grid mode from
    tiles even when a card is selected (no placeholder text), and switches to list mode."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np
    from gk.agent.scene import El, View

    monkeypatch.setattr(road, "nap", lambda r, s: asyncio.sleep(0))
    monkeypatch.setattr(road.pile_scan, "inventory_button", lambda f: (311, 839))
    monkeypatch.setattr(road.pile_scan, "grid_toggle", lambda f, v: (462, 703))
    tapped_labels: list[str] = []
    pokes: list[tuple[float, float]] = []

    frame = np.zeros((960, 540, 3), np.uint8)
    # Bottom popup: grid screen initially with tiles, NO "スキルカードが選択されていません", plus toggle icon & tabs.
    v_open = View([
        El("button", (0.04, 0.03, 0.35, 0.05), "所持スキルカード"),  # top header — must NOT be picked!
        El("button", (0.14, 0.79, 0.35, 0.05), "スキルカード(1)"),
        El("button", (0.51, 0.79, 0.35, 0.05), "Pアイテム"),
        El("button", (0.40, 0.89, 0.20, 0.05), "閉じる"),
    ], 1.0)
    v_grid = View([
        El("text", (0.04, 0.03, 0.35, 0.05), "所持スキルカード"),
        El("tile", (0.06, 0.22, 0.17, 0.10), ""),
        El("tile", (0.28, 0.22, 0.17, 0.10), ""),
        El("tile", (0.50, 0.22, 0.17, 0.10), ""),
        El("tile", (0.72, 0.22, 0.17, 0.10), ""),
        El("button", (0.86, 0.72, 0.08, 0.06), "品"),
        El("button", (0.51, 0.79, 0.35, 0.05), "Pアイテム"),
    ], 2.0)
    v_pitem = View([
        El("button", (0.51, 0.79, 0.35, 0.05), "Pアイテム"),
        El("button", (0.40, 0.89, 0.20, 0.05), "閉じる"),
    ], 3.0)
    v_list = View(v_open.elements + [El("text", (0.05, 0.13, 0.2, 0.03), "手札(1)")], 2.5)
    views = iter([v_open, v_open, v_grid, v_list, v_list, v_pitem, View([], 4.0)])

    async def fake_frame():
        return frame

    async def fake_scene(pred=None, what="", timeout=10):
        return next(views, View([], 5.0))

    async def fake_poke(x, y):
        pokes.append((x, y))

    async def fake_tap(el, desc=""):
        tapped_labels.append(el.text)

    async def fake_wheel(x, y, notches):
        pass

    ocr_pages = iter([
        {"elements": [{"text": "手札(1)", "box": (40 / 540, 120 / 960, 80 / 540, 24 / 960)},
                      {"text": "意地+", "box": (135 / 540, 160 / 960, 120 / 540, 24 / 960)}]},
        {"elements": [{"text": "手札(1)", "box": (40 / 540, 120 / 960, 80 / 540, 24 / 960)},
                      {"text": "意地+", "box": (135 / 540, 160 / 960, 120 / 540, 24 / 960)}]},
        {"elements": [{"text": "天性の才能", "box": (135 / 540, 160 / 960, 140 / 540, 24 / 960)},
                      {"text": "好調の30%分パラメータ上昇", "box": (135 / 540, 195 / 960, 260 / 540, 24 / 960)},
                      {"text": "27/40", "box": (250 / 540, 40 / 960, 60 / 540, 20 / 960)}]},
        {"elements": [{"text": "天性の才能", "box": (135 / 540, 160 / 960, 140 / 540, 24 / 960)},
                      {"text": "好調の30%分パラメータ上昇", "box": (135 / 540, 195 / 960, 260 / 540, 24 / 960)},
                      {"text": "27/41", "box": (250 / 540, 40 / 960, 60 / 540, 20 / 960)}]},
    ])

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(backend="x11"), reader=lambda f: next(ocr_pages, {"elements": []})),
        frame=fake_frame,
        scene=fake_scene,
        poke=fake_poke,
        tap=fake_tap,
        wheel=fake_wheel,
    )
    piles = asyncio.run(road.read_piles(r, ["意地+"], ["天性の才能"]))
    assert "スキルカード(1)" in tapped_labels
    assert "所持スキルカード" not in tapped_labels
    assert pokes == [(311, 839), (462, 703)]
    assert piles["手札"] == ["意地+"]
    assert "天性の才能" in piles["items"]


def test_play_battle_isolates_current_json_across_lesson_and_midterm(tmp_path, monkeypatch):
    """A stale `current.json` written by `produce-lesson` must NOT resume into `produce-midterm` even if `now=2`,
    and completing a battle clears `current.json`."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    (tmp_path / "logs").mkdir()
    road_dir = tmp_path / "road"
    (road_dir / "stages").mkdir(parents=True)
    (road_dir / "traces").mkdir(parents=True)
    lesson_trace = "葛城リーリヤ【Agitato】-produce-lesson-100.jsonl"
    (road_dir / "traces" / lesson_trace).write_text("")
    (road_dir / "current.json").write_text(json.dumps({
        "idol": "葛城リーリヤ【Agitato】",
        "stage": None,
        "trace": lesson_trace,
        "t": 100.0,
    }, ensure_ascii=False))

    monkeypatch.setattr(road, "read_piles", lambda r, names, items: asyncio.sleep(0, result={
        "手札": ["表情の基本"], "山札": ["表情の基本"], "捨札": [], "除外": [],
        "counts": {"手札": 1, "山札": 1}, "texts": {}, "items": {},
    }))
    monkeypatch.setattr(road, "read_customs", lambda r, p, d, z: asyncio.sleep(0, result={}))
    monkeypatch.setattr(road, "read_schedule", lambda r, tl: asyncio.sleep(0, result={
        "current": 2, "pass_rank": 3, "pct": {"vo": 896, "da": 863, "vi": 1245}, "later": {1: "vi"}, "events": {},
    }))
    monkeypatch.setattr(road, "read_statuses", lambda r: asyncio.sleep(0, result={}))
    monkeypatch.setattr(road, "nap", lambda r, secs: asyncio.sleep(0))

    resumed_calls: list[str] = []

    async def fake_resume_from_trace(r, *a, **kw):
        resumed_calls.append(getattr(r, "road_trace", ""))

    monkeypatch.setattr(road, "resume_from_trace", fake_resume_from_trace)

    hud_t2 = {
        "turns_left": 9, "mult": 863, "type": "da", "hp": 30, "genki": 0,
        "score": 100, "hand": [("表情の基本", 150.0)], "select": False, "skip": True,
        "rivals": [100, 90, 80, 70, 60], "hand_count": 1, "hand_partial": False, "frame": None,
    }
    huds = iter([hud_t2, hud_t2, None])

    seq_wait_ready = scripted_wait_ready(huds)

    monkeypatch.setattr(road, "wait_ready", seq_wait_ready)
    done_view = View([
        El("text", (0.2, 0.2, 0.5, 0.05), "CLEAR"),
        El("text", (0.29, 0.42, 0.2, 0.03), "5,000Pt"),
    ], 1.0)

    r = SimpleNamespace(
        args={"idol": "葛城リーリヤ【Agitato】", "fast": "1"},
        road_stage=None,
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=lambda m: asyncio.sleep(0), reader=None),
        step=lambda text, kind="info": asyncio.sleep(0),
        poke=lambda x, y: asyncio.sleep(0),
        scene=lambda pred=None, desc="", timeout=12.0: asyncio.sleep(0, result=done_view),
        _scene=lambda pred, desc, timeout=12.0: asyncio.sleep(0, result=View([], 1.0)),
    )
    asyncio.run(road.play_battle(r, budget=0.1, drinks=[], is_lesson=False, battle_spec={"kind": "midterm", "turns": 10}))
    assert resumed_calls == []  # Midterm MUST NOT resume Lesson's trace!
    assert r.road_trace != lesson_trace
    assert "produce-midterm" in r.road_trace
    assert not (road_dir / "current.json").exists()













def test_deck_with_spec_fallback_uses_run_deck_when_read_is_short():
    from gk.agent.road import deck_with_spec_fallback
    run_deck = ["ステップの基本", "視線の基本", "無自覚チャーム", "眠気"]
    deck, note = deck_with_spec_fallback([], {"deck": run_deck})
    assert deck == run_deck and note and "0 cards" in note
    deck, note = deck_with_spec_fallback(["深呼吸"], {"deck": run_deck})
    assert deck == run_deck and note
    full = run_deck + ["スポットライト"]
    assert deck_with_spec_fallback(full, {"deck": run_deck}) == (full, None)
    assert deck_with_spec_fallback(["深呼吸"], None) == (["深呼吸"], None)


def test_lesson_drink_reserve_uses_live_slots_and_preserves_holes(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from gk.exam import produce_pick

    seen = []
    names = ["初星ホエイプロテイン", "初星ホエイプロテイン"]
    result = {"exam_kind": "final", "drinks": names, "offer_weeks": [14, 16], "capacity": 3, "deals": 8,
              "exam_values": [21., 8.], "replacement_chance": [0.5, 1.0], "drink_values": [10.5, 0.]}

    def forecast(cfg):
        seen.append(cfg)
        return result

    async def step(text, *args):
        pass

    monkeypatch.setattr(produce_pick, "drink_reserve", forecast)
    spec = {"battle_utility": {"kind": "linear"},
            "drink_exam_cfg": {"week": 14, "drinks": ["old"], "deck": ["old"], "custom": {"a": "b"}}}
    cfg = {"deck": ["目線の基本"], "items": ["集中+1"], "custom": {"c": "d"}}
    s = SimpleNamespace(drinks=[SimpleNamespace(name=names[0]), None, SimpleNamespace(name=names[1])])
    asyncio.run(road._lesson_drink_reserve(SimpleNamespace(step=step), spec, cfg, s))
    assert seen == [{"week": 14, "deck": cfg["deck"], "items": cfg["items"], "drinks": names,
                     "custom": {"a": "b", "c": "d"}}]
    assert "drink_exam_cfg" not in spec
    assert spec["battle_utility"]["drink_values"] == [10.5, 0., 0.]
    assert spec["drink_reserve"] == cfg["drink_reserve"] == result
    assert s.drinks[0].name == names[0] and s.drinks[2].name == names[1]


def test_lesson_drink_reserve_syncs_custom_instances_and_strips_stale_rules(monkeypatch):
    """Overwriting `exam['deck']` with the live pile scan must also sync `custom_instances`
    and drop stale `rules` so post-W9 trained decks never fail with stale index ValueError."""
    import asyncio
    from types import SimpleNamespace

    from gk.exam import produce_pick

    seen = []
    names = ["パワフル漢方ドリンク", "厳選初星ティー"]
    result = {"exam_kind": "final", "drinks": names, "offer_weeks": [16], "capacity": 3, "deals": 8,
              "exam_values": [320.0, 290.0], "replacement_chance": [0.0, 0.0], "drink_values": [320.0, 290.0]}

    def forecast(cfg):
        seen.append(cfg)
        return result

    async def step(text, *args):
        pass

    monkeypatch.setattr(produce_pick, "drink_reserve", forecast)
    spec = {
        "battle_utility": {"kind": "lesson"},
        "drink_exam_cfg": {
            "week": 16,
            "drinks": ["old"],
            "deck": ["old0", "本番前夜+"],
            "custom": {"本番前夜+": {"effects": []}, "keep_me": ["x"]},
            "custom_instances": {"1": {"name": "本番前夜+", "record": {"effects": []}}},
            "rules": {"source": "stale"},
        },
    }
    live_inst = {"0": {"name": "本番前夜+", "record": {"effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+9"}]}}}
    cfg = {
        "deck": ["本番前夜+", "ファンシーチャーム+"],
        "items": ["好印象+1"],
        "custom": {},
        "custom_instances": live_inst,
    }
    s = SimpleNamespace(drinks=[SimpleNamespace(name=names[0]), SimpleNamespace(name=names[1])])
    asyncio.run(road._lesson_drink_reserve(SimpleNamespace(step=step), spec, cfg, s))
    assert len(seen) == 1
    assert "rules" not in seen[0]
    assert seen[0]["deck"] == cfg["deck"]
    assert seen[0]["custom_instances"] == live_inst
    assert "本番前夜+" not in seen[0]["custom"]
    assert seen[0]["custom"] == {"keep_me": ["x"]}
    assert spec["battle_utility"]["drink_values"] == [320.0, 290.0]


def test_exam_battles_use_256_rollouts_while_lessons_stay_fast(monkeypatch):
    from types import SimpleNamespace

    r = SimpleNamespace(args={})
    for effort in ("semifast", "balanced"):
        monkeypatch.setenv("GK_TERMINAL_EFFORT", effort)
        # Live produce exams (Midterm & Final) use EXAM_ROLLOUTS (r=256) under semifast/balanced
        assert road.battle_search_rollouts(r, {"kind": "final", "week": 18}, is_lesson=False, stage_key="produce-final") == 256
        assert road.battle_search_rollouts(r, {"kind": "final_exam", "week": 18, "total_weeks": 18}, is_lesson=False) == 256
        assert road.battle_search_rollouts(r, {"week": 18, "total_weeks": 18}, is_lesson=False) == 256
        assert road.battle_search_rollouts(r, {"kind": "midterm", "week": 10}, is_lesson=False, stage_key="produce-midterm") == 256
        assert road.battle_search_rollouts(r, {"kind": "exam", "week": 10}, is_lesson=False) == 256
        # Lessons stay fast under semifast/balanced (r=16)
        assert road.battle_search_rollouts(r, {"kind": "lesson", "week": 16}, is_lesson=True, stage_key="produce-lesson") == 16
        assert road.battle_search_rollouts(r, {"kind": "lesson", "week": 16}, is_lesson=False) == 16
        assert road.battle_search_rollouts(r, {"kind": "oikomi", "week": 17}, is_lesson=True) == 16
        # Non-produce Idol Road battles (`battle_spec is None`) are NOT capped under semifast/balanced
        assert road.battle_search_rollouts(r, None, is_lesson=False, stage_key="road-10") is None

    # Lossless and unset remain time-budgeted (None) across lesson / midterm / final exam
    for effort in ("lossless", None):
        if effort is None:
            monkeypatch.delenv("GK_TERMINAL_EFFORT", raising=False)
        else:
            monkeypatch.setenv("GK_TERMINAL_EFFORT", effort)
        assert road.battle_search_rollouts(r, {"kind": "lesson", "week": 16}, is_lesson=True, stage_key="produce-lesson") is None
        assert road.battle_search_rollouts(r, {"kind": "midterm", "week": 10}, is_lesson=False, stage_key="produce-midterm") is None
        assert road.battle_search_rollouts(r, {"kind": "final", "week": 18}, is_lesson=False, stage_key="produce-final") is None

    # Explicit r.args effort also triggers the same rollout caps (or leaves lossless uncapped)
    for effort in ("semifast", "balanced"):
        r_eff = SimpleNamespace(args={"effort": effort})
        assert road.battle_search_rollouts(r_eff, {"kind": "lesson", "week": 16}, is_lesson=True, stage_key="produce-lesson") == 16
        assert road.battle_search_rollouts(r_eff, {"kind": "midterm", "week": 10}, is_lesson=False) == 256
        assert road.battle_search_rollouts(r_eff, {"kind": "final", "week": 18}, is_lesson=False) == 256
    r_lossless = SimpleNamespace(args={"effort": "lossless"})
    assert road.battle_search_rollouts(r_lossless, {"kind": "lesson", "week": 16}, is_lesson=True) is None
    assert road.battle_search_rollouts(r_lossless, {"kind": "midterm", "week": 10}, is_lesson=False) is None
    assert road.battle_search_rollouts(r_lossless, {"kind": "final", "week": 18}, is_lesson=False) is None

    # Explicit r.args["max_rollouts"] override wins over effort defaults for exams, lessons, and lossless
    r_override = SimpleNamespace(args={"effort": "balanced", "max_rollouts": "96"})
    assert road.battle_search_rollouts(r_override, {"kind": "final", "week": 18}, is_lesson=False) == 96
    assert road.battle_search_rollouts(r_override, {"kind": "midterm", "week": 10}, is_lesson=False) == 96
    assert road.battle_search_rollouts(r_override, {"kind": "lesson", "week": 16}, is_lesson=True) == 96
    r_override_lossless = SimpleNamespace(args={"effort": "lossless", "max_rollouts": 128})
    assert road.battle_search_rollouts(r_override_lossless, {"kind": "final", "week": 18}, is_lesson=False) == 128


def test_logic_exams_route_to_nested2_while_sense_and_lessons_stay_on_race(monkeypatch):
    from types import SimpleNamespace

    assert road.LOGIC_EXAM_SOLVER == "nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2"
    assert road.EXAM_RACE_SOLVER == "race:endgame=2"

    logic_state = SimpleNamespace(cards=[SimpleNamespace(plan="ロジック")])
    sense_state = SimpleNamespace(cards=[SimpleNamespace(plan="センス")])
    anom_state = SimpleNamespace(cards=[SimpleNamespace(plan="アノマリー")])
    r = SimpleNamespace(args={})

    for effort in ("semifast", "balanced"):
        monkeypatch.setenv("GK_TERMINAL_EFFORT", effort)
        # Live Logic Midterm & Final exams route to 2-stage nested2 + endgame=2
        assert road.battle_search_solver(
            r, {"kind": "midterm", "week": 10}, logic_state, is_lesson=False, stage_key="produce-midterm"
        ) == road.LOGIC_EXAM_SOLVER
        assert road.battle_search_solver(
            r, {"kind": "final", "week": 18}, logic_state, is_lesson=False, stage_key="produce-final"
        ) == road.LOGIC_EXAM_SOLVER
        assert road.battle_search_solver(
            r, {"kind": "final_exam", "week": 18, "plan": "ロジック"}, is_lesson=False
        ) == road.LOGIC_EXAM_SOLVER

        # Sense & Anomaly exams route to race:endgame=2 (race r=256 on turns >2, exact endgame on <=2)
        assert road.battle_search_solver(
            r, {"kind": "midterm", "week": 10}, sense_state, is_lesson=False, stage_key="produce-midterm"
        ) == road.EXAM_RACE_SOLVER
        assert road.battle_search_solver(
            r, {"kind": "final", "week": 18}, sense_state, is_lesson=False, stage_key="produce-final"
        ) == road.EXAM_RACE_SOLVER
        assert road.battle_search_solver(
            r, {"kind": "final", "week": 18}, anom_state, is_lesson=False, stage_key="produce-final"
        ) == road.EXAM_RACE_SOLVER
        assert road.battle_search_rollouts(
            r, {"kind": "final", "week": 18}, is_lesson=False, stage_key="produce-final"
        ) == 256

        # Lessons & oikomi stay on default race (None -> race r=16), even for Logic
        assert road.battle_search_solver(
            r, {"kind": "lesson", "week": 16}, logic_state, is_lesson=True, stage_key="produce-lesson"
        ) is None
        assert road.battle_search_solver(
            r, {"kind": "lesson", "week": 16}, logic_state, is_lesson=False
        ) is None
        assert road.battle_search_solver(
            r, {"kind": "oikomi", "week": 17}, logic_state, is_lesson=True
        ) is None
        assert road.battle_search_rollouts(
            r, {"kind": "lesson", "week": 16}, is_lesson=True, stage_key="produce-lesson"
        ) == 16

        # Non-produce Idol Road battles (`battle_spec is None`) stay on default race
        assert road.battle_search_solver(r, None, logic_state, is_lesson=False, stage_key="road-10") is None
        assert road.battle_search_solver(r, None, sense_state, is_lesson=False, stage_key="road-10") is None

    # Lossless / unset effort keep default race
    for effort in ("lossless", None):
        if effort is None:
            monkeypatch.delenv("GK_TERMINAL_EFFORT", raising=False)
        else:
            monkeypatch.setenv("GK_TERMINAL_EFFORT", effort)
        assert road.battle_search_solver(
            r, {"kind": "final", "week": 18}, logic_state, is_lesson=False
        ) is None
        assert road.battle_search_solver(
            r, {"kind": "final", "week": 18}, sense_state, is_lesson=False
        ) is None

    # Explicit r.args["solver"] override wins; explicit r.args["max_rollouts"] keeps default race
    monkeypatch.setenv("GK_TERMINAL_EFFORT", "balanced")
    r_solver = SimpleNamespace(args={"solver": "race:z=2.0"})
    assert road.battle_search_solver(
        r_solver, {"kind": "final", "week": 18}, logic_state, is_lesson=False
    ) == "race:z=2.0"
    r_rollouts = SimpleNamespace(args={"max_rollouts": "128"})
    assert road.battle_search_solver(
        r_rollouts, {"kind": "final", "week": 18}, logic_state, is_lesson=False
    ) is None
    assert road.battle_search_solver(
        r_rollouts, {"kind": "final", "week": 18}, sense_state, is_lesson=False
    ) is None


def test_ocr_regions_2d_packs_compact_canvas_and_maps_boxes_with_ocr_only():
    """`ocr_regions` 2D-packs HUD + digit crops into a compact <=540x<960 canvas, passes `ocr_only=True`
    when supported (falling back on legacy reader signatures), and maps 2D boxes accurately back to frame pixels."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    frame = np.zeros((960, 540, 3), np.uint8)
    regions = {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "mult": (84, 38, 92, 70),
        "score": (443, 96, 88, 30),
        "rival0": (166, 98, 51, 28, 2),
        "rival1": (219, 98, 51, 28, 2),
        "rival2": (272, 98, 51, 28, 2),
        "rival3": (332, 98, 51, 28, 2),
        "rival4": (386, 98, 51, 28, 2),
        "turn": (18, 42, 46, 49, 3, 1),
        "hp": (431, 156, 35, 27, 3),
        "genki": (490, 133, 30, 27, 3),
        "genki_inv": (490, 133, 30, 27, 3, 2),
        "genki_alt": (490, 133, 30, 27, 4, 2),
        "leading": (440, 96, 28, 30, 3),
    }

    # Stamp a distinct color into each crop so the mock reader can verify exact 2D placement without overlap.
    for idx, (name, reg) in enumerate(regions.items(), start=1):
        x, y, w, h = reg[:4]
        if len(reg) <= 5 or not reg[5]:
            frame[y:y + h, x:x + w] = (idx * 10 % 250, idx * 30 % 250, idx * 50 % 250)

    seen_canvases = []
    ocr_only_flags = []

    # Build expected placement map via _build_ocr_canvas to emit synthetic detections at exact cells.
    crops_preview = {}
    for name, reg in regions.items():
        x, y0, w, h = reg[:4]
        k = reg[4] if len(reg) > 4 else 1
        crops_preview[name] = (np.zeros((h * k, w * k, 3), np.uint8), x, y0, k)
    _, placed = road._build_ocr_canvas(crops_preview)

    def reader_with_ocr_only(canvas, *, ocr_only=False):
        seen_canvases.append(canvas.shape)
        ocr_only_flags.append(ocr_only)
        ch, cw = canvas.shape[:2]
        els = []
        for name, (px, py, rw, rh, x, y0, k) in placed.items():
            # Place a box slightly overhanging left edge on `hand` to test clamping to [0, 540].
            bx = px - 2 if name == "hand" else px + 4
            by = py + 3
            bw = 82 if name == "hand" else max(4, rw - 8)
            bh = max(4, rh - 6)
            els.append({"text": name, "box": (bx / cw, by / ch, bw / cw, bh / ch)})
        return {"elements": els}

    r = SimpleNamespace(service=SimpleNamespace(reader=reader_with_ocr_only))
    got = asyncio.run(road.ocr_regions(r, frame, regions))
    assert ocr_only_flags == [True]
    ch, cw, _ = seen_canvases[0]
    assert cw <= 540 and ch <= 960
    by_shelf: dict[int, list[tuple[int, int, int, int]]] = {}
    for px, py, rw, rh, *_ in placed.values():
        by_shelf.setdefault(py, []).append((px, py, rw, rh))
    shelves_sorted = sorted(by_shelf.items())
    for _, row_boxes in shelves_sorted:
        row_boxes.sort(key=lambda b: b[0])
        for (px1, _, rw1, rh1), (px2, _, rw2, rh2) in zip(row_boxes, row_boxes[1:]):
            assert px2 - (px1 + rw1) >= max(48, round(3.0 * max(rh1, rh2)))
    for (_, prev_boxes), (next_py, _) in zip(shelves_sorted, shelves_sorted[1:]):
        prev_bottom = max(py + rh for _, py, _, rh in prev_boxes)
        assert next_py - prev_bottom >= 24
    assert set(got) == set(regions)
    for name, reg in regions.items():
        x, y0, w, h = reg[:4]
        k = reg[4] if len(reg) > 4 else 1
        assert len(got[name]) == 1 and got[name][0]["text"] == name
        gx, gy, gw, gh = got[name][0]["box"]
        if name == "hand":
            assert gx == pytest.approx(0.0) and gw == pytest.approx(80.0)
        else:
            assert gx == pytest.approx(x + 4 / k)
            assert gy == pytest.approx(y0 + 3 / k)
            assert gw == pytest.approx((w * k - 8) / k)

    # Legacy reader without `ocr_only` parameter must fall back cleanly, and single-crop canvas shrinks tightly.
    legacy_shapes = []

    def legacy_reader(canvas):
        legacy_shapes.append(canvas.shape)
        return {"elements": [{"text": "title", "box": (0.2, 0.2, 0.6, 0.6)}]}

    r2 = SimpleNamespace(service=SimpleNamespace(reader=legacy_reader))
    got2 = asyncio.run(road.ocr_regions(r2, frame, {"title": (40, 420, 300, 40)}))
    assert got2["title"][0]["text"] == "title"
    assert legacy_shapes[0][1] <= 340 and legacy_shapes[0][0] <= 80


def test_build_ocr_canvas_enforces_height_proportional_hgap_and_vgap():
    """`_build_ocr_canvas` enforces `hgap >= max(48, round(3.0 * max(h1, h2)))` and `vgap >= 24`."""
    import numpy as np

    crops = {
        "tall_a": (np.zeros((100, 180, 3), np.uint8), 0, 0, 1),
        "tall_b": (np.zeros((100, 180, 3), np.uint8), 0, 0, 1),
        "mid_a": (np.zeros((40, 180, 3), np.uint8), 0, 0, 1),
        "mid_b": (np.zeros((35, 180, 3), np.uint8), 0, 0, 1),
        "tiny_a": (np.zeros((12, 40, 3), np.uint8), 0, 0, 1),
        "tiny_b": (np.zeros((12, 40, 3), np.uint8), 0, 0, 1),
    }
    canvas, placed = road._build_ocr_canvas(crops)
    assert canvas.shape[1] <= 540 and canvas.shape[0] <= 960
    # Two 100px-tall crops require hgap=300 (12+180+300+180+12 = 684 > 540), so they must not share a shelf.
    assert placed["tall_a"][1] != placed["tall_b"][1]
    # mid_a (h=40) and mid_b (h=35) require hgap=120 (12+180+120+180+12 = 504 <= 540), so they share a shelf.
    assert placed["mid_a"][1] == placed["mid_b"][1]
    assert placed["mid_b"][0] - (placed["mid_a"][0] + placed["mid_a"][2]) == 120
    # tiny_a and tiny_b (h=12, 3*12=36) must still respect the 48 px minimum hgap.
    assert placed["tiny_a"][1] == placed["tiny_b"][1]
    assert placed["tiny_b"][0] - (placed["tiny_a"][0] + placed["tiny_a"][2]) >= 48

    by_shelf: dict[int, list[tuple[int, int, int, int]]] = {}
    for px, py, rw, rh, *_ in placed.values():
        by_shelf.setdefault(py, []).append((px, py, rw, rh))
    shelves_sorted = sorted(by_shelf.items())
    for _, row_boxes in shelves_sorted:
        row_boxes.sort(key=lambda b: b[0])
        for (px1, _, rw1, rh1), (px2, _, rw2, rh2) in zip(row_boxes, row_boxes[1:]):
            assert px2 - (px1 + rw1) >= max(48, round(3.0 * max(rh1, rh2)))
    for (_, prev_boxes), (next_py, _) in zip(shelves_sorted, shelves_sorted[1:]):
        prev_bottom = max(py + rh for _, py, _, rh in prev_boxes)
        assert next_py - prev_bottom >= 24


def test_wait_ready_pixel_gates_initial_wait_and_skips_duplicate_ocr_when_stable(monkeypatch):
    """`_wait_ready` waits locally for SKIP + hand stillness before firing OCR, and accepts stability
    without a second `read_hud` OCR pass when all dynamic HUD+hand ROI pixels stay unchanged (< 0.5 diff)."""
    import asyncio
    from collections import Counter
    from types import SimpleNamespace

    import numpy as np

    f_anim = np.full((960, 540, 3), 20, np.uint8)
    f_still = np.full((960, 540, 3), 80, np.uint8)
    f_moved = f_still.copy()
    f_moved[818:860, 100:200] = 240  # hand pixels changed

    rois = {
        "hand": (0, 818, 540, 42),
        "skip": (468, 584, 64, 50),
        "turn": (18, 42, 46, 49),
        "hp": (431, 156, 35, 27),
        "score": (443, 96, 88, 30),
    }

    def mk_hud(frame, **extra):
        base = dict(
            turns_left=6, type="da", mult=1209, hp=22, genki=0, score=2169, skip=True,
            hand=[("無自覚チャーム+", 108.0), ("眠気", 270.0)],
            exact_slots=True, slot_source="labels", select=False, rivals=[6593], frame=frame,
        )
        base.update(extra)
        return base

    # Case 1: Initial frame has no SKIP -> skip_changes + _wait_hand_still run before read_hud;
    # follow-up frame after 0.18s matches pixels -> settles in 1 read_hud call!
    events = []
    frames = iter([f_anim, f_still])

    async def fake_frame():
        return next(frames, f_still)

    async def fake_skip_changes(r, limit, shown):
        events.append(("skip_changes", shown))
        return True

    async def fake_hand_still(r, **kw):
        events.append(("hand_still", kw.get("initial") is not None))

    read_calls = 0

    async def fake_read_hud(r, names):
        nonlocal read_calls
        read_calls += 1
        events.append("read_hud")
        r._hud_rois = (id(f_still), rois)
        return mk_hud(f_still)

    monkeypatch.setattr(road, "_skip_visible", lambda r, f: f is f_still or f is f_moved)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "_wait_hand_still", fake_hand_still)
    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))

    checks = Counter()
    r = SimpleNamespace(road_produce=True, frame=fake_frame)
    got = asyncio.run(road._wait_ready(r, [], checks=checks))
    assert events == [("skip_changes", True), ("hand_still", False), "read_hud"]
    assert read_calls == 1 and got["double_checked"] and checks["pixel_stable"] == 1

    # Case 2: Follow-up frame pixels changed in hand ROI -> MUST fire a 2nd read_hud call!
    read_calls = 0
    frames2 = iter([f_still, f_moved, f_still])

    async def fake_frame2():
        return next(frames2, f_still)

    r2 = SimpleNamespace(road_produce=True, frame=fake_frame2)
    checks2 = Counter()
    got2 = asyncio.run(road._wait_ready(r2, [], checks=checks2))
    assert read_calls == 2 and got2["double_checked"] and checks2["pixel_stable"] == 0

    # Case 3: First read missing exact_slots -> MUST NOT shortcut on pixel match!
    read_calls = 0

    async def fake_read_hud_inexact(r, names):
        nonlocal read_calls
        read_calls += 1
        r._hud_rois = (id(f_still), rois)
        return mk_hud(f_still, exact_slots=False, slot_source="strips")

    monkeypatch.setattr(road, "read_hud", fake_read_hud_inexact)
    r3 = SimpleNamespace(road_produce=True, frame=lambda: asyncio.sleep(0, result=f_still))
    checks3 = Counter()
    asyncio.run(road._wait_ready(r3, [], checks=checks3))
    assert read_calls == 2 and checks3["pixel_stable"] == 0


def test_landed_skips_ocr_on_confirmed_skip_disappearance_and_guards_flicker(monkeypatch):
    """`_landed` returns True with 0 OCR calls when local SKIP disappears and stays absent 0.08 s later,
    and falls back to `read_hud` on a 1-frame flicker or untrusted local detector."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    f_gone = np.zeros((960, 540, 3), np.uint8)
    f_back = np.full((960, 540, 3), 255, np.uint8)
    sig = (["眠気"], 5)

    ocr_calls = 0

    async def fake_read_hud(r, names):
        nonlocal ocr_calls
        ocr_calls += 1
        return {"turns_left": 4, "hand": [], "skip": False, "select": False, "frame": f_gone}

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(road, "skip_changes", lambda *a, **kw: asyncio.sleep(0, result=True))
    monkeypatch.setattr(road, "_skip_visible", lambda r, f: f is f_back)

    # Confirmed absence: 0 OCR calls!
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f_gone), _skip_local_trusted=True)
    assert asyncio.run(road._landed(r, ["眠気"], sig)) is True
    assert ocr_calls == 0

    # 1-frame flicker (SKIP reappears on 0.08 s check): must fall back to read_hud!
    r_flicker = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f_back), _skip_local_trusted=True)
    assert asyncio.run(road._landed(r_flicker, ["眠気"], sig)) is True
    assert ocr_calls == 1

    # Untrusted local detector: must fall back to read_hud without trusting skip_changes!
    ocr_calls = 0
    r_untrusted = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f_gone), _skip_local_trusted=False)
    assert asyncio.run(road._landed(r_untrusted, ["眠気"], sig)) is True
    assert ocr_calls == 1

    # Unset _skip_local_trusted (uncalibrated local detector): must NOT return OCR-free!
    ocr_calls = 0
    r_unset = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f_gone))
    assert asyncio.run(road._landed(r_unset, ["眠気"], sig)) is True
    assert ocr_calls == 1


def test_needs_selection_scene_and_lesson_opening_reuse(tmp_path, monkeypatch):
    """`_needs_selection_scene` skips full `_scene` on clean `labels`/`exact_slots` hands, falls back on
    ambiguous hands or post-refusal recovery; Lesson T1 reuses the settled HUD when `read_statuses` is None."""
    import asyncio
    import json
    from types import SimpleNamespace

    from gk.agent.scene import El, View

    clean_labels = {"skip": True, "select": False, "hand_partial": False, "exact_slots": True, "slot_source": "labels"}
    assert not road._needs_selection_scene(clean_labels, {})
    assert road._needs_selection_scene(clean_labels, {"眠気": "refused"})
    assert road._needs_selection_scene({**clean_labels, "exact_slots": False, "slot_source": "strips"}, {})
    assert road._needs_selection_scene({**clean_labels, "hand_partial": True}, {})
    assert not road._needs_selection_scene({**clean_labels, "select": True}, {})

    # End-to-end lesson opening: read_statuses returns None -> wait_ready runs only 2x (opening + post-piles),
    # NOT 3x, and _scene is NOT spawned during search because HUD has exact_slots=True, slot_source="labels".
    (tmp_path / "zukan").mkdir()
    (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"item": []}}))
    deck = ["表現の基本", "アピールの基本", "ポーズの基本", "表情の基本", "ステップの基本", "視線の基本"]
    h1 = {
        "turns_left": 8, "mult": 100, "type": "vo", "hp": 28, "genki": 0, "score": 0,
        "hand": [("表現の基本", 115.5), ("アピールの基本", 269.5), ("ポーズの基本", 423.5)],
        "exact_slots": True, "slot_source": "labels", "double_checked": True,
        "select": False, "skip": True, "rivals": [], "frame": None,
    }
    selection_calls = 0
    scene_descs = []
    huds = iter([h1, h1, None])

    fake_wait_ready = scripted_wait_ready(huds)

    async def fake__scene(pred, desc="", timeout=12.0):
        scene_descs.append(desc)
        return View([], 1.0)

    async def spy_selection_scene(r, hud):
        nonlocal selection_calls
        selection_calls += 1
        return await orig_selection_scene(r, hud)

    orig_selection_scene = road._selection_scene
    monkeypatch.setattr(road, "_selection_scene", spy_selection_scene)
    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "read_piles", lambda r, c, it: asyncio.sleep(
        0, result={"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [], "counts": {}, "items": {}}))
    monkeypatch.setattr(road, "read_customs", lambda *a: asyncio.sleep(0, result={}))
    monkeypatch.setattr(road, "read_statuses", lambda r: asyncio.sleep(0, result=None))
    monkeypatch.setattr(road, "master_check", lambda r, cfg: asyncio.sleep(0, result=cfg))
    monkeypatch.setattr(road, "select_card", lambda r, x, m, c: asyncio.sleep(0, result=("ok", m)))
    monkeypatch.setattr(road, "landed", lambda *a: asyncio.sleep(0, result=True))
    monkeypatch.setattr(road, "skip_changes", lambda *a, **kw: asyncio.sleep(0, result=True))
    monkeypatch.setattr(road, "nap", lambda *a: asyncio.sleep(0))
    mock_card_transport(monkeypatch)

    clear_view = View([El("text", (0.2, 0.25, 0.6, 0.08), "CLEAR")], 10.0)
    r = SimpleNamespace(
        args={"idol": "藤田ことね", "fast": "1"},
        road_stage=None,
        road_trace="test-lesson-opening-reuse.jsonl",
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path), send=lambda m: asyncio.sleep(0), reader=None),
        step=lambda *a: asyncio.sleep(0),
        poke=lambda *a, **kw: asyncio.sleep(0),
        scene=lambda *a, **kw: asyncio.sleep(0, result=clear_view),
        _scene=fake__scene,
    )
    res = asyncio.run(road.play_battle(
        r, budget=0.05, drinks=None, is_lesson=True, clear_score=80, perfect_score=160,
        battle_spec={"kind": "lesson", "turns": 8, "clear_score": 80, "perfect_score": 160},
    ))
    assert res.startswith("CLEAR:")
    # 1 opening + 1 post-read_piles + 1 after T1 play (battle over -> None); NO redundant T1 wait_ready!
    assert fake_wait_ready.await_count == 3
    assert selection_calls == 0
    assert scene_descs == []


def test_clock_span_concurrent_gather_never_corrupts_cur():
    """Concurrent `asyncio.gather` spans exiting out of order must restore `cur == 'other'` and keep
    disjoint wall-clock attribution accurate."""
    import asyncio
    import time

    from gk.agent.timing import Clock

    c = Clock()

    async def worker(delay_start: float, hold: float):
        await asyncio.sleep(delay_start)
        with c.span("ocr"):
            await asyncio.sleep(hold)

    async def main():
        # Task 1 starts first and finishes FIRST (0.00 -> 0.03); Task 2 starts second and finishes SECOND (0.01 -> 0.06).
        # The old `prev = self.cur` bug saved prev="ocr" for Task 2 and left `c.cur == "ocr"` forever!
        await asyncio.gather(worker(0.0, 0.03), worker(0.01, 0.05))
        assert c.cur == "other"
        await asyncio.sleep(0.04)  # must be billed to "other", NOT "ocr"
        return c.line()

    t0 = time.perf_counter()
    line = asyncio.run(main())
    elapsed = time.perf_counter() - t0
    assert c.cur == "other"
    tokens = line.split()
    fields = dict(zip(tokens[::2], tokens[1::2]))
    assert fields["ocr"].endswith("/2")
    ocr_s = float(fields["ocr"].split("/")[0])
    other_s = float(fields["other"].split("/")[0])
    total_s = float(fields["total"])
    assert 0.04 <= ocr_s <= 0.09
    assert other_s >= 0.03
    assert abs((ocr_s + other_s) - total_s) < 0.02
    assert abs(total_s - elapsed) < 0.05


def test_road_direct_reader_calls_are_instrumented_on_clock():
    """Direct `r.service.reader` calls in `road.py` (`empty_hand`, `read_refusal`) record `ocr` spans."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from gk.agent.timing import clock

    blank = np.zeros((960, 540, 3), np.uint8)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=blank),
        service=SimpleNamespace(reader=lambda f, *, ocr_only=False: {"elements": [{"text": "手札0枚"}]}),
    )
    assert asyncio.run(road.empty_hand(r)) is True
    assert asyncio.run(road.read_refusal(r)) is None
    assert clock(r).counts["ocr"] == 2
    assert clock(r).cur == "other"


def test_skip_changes_and_wait_hand_still_use_subregion_frame_part(monkeypatch, draw_skip_plate):
    """`skip_changes` and `_wait_hand_still` grab only narrow `part=` sub-regions on poll ticks."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from gk.agent import battle_targets

    # 1. Non-produce skip_changes grabs only (476, 592, 48, 40) and matches skip_shown() exactly.
    f_no_skip = np.zeros((960, 540, 3), dtype=np.uint8)
    f_with_skip = np.zeros((960, 540, 3), dtype=np.uint8)
    f_with_skip[592:612, 476:524] = 240  # white background
    f_with_skip[592:612, 476:481] = 20   # ~10% dark ink (0.05 < dark < 0.14, 0.65 < white < 0.85)
    f_with_skip[592:612, 518:524] = 150  # midtone border so white fraction is ~0.77
    assert road.skip_shown(f_no_skip) is False
    assert road.skip_shown(f_with_skip) is True

    parts_seen: list[tuple[int, int, int, int] | None] = []
    seq = iter([f_no_skip, f_with_skip])

    async def fake_frame(part=None):
        parts_seen.append(part)
        f = next(seq, f_with_skip)
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    r_non_prod = SimpleNamespace(road_produce=False, frame=fake_frame)
    assert asyncio.run(road.skip_changes(r_non_prod, 1.0, shown=True)) is True
    assert parts_seen == [(476, 592, 48, 40), (476, 592, 48, 40)]

    # 2. road_produce skip_changes polls the cached detected skip region with `part=`, then confirms full frame.
    f_prod_off = np.zeros_like(f_no_skip)
    f_prod_on = f_prod_off.copy()
    plate = draw_skip_plate(f_prod_on)

    prod_parts: list[tuple[int, int, int, int] | None] = []
    prod_seq = iter([f_prod_off, f_prod_on, f_prod_on])

    async def fake_prod_frame(part=None):
        prod_parts.append(part)
        f = next(prod_seq, f_prod_on)
        if part is not None:
            x, y, w, h = part
            return f[y:y + h, x:x + w]
        return f

    r_prod = SimpleNamespace(road_produce=True, frame=fake_prod_frame)
    assert not road._skip_visible(r_prod, f_prod_off)
    assert asyncio.run(road.skip_changes(r_prod, 1.0, shown=True)) is True
    assert prod_parts == [plate, plate, None]

    # 3. _wait_hand_still polls only the detected hand strip via `part=`.
    hand_parts: list[tuple[int, int, int, int] | None] = []
    still_frame = np.full((960, 540, 3), 100, dtype=np.uint8)

    async def fake_hand_frame(part=None):
        hand_parts.append(part)
        if part is not None:
            x, y, w, h = part
            return still_frame[y:y + h, x:x + w]
        return still_frame

    r_hand = SimpleNamespace(frame=fake_hand_frame)
    asyncio.run(road._wait_hand_still(r_hand, hold=0.0, limit=0.5, poll=0.0, initial=still_frame))
    hand = battle_targets.hand_and_skip(still_frame)["hand"]
    assert hand_parts and all(p == hand for p in hand_parts)


def test_wait_ready_skips_initial_read_hud_when_skip_local_already_calibrated(monkeypatch):
    """Once `_skip_local_trusted is True`, `_wait_ready` skips the initial wasted `read_hud` while SKIP is hidden."""
    import asyncio
    from collections import Counter
    from types import SimpleNamespace

    import numpy as np

    from gk.agent.scene import View

    f_anim = np.zeros((960, 540, 3), np.uint8)
    f_ready = np.full((960, 540, 3), 240, np.uint8)
    events: list[str] = []
    skip_results = iter([False, True])
    ready_hud = {
        "turns_left": 5, "type": "vi", "mult": 1500, "hp": 12, "genki": 8, "score": 50000,
        "skip": True, "hand": [("楽観的+", 200.0)], "exact_slots": True,
        "slot_source": "labels", "select": False, "rivals": [60000], "frame": f_ready,
        "roi_ms": 200, "scene_ms": 0,
    }

    async def fake_skip_changes(_r, _limit, shown=True):
        res = next(skip_results)
        events.append(f"skip_changes:{res}")
        return res

    async def fake_read_hud(_r, _names):
        events.append("read_hud")
        return dict(ready_hud)

    async def fake_scene(timeout=10):
        events.append("scene")
        return View([], 1.0)

    monkeypatch.setattr(road, "_skip_visible", lambda _r, f: f is f_ready)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "_wait_hand_still", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(road, "_hud_pixels_stable", lambda *a, **kw: False)
    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road, "nap", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(road, "battle_over", lambda _v: False)
    monkeypatch.setattr(road, "status_overlay_close", lambda _v, _f: None)

    r = SimpleNamespace(
        road_produce=True,
        _skip_local_trusted=True,
        frame=lambda: asyncio.sleep(0, result=f_anim),
        scene=fake_scene,
    )
    got = asyncio.run(road._wait_ready(r, [], checks=Counter()))
    assert got is not None and got["score"] == 50000
    # Skipped the wasted initial `read_hud` before `scene`, then read HUD once SKIP returned.
    assert events == ["skip_changes:False", "scene", "skip_changes:True", "read_hud", "read_hud"]


@pytest.mark.parametrize("select_title", ["ラブリーウインク", None])
def test_checked_selection_recovers_unupgraded_variant_on_midterm_lift_preview(monkeypatch, select_title):
    """W10 Midterm T9 regression: when opening deck scan misread an un-upgraded copy as `+`,
    lifting `ラブリーウインク+` and seeing crisp tooltip `ラブリーウインク` must deselect,
    record the verified slot, and return `replan` instead of looping on `title unavailable`."""
    import asyncio
    import cv2
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from gk.config import CONFIG

    stem = (CONFIG.data / "road" / "traces"
            / "葛城リーリヤ【白線】-produce-midterm-1797768978.lift-1797769351900317392")
    json_path = Path(str(stem) + ".json")
    jpg_path = Path(str(stem) + ".jpg")
    if not json_path.is_file() or not jpg_path.is_file():
        pytest.skip("requires saved midterm lift-1797769351900317392 fixture")

    reading = json.loads(json_path.read_text())
    frame = cv2.imread(str(jpg_path))
    meant = reading["meant"]
    assert meant == "ラブリーウインク+"
    x = reading["slot_x"]
    deck = ["ラブリーウインク+", "ラブリーウインク+", "ゆるふわおしゃべり", "もう怖くないから+"]
    original_deck = list(deck)
    hand = [("ラブリーウインク+", x), ("ゆるふわおしゃべり", 268.0), ("もう怖くないから+", 432.0)]
    before = {"hand": hand, "skip": True, "turns_left": 2, "hp": 32, "genki": 9, "score": 17482,
              "type": "da", "mult": 857, "select": False, "hand_partial": False, "frame": frame}
    anchor = (frame.shape[1] / 2, frame.shape[0] / 3)
    fresh = dict(before, select=True, deselect=anchor)
    taps: list[tuple] = []
    slots: list[tuple[float, str]] = []
    lifts: list[list] = []

    monkeypatch.setattr(road, "select_card", lambda *a, **kw: asyncio.sleep(0, result=("unknown", select_title)))
    monkeypatch.setattr(road, "read_hud", lambda *a, **kw: asyncio.sleep(0, result=fresh))
    monkeypatch.setattr(road, "nap", lambda *a, **kw: asyncio.sleep(0))

    r = SimpleNamespace(
        road_produce=True,
        service=SimpleNamespace(reader=lambda _f: reading["scene"]),
        step=lambda *a, **kw: asyncio.sleep(0),
        poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)),
    )
    got_x, verdict, title = asyncio.run(
        road._checked_selection(r, x, meant, deck, deck, slots, lifts, before, deck)
    )
    assert (got_x, verdict, title) == (x, "replan", "ラブリーウインク")
    assert taps == [anchor]
    assert deck == original_deck
    assert slots == [(x, "ラブリーウインク")]
    assert [n for n, _ in road.apply_verified_slots(hand, slots)] == [
        "ラブリーウインク", "ゆるふわおしゃべり", "もう怖くないから+"
    ]


@pytest.mark.parametrize("select_title,tooltip_text,expect_replan", [
    ("ラブリーウインク", "ラブリーウインク", True),
    (None, "ラブリーウインク", True),
    ("眠気", "ラブリーウインク", False),
    ("ラブリーウインク", "眠気", False),
])
def test_checked_selection_unupgraded_variant_requires_matching_tooltip_title(
    monkeypatch, select_title, tooltip_text, expect_replan
):
    """Un-upgraded variant recovery must require agreement between tooltip OCR and any
    select_card title, and must never trigger for an unrelated card."""
    import asyncio
    import numpy as np
    from types import SimpleNamespace
    from gk.agent import battle_targets, exam_resume

    frame = np.zeros((960, 540, 3), np.uint8)
    meant = "ラブリーウインク+"
    x = 107.0
    deck = ["ラブリーウインク+", "ゆるふわおしゃべり", "もう怖くないから+"]
    hand = [(meant, x), ("ゆるふわおしゃべり", 268.0), ("もう怖くないから+", 432.0)]
    before = {"hand": hand, "skip": True, "turns_left": 2, "hp": 32, "genki": 9, "score": 17482,
              "type": "da", "mult": 857, "select": False, "hand_partial": False, "frame": frame}
    anchor = (270.0, 320.0)
    fresh = dict(before, select=True, deselect=anchor)
    raw_scene = {
        "ts": 1.0,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.87, 0.58, 0.10, 0.06], "text": "SKIP", "state": "secondary"},
            {"kind": "text", "box": [0.34, 0.465, 0.32, 0.028], "text": tooltip_text, "score": 0.99},
        ],
    }
    taps: list[tuple] = []
    slots: list[tuple[float, str]] = []

    monkeypatch.setattr(road, "select_card", lambda *a, **kw: asyncio.sleep(0, result=("unknown", select_title)))
    monkeypatch.setattr(road, "read_hud", lambda *a, **kw: asyncio.sleep(0, result=fresh))
    monkeypatch.setattr(road, "nap", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189))
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, pos: (int(x), 726) if pos in (None, x) else None)
    monkeypatch.setattr(exam_resume, "preview", lambda *a, **kw: None)

    r = SimpleNamespace(
        road_produce=True,
        service=SimpleNamespace(reader=lambda _f: raw_scene),
        step=lambda *a, **kw: asyncio.sleep(0),
        poke=lambda *pt: asyncio.sleep(0, result=taps.append(pt)),
    )
    _, verdict, title = asyncio.run(
        road._checked_selection(r, x, meant, deck, deck, slots, [], before, deck)
    )
    if expect_replan:
        assert (verdict, title) == ("replan", "ラブリーウインク")
        assert taps == [anchor]
        assert slots == [(x, "ラブリーウインク")]
    else:
        assert verdict == "unknown"
        assert not taps
        assert not slots


@pytest.mark.parametrize(
    ("before_score", "after_score", "extra", "expect_play"),
    [
        (56, 561, {}, True),
        (561, 56, {}, True),
        (56, 156, {}, True),
        (56, 121, {}, False),
        (56, 560, {}, False),
        (56, 561, {"type": "vi"}, False),
        (56, 561, {"hp": 40}, False),
        (56, 561, {"hand": [("手拍子+", 268.0)]}, False),
    ],
)
def test_play_ranked_drink_score_flicker_vs_changed_after_search(
    monkeypatch, before_score, after_score, extra, expect_play
):
    import asyncio
    import time
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np
    from gk.agent.scene import View

    frame = np.zeros((960, 540, 3), np.uint8)
    m = road.Mirror(
        ["幸せのおまじない+", "手拍子+", "オトメゴコロ+"],
        [9.18] * 12,
        45,
        road.load_cards(),
        drinks=["ブーストエキス"],
    )
    m.sync_hand(["幸せのおまじない+"])
    a = sim.drink_action(0)
    hud = dict(
        turns_left=12, hp=45, genki=0, score=before_score, type="da",
        skip=True, select=False, hand=[("幸せのおまじない+", 107.0)], frame=frame,
    )
    current = {**hud, "score": after_score, **extra}
    confirm = AsyncMock(return_value=True)
    icons = [(0, "ブーストエキス", (160, 900))]
    monkeypatch.setattr(road, "read_hud", AsyncMock(side_effect=[current]))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "use_drink", confirm)
    monkeypatch.setattr(road, "reconcile_drink", AsyncMock())
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw: icons)
    monkeypatch.setattr(road, "drink_screen_coord", lambda drinks, slot, live_drinks=None: (slot, (160, 900)))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)

    async def scene(*_args):
        return View([], time.time())

    r = SimpleNamespace(
        road_produce=True,
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        _scene=scene,
    )
    ok = asyncio.run(road.play_ranked_drink(r, m, a, {a: (1.0, 1)}, hud, [], None))
    assert ok is expect_play
    if expect_play:
        assert confirm.await_count == 1
        assert r.road_drink_refusal is None
    else:
        confirm.assert_not_awaited()
        assert r.road_drink_stale is True
        assert r.road_drink_refusal is not None


def test_reconcile_drink_boost_extract_skips_lesson_event_icon_and_reads_half_cost(monkeypatch):
    import asyncio
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import cv2
    import numpy as np
    from gk.agent import lesson_hud

    # Post-ブーストエキス lesson frame: circular blue event icon at (39, 127) above
    # the two real status diamonds at (31, 234) and (31, 280).
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    cv2.circle(frame, (39, 127), 18, (255, 180, 2), -1)
    cv2.fillConvexPoly(frame, np.array([[31, 214], [51, 234], [31, 254], [11, 234]]), (255, 180, 2))
    cv2.fillConvexPoly(frame, np.array([[31, 260], [51, 280], [31, 300], [11, 280]]), (255, 180, 2))
    monkeypatch.setattr(lesson_hud, "lesson_boxes", lambda _f: {"turn": (52, 49, 53, 36, 3, 1)})

    lib = road.load_cards()
    before = road.Mirror(["ファンサの基本"], [1.0] * 8, 36, lib, drinks=["ブーストエキス", "リカバリドリンク"])
    trial = road.Mirror(["ファンサの基本"], [1.0] * 8, 36, lib, drinks=["ブーストエキス", "リカバリドリンク"])
    trial.play_drink(0)
    assert trial.s.tbuff["half_cost"] == 3

    poked: list[tuple[int, int]] = []
    popup_pages = [[
        {"box": [90, 220, 220, 24], "text": "パラメータ上昇量増加"},
        {"box": [90, 248, 180, 22], "text": "30% 3ターン"},
        {"box": [90, 300, 180, 24], "text": "消費体力減少"},
        {"box": [90, 328, 120, 22], "text": "3ターン"},
    ]]

    async def fake_poke(x, y):
        poked.append((x, y))

    async def fake_read_popup_texts(r, scrolls, at, notches=6, to_end=False):
        # Poking the circular event icon opens the event popup (no statuses);
        # only poking the real status diamond opens the status list popup.
        assert poked and poked[-1][1] >= 200
        return popup_pages

    hud = dict(turns_left=8, hp=34, genki=0, score=0, skip=True, select=False, frame=frame)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [(0, "リカバリドリンク", (72, 900))])
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    monkeypatch.setattr(road, "_wait_round_x", AsyncMock(return_value=(480, 820)))
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup_texts)
    monkeypatch.setattr(road, "close_popup", AsyncMock())
    monkeypatch.setattr(road, "corroborate_statuses", AsyncMock())

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        frame=AsyncMock(return_value=frame),
        poke=fake_poke,
        wheel=AsyncMock(),
    )
    asyncio.run(road.reconcile_drink(r, before, trial, [], hud, "ブーストエキス"))
    assert len(poked) == 1
    assert abs(poked[0][0] - 31) <= 3 and abs(poked[0][1] - 234) <= 3


def test_reconcile_drink_accepts_cleared_debuff_immune_after_hats_extract(monkeypatch):
    """Wave 40B (W14): 特製ハツボシエキス's 消費体力増加 consumes 低下状態無効 (1 → 0),
    removing 低下状態無効 from the status popup; absent status must reconcile as 0."""
    import asyncio
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import cv2
    import numpy as np
    from gk.agent import lesson_hud
    from gk.agent.actions import Failed

    lib = road.load_cards()
    before = road.Mirror(["ファンサの基本"], [1.0] * 8, 45, lib, drinks=["ミックススムージー", "特製ハツボシエキス"])
    before.s.debuff_immune = 1
    before.s.genki = 6
    trial = road.Mirror(["ファンサの基本"], [1.0] * 8, 45, lib, drinks=["ミックススムージー", "特製ハツボシエキス"])
    trial.s.debuff_immune = 1
    trial.s.genki = 6
    trial.play_drink(1)
    assert trial.s.debuff_immune == 0
    assert trial.s.tbuff.get("double_cost", 0) == 0

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    hud = dict(turns_left=8, hp=45, genki=4, score=0, skip=True, select=False, frame=frame)
    monkeypatch.setattr(road, "read_hud", AsyncMock(return_value=hud))
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [(0, "ミックススムージー", (72, 900))])
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)
    monkeypatch.setattr(lesson_hud, "lesson_boxes", lambda _f: {"turn": (52, 49, 53, 36, 3, 1)})

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        frame=AsyncMock(return_value=frame),
    )

    # 1. Exact W14 popup: スキルカード追加発動 + ?厳選初星ブレンド, 低下状態無効 absent → passes.
    monkeypatch.setattr(
        road,
        "read_statuses",
        AsyncMock(return_value={
            "スキルカード追加発動": {"line": "1回 1ターン", "times": 1, "turns": 1, "n": 1},
            "?厳選初星ブレンド": {"line": ""},
        }),
    )
    asyncio.run(road.reconcile_drink(r, before, trial, [], hud, "特製ハツボシエキス"))

    # 2. If 低下状態無効 is still present at 1, reconciliation must still fail.
    monkeypatch.setattr(
        road,
        "read_statuses",
        AsyncMock(return_value={
            "低下状態無効": {"line": "1回", "times": 1, "n": 1},
            "スキルカード追加発動": {"line": "1回 1ターン", "times": 1, "turns": 1, "n": 1},
        }),
    )
    with pytest.raises(Failed, match="unresolved 低下状態無効"):
        asyncio.run(road.reconcile_drink(r, before, trial, [], hud, "特製ハツボシエキス"))

    # 3. If no status icons remain on a settled HUD (read_statuses returns None), expected 0 passes.
    monkeypatch.setattr(road, "read_statuses", AsyncMock(return_value=None))
    asyncio.run(road.reconcile_drink(r, before, trial, [], hud, "特製ハツボシエキス"))

    # 4. If a status diamond IS still visible on the HUD and read_statuses fails (returns None), must fail.
    frame_with_icon = np.zeros((960, 540, 3), dtype=np.uint8)
    cv2.fillConvexPoly(frame_with_icon, np.array([[31, 214], [51, 234], [31, 254], [11, 234]]), (255, 180, 2))
    r_with_icon = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        frame=AsyncMock(return_value=frame_with_icon),
    )
    with pytest.raises(Failed, match="unresolved 低下状態無効"):
        asyncio.run(road.reconcile_drink(r_with_icon, before, trial, [], hud, "特製ハツボシエキス"))


def test_lift_verdict_double_plus_customized_card():
    """Customized `++` lift titles match canonical `+` cards while rejecting wrong cards and base-vs-+ mismatches."""
    both = ["リズミカル", "リズミカル+", "眠気"]
    base_only = ["リズミカル", "眠気"]
    assert road.lift_verdict("リズミカル++", "リズミカル+", both) == "ok"
    assert road.lift_verdict("リズ三カル++", "リズミカル+", both) == "ok"
    assert road.lift_verdict("眠気", "リズミカル+", both) == "wrong"
    assert road.lift_verdict("リズミカル", "リズミカル+", both) == "unknown"
    assert road.lift_verdict("リズミカル++", "リズミカル", both) == "unknown"
    assert road.lift_verdict("リズミカル++", "リズミカル", base_only) == "unknown"


def test_recovered_lift_x_matches_double_plus_tooltip_and_strip(monkeypatch):
    """`recovered_lift_x` collapses `++` on both tooltip title and card strip without accepting base-vs-+ mismatches."""
    import numpy as np
    from gk.agent import battle_targets
    from gk.agent.scene import View

    frame = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189))
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (188, 724))
    monkeypatch.setattr(road, "selected_label", lambda *a, **kw: None)

    view = View.parse({
        "ts": 1.0,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "state": "secondary"},
            {"kind": "text", "box": [0.3685, 0.4635, 0.2667, 0.0312], "text": "リズミカル++", "score": 0.99},
            {"kind": "text", "box": [0.2593, 0.8604, 0.1741, 0.0219], "text": "リズミカル++", "score": 0.95},
        ],
    })
    hand = [("リズミカル+", 188.0), ("眠気", 350.0)]
    assert road.recovered_lift_x(frame, view, hand, "リズミカル+", None) == 188
    assert road.recovered_lift_x(frame, view, [("リズミカル", 188.0), ("眠気", 350.0)], "リズミカル", None) is None
    assert road.recovered_lift_x(frame, view, hand, "眠気", None) is None


def test_reconsider_exam_lift_dismisses_late_selected_hand(monkeypatch):
    """If a delayed tap lifts a card after the initial check, `reconsider_exam_lift` dismisses it once and recovers."""
    import asyncio
    import numpy as np
    from types import SimpleNamespace
    from gk.agent import battle_targets
    from gk.agent.actions import Failed

    frame = np.zeros((960, 540, 3), np.uint8)
    before = {
        "turns_left": 1, "hp": 5, "score": 158530, "genki": 13,
        "type": "vi", "mult": 1998, "skip": True, "select": False,
        "hand_partial": False, "hand": [("リズミカル+", 188.0), ("眠気", 350.0)], "frame": frame,
    }
    lifted_state = [False]
    deselects = 0
    obs_calls = 0

    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189) if lifted_state[0] else None)
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (188, 724) if lifted_state[0] else None)

    async def fake_observe(r, names, *, prior=None, **kw):
        nonlocal obs_calls
        obs_calls += 1
        if obs_calls == 1:
            lifted_state[0] = True
            raise Failed("battle observation unresolved without further input: incomplete or selected hand")
        return dict(before)

    async def fake_deselect(_r):
        nonlocal deselects
        deselects += 1
        lifted_state[0] = False

    monkeypatch.setattr(road, "observe_late_hud", fake_observe)
    monkeypatch.setattr(road, "_deselect_lift", fake_deselect)

    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=frame))
    outcome = asyncio.run(road.reconsider_exam_lift(r, ["リズミカル+", "眠気"], before, 188.0))
    assert outcome == "exclude"
    assert deselects == 1
    assert obs_calls == 2


def test_play_ranked_drink_allows_empty_hand_when_expected_empty(monkeypatch):
    """Drinking 初星スペシャル青汁 with an empty hand succeeds when expected_hand is empty,
    while non-empty expected_hand vs empty current hand still withholds as stale."""
    import asyncio
    import time
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np
    from gk.agent.scene import View

    frame = np.zeros((960, 540, 3), np.uint8)
    icons = [
        (0, "初星スペシャル青汁", (44, 900)),
        (1, "初星ホエイプロテイン", (110, 900)),
    ]
    hud_empty = dict(
        turns_left=12, hp=41, genki=4, score=200, type="vi",
        skip=True, select=False, hand=[], frame=frame,
    )

    async def fake_scene(*_a, **_kw):
        return View([], time.time())

    # 1. Expected empty hand + observed empty hand: drink succeeds on first attempt.
    m_empty = road.Mirror(
        ["止められない想い+", "星屑センセーション", "究極スマイル"],
        [20.0] * 12,
        41,
        road.load_cards(),
        drinks=["初星スペシャル青汁", "初星ホエイプロテイン"],
    )
    m_empty.sync_hand([])
    a = sim.drink_action(0)
    confirm = AsyncMock(return_value=True)
    reconcile = AsyncMock()
    reads_empty = AsyncMock(return_value=hud_empty)
    monkeypatch.setattr(road, "read_hud", reads_empty)
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "use_drink", confirm)
    monkeypatch.setattr(road, "reconcile_drink", reconcile)
    monkeypatch.setattr(road, "read_battle_drinks", lambda source, **kw: icons)
    monkeypatch.setattr(road, "drink_screen_coord", lambda drinks, slot, live_drinks=None: (slot, (44, 900)))
    monkeypatch.setattr(road, "complete_drink_bar", lambda *_: True)

    r_ok = SimpleNamespace(
        road_produce=True,
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        _scene=fake_scene,
    )
    assert asyncio.run(road.play_ranked_drink(r_ok, m_empty, a, {a: (1.0, 1)}, hud_empty, [], None)) is True
    assert reads_empty.await_count == 1
    assert confirm.await_count == 1
    assert reconcile.await_count == 1
    assert r_ok.road_drink_state == "confirmed"
    assert r_ok.road_drink_refusal is None

    # 2. Expected non-empty hand + observed empty hand: still retries 3x and withholds as stale.
    m_nonempty = road.Mirror(
        ["止められない想い+", "星屑センセーション", "究極スマイル"],
        [20.0] * 12,
        41,
        road.load_cards(),
        drinks=["初星スペシャル青汁", "初星ホエイプロテイン"],
    )
    m_nonempty.sync_hand(["止められない想い+"])
    hud_nonempty = {**hud_empty, "hand": [("止められない想い+", 271.0)]}
    confirm.reset_mock()
    reads_stale = AsyncMock(return_value=hud_empty)
    monkeypatch.setattr(road, "read_hud", reads_stale)
    r_stale = SimpleNamespace(
        road_produce=True,
        service=SimpleNamespace(cfg=SimpleNamespace(data=Path("."))),
        _scene=fake_scene,
    )
    assert asyncio.run(road.play_ranked_drink(r_stale, m_nonempty, a, {a: (1.0, 1)}, hud_nonempty, [], None)) is False
    assert reads_stale.await_count == 3
    assert r_stale.road_drink_stale is True
    assert r_stale.road_drink_refusal == "battle changed after search (['hand'])"
    confirm.assert_not_awaited()


def test_observed_buff_two_turn_impression_and_stack_drift_correction():
    """Run #5 W14 T4-T5 regression: consistent two-turn stack drift realigns mirror; single OCR glitches are ignored."""
    from types import SimpleNamespace
    from gk.exam import traces

    # 1. Exact Run #5 W14 T4-T5 scenario: impression live=15/sim=20 on T4, live=18/sim=23 on T5.
    pending: dict = {}
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"line": "15ターン", "n": 15}, pending=pending) is None
    # Duplicate read on the same turn must NOT confirm drift.
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"line": "15ターン", "n": 15}, pending=pending) is None
    # Next consecutive turn with consistent -5 delta confirms and realigns.
    assert traces.observed_buff(SimpleNamespace(turn=5, impression=23), "impression", {"line": "18ターン", "n": 18}, pending=pending) == 18

    # 2. Single-turn OCR glitch is rejected and cleared once the next turn agrees.
    pending.clear()
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"n": 12}, pending=pending) is None
    assert traces.observed_buff(SimpleNamespace(turn=5, impression=20), "impression", {"n": 20}, pending=pending) == 20
    assert traces.observed_buff(SimpleNamespace(turn=6, impression=20), "impression", {"n": 12}, pending=pending) is None

    # 3. Two consecutive turns with inconsistent errors are both rejected.
    pending.clear()
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"n": 15}, pending=pending) is None
    assert traces.observed_buff(SimpleNamespace(turn=5, impression=23), "impression", {"n": 10}, pending=pending) is None

    # 4. Upward consistent drift (live > sim) also realigns on the second consecutive turn.
    pending.clear()
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"n": 25}, pending=pending) is None
    assert traces.observed_buff(SimpleNamespace(turn=5, impression=23), "impression", {"n": 28}, pending=pending) == 28

    # 5. Never clears a stack buff to 0 via two-turn drift.
    pending.clear()
    assert traces.observed_buff(SimpleNamespace(turn=4, impression=20), "impression", {"n": 0}, pending=pending) is None
    assert traces.observed_buff(SimpleNamespace(turn=5, impression=20), "impression", {"n": 0}, pending=pending) is None

    # 6. Same two-turn drift protection applies to motivation and focus via Mirror.sync_status.
    m = road.Mirror(["私がスター"], [10.0] * 10, 30, road.load_cards())
    m.s.turn, m.s.impression, m.s.motivation, m.s.focus = 4, 20, 14, 18
    m.sync_status({"好印象": {"n": 15}, "やる気": {"n": 10}, "集中": {"n": 13}}, 30, 0)
    assert (m.s.impression, m.s.motivation, m.s.focus) == (20, 14, 18)

    m.s.turn, m.s.impression, m.s.motivation, m.s.focus = 5, 23, 16, 20
    m.sync_status({"好印象": {"n": 18}, "やる気": {"n": 12}, "集中": {"n": 15}}, 30, 0)
    assert (m.s.impression, m.s.motivation, m.s.focus) == (18, 12, 15)


def test_detect_dimmed_hand_and_apply_no_active_guard():
    """Run #8 W16 T8 regression: visually dimmed active cards in a crowded 5-card hand are detected
    and synced into `no_active` + `refused` even on cold mid-battle resume without T1-T7 history."""
    import numpy as np
    from gk.exam import sim

    frame = np.full((960, 540, 3), 240, dtype=np.uint8)
    hand_box = (0, 818, 540, 42)
    # Draw 5 cards with dark vertical borders, 3 dimmed (slots 0, 1, 3) and 2 bright (slots 2, 4).
    spans = [(15, 105), (109, 196), (200, 290), (294, 376), (382, 524)]
    dim_flags = [True, True, False, True, False]
    body_y0, body_y1 = 818 - 84, 818 + 38
    strip_y0, strip_y1 = 818 + 18, 818 + 39
    for (x0, x1), is_dim in zip(spans, dim_flags):
        # Vertical borders
        frame[body_y0:body_y1, x0 - 2:x0 + 2] = 30
        frame[body_y0:body_y1, x1 - 2:x1 + 2] = 30
        # Card body (textured so std > 10 and mean > 40)
        frame[body_y0:strip_y0, x0 + 2:x1 - 2] = 110 if is_dim else 220
        frame[body_y0 + 10:body_y0 + 30, x0 + 10:x1 - 10] = 60 if is_dim else 150
        # Label strip background + dark text strokes
        frame[strip_y0:strip_y1, x0 + 2:x1 - 2] = 125 if is_dim else 245
        frame[strip_y0 + 6:strip_y0 + 14, x0 + 8:x1 - 8] = 30 if is_dim else 40

    hand = [
        ("シュプレヒコール+", 65.0),
        ("立ち位置チェック+", 167.0),
        ("意地+", 269.0),
        ("準備運動+", 371.0),
        ("スポットライト+", 473.0),
    ]
    dimmed = road.detect_dimmed_hand(frame, hand, hand_box)
    assert dimmed == [True, True, False, True, False]

    cards = road.load_cards()
    deck = [n for n, _ in hand] + ["深呼吸+"] * 5
    m = road.Mirror(deck, [1.0] * 8, 30, cards)
    m.s.focus = 7
    m.s.good = 13
    inst = m.sync_hand([n for n, _ in hand])
    refused: dict[str, str] = {}
    bans, newly_refused = road.apply_dimmed_hand_guards(m, hand, inst, dimmed, refused)
    assert bans == ["no_active"]
    assert m.s.tbuff.get("no_active") == 1
    assert newly_refused == []  # no_active already renders all 3 active cards unplayable in sim
    assert not sim.playable(m.s, inst[0])  # シュプレヒコール+
    assert not sim.playable(m.s, inst[1])  # 立ち位置チェック+
    assert sim.playable(m.s, inst[2])      # 意地+
    assert not sim.playable(m.s, inst[3])  # 準備運動+
    assert sim.playable(m.s, inst[4])      # スポットライト+

    # Single conditional dimmed active card (e.g. 無自覚チャーム+ with unmet 好調 condition)
    # must NOT falsely infer no_active, while still excluding that card via `refused`.
    m2 = road.Mirror(["トークタイム+", "無自覚チャーム+"] + ["深呼吸+"] * 6, [1.0] * 8, 30, cards)
    m2.s.good = 10  # sim thinks 無自覚チャーム+ is playable, live screen dims it
    inst2 = m2.sync_hand(["トークタイム+", "無自覚チャーム+"])
    refused2: dict[str, str] = {}
    bans2, newly_refused2 = road.apply_dimmed_hand_guards(
        m2, [("トークタイム+", 188.0), ("無自覚チャーム+", 350.0)], inst2, [False, True], refused2
    )
    assert bans2 == []
    assert not m2.s.tbuff.get("no_active")
    assert newly_refused2 == ["無自覚チャーム+"]
    assert refused2["無自覚チャーム+"] == "dimmed in hand"


def test_card_motion_drag_confirmation_uses_deck_names(monkeypatch):
    """Run #8 W16 T8 regression: `_card_motion` must pass the battle deck `names` (not full `CATALOGUE`)
    to `read_hud` so clipped 5-card OCR (`立ち位置チ`) confirms `立ち位置チェック+` instead of matching
    unupgraded `立ち位置チェック` and raising `drag target not confirmed in current hand`."""
    import asyncio
    from types import SimpleNamespace
    import numpy as np
    seen_names: list[list[str]] = []
    fake_frame = np.zeros((960, 540, 3), dtype=np.uint8)

    async def fake_read_hud(r, names):
        seen_names.append(list(names))
        matched = "立ち位置チェック+" if "立ち位置チェック+" in names and "立ち位置チェック" not in names else "立ち位置チェック"
        return {
            "skip": True,
            "select": False,
            "hand": [(matched, 167.7)],
            "frame": fake_frame,
        }

    monkeypatch.setattr(road, "read_hud", fake_read_hud)
    monkeypatch.setattr(road.battle_targets, "card_row", lambda f: (700, 860))
    monkeypatch.setattr(road.battle_targets, "tooltip", lambda f: None)
    monkeypatch.setattr(road.battle_targets, "dial", lambda f: (200, 30, 120, 120))

    deck = ["シュプレヒコール+", "立ち位置チェック+", "意地+", "準備運動+", "スポットライト+"]
    y0, y1 = asyncio.run(road._card_motion(SimpleNamespace(), 167.7, drag_name="立ち位置チェック+", names=deck))
    assert seen_names == [deck]
    assert y0 == 780.0 and y1 < y0


def test_five_card_hand_clipped_dimmed_slot_and_merged_labels(monkeypatch):
    """Run #9 W16 Vi.レッスン T3 regression: a crowded 5-card hand with a dimmed 4th card
    (`立ち位置チェック+`) whose right-occluded label OCRs as `立ち位置千` and merges with card 5
    in the whole-hand pass must resolve all 5 slots via per-slot OCR with `exact_slots=True`
    and mark slot 3 dimmed."""
    import asyncio
    from types import SimpleNamespace
    import cv2
    import numpy as np
    from gk.agent.lesson_hud import lesson_boxes

    frame = np.zeros((960, 540, 3), np.uint8)
    # Draw lesson dial + green heart so `lesson_boxes` detects the real HUD layout.
    cv2.circle(frame, (270, 96), 67, (255, 255, 255), -1)
    cv2.ellipse(frame, (270, 96), (61, 61), 0, -80, 260, (40, 40, 40), 2)
    cv2.ellipse(frame, (416, 141), (11, 9), 0, 0, 360, (0, 255, 40), -1)
    regions = lesson_boxes(frame)
    assert regions and "hand" in regions
    _, hy, _, hh = regions["hand"][:4]

    # Draw 5 adjacent cards: slots 0..3 overlapping (85-96 px), slot 4 unoccluded (147 px),
    # with slot 3 (`立ち位置チェック+`) visually dimmed.
    edges = [14, 106, 198, 294, 379, 526]
    dim_flags = [False, False, False, True, False]
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = hy + round(0.9 * hh)
    strip_y0 = hy + round(0.43 * hh)
    strip_y1 = hy + round(0.94 * hh)
    for (x0, x1), is_dim in zip(zip(edges, edges[1:]), dim_flags):
        frame[body_y0:strip_y0, x0 + 2:x1 - 1] = 110 if is_dim else 225
        frame[body_y0 + 14:body_y0 + 54, x0 + 12:x1 - 12] = 65 if is_dim else 155
        frame[strip_y0:strip_y1, x0 + 2:x1 - 1] = 125 if is_dim else 245
        frame[strip_y0 + 8:strip_y0 + 18, x0 + 8:x1 - 8] = 30 if is_dim else 40
    for edge in edges:
        frame[body_y0:body_y1, edge - 1:edge + 1] = 30

    detected_slots = road.card_slots(frame, regions["hand"])
    assert len(detected_slots) == 5

    # Also verify exam-height `hand_box` (hh=42) retains full-width 5th card (147 px > 2.5*42).
    exam_hand_box = (0, strip_y0 - 18, 540, 42)
    assert len(road.card_slots(frame, exam_hand_box)) == 5

    deck = ["楽観的", "成就", "祝福+", "立ち位置チェック+", "鳴り止まない拍手+", "ステップの基本+"]
    title_y = hy + round(0.45 * hh)
    slot_texts = ["楽観的", "成就", "祝福+", "立ち位置千", "鳴り止まない拍手+"]

    async def fake_ocr_regions(r, f, regs):
        if "hand" in regs:
            return {
                "turn": [{"text": "6", "box": regs["turn"][:4]}],
                "hp": [{"text": "36", "box": regs["hp"][:4]}],
                "genki": [{"text": "32", "box": regs["genki"][:4]}],
                "meter": [{"text": "455", "box": regs["meter"][:4]}],
                "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
                "icon": [],
                "before": [],
                "cleared": [],
                "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
                "hand": [
                    {"text": "楽観的", "box": (60.0, float(title_y), 44.0, 20.0)},
                    {"text": "成就", "box": (160.0, float(title_y), 34.0, 20.0)},
                    {"text": "祝福+", "box": (247.0, float(title_y), 45.0, 22.0)},
                    {"text": "立ち位置チ工鳴りまない拍手+", "box": (290.0, float(title_y), 234.0, 24.0)},
                ],
            }
        out = {}
        for i, txt in enumerate(slot_texts):
            key = f"slot{i}"
            if key in regs:
                sx, sy, sw, sh = regs[key][:4]
                out[key] = [{"text": txt, "box": (float(sx + 2), float(title_y), float(sw - 4), 20.0)}]
        return out

    def fail_reader(*args, **kwargs):
        raise AssertionError("full-frame OCR fallback should not run when per-slot OCR resolves all 5 cards")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 455, "perfect_score": 455},
        service=SimpleNamespace(reader=fail_reader),
    )
    hud = asyncio.run(road.read_hud(r, deck))
    assert hud["exact_slots"] is True
    assert [n for n, _ in hud["hand"]] == ["楽観的", "成就", "祝福+", "立ち位置チェック+", "鳴り止まない拍手+"]
    assert road.detect_dimmed_hand(frame, hud["hand"], regions["hand"]) == [False, False, False, True, False]

    # Ambiguity guard: if both `立ち位置チェック` and `立ち位置チェック+` are in deck,
    # a right-clipped prefix `立ち位置千` must NOT guess between them.
    ambiguous_deck = [*deck, "立ち位置チェック"]
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], ambiguous_deck)) == ([], [])

    # Startup `wait_ready(r, catalogue)` passes the full catalogue (which contains both
    # `立ち位置チェック` and `立ち位置チェック+`). When `r.road_tracked_deck` is set from
    # `battle_spec["deck"]`, per-slot disambiguation must narrow against the tracked deck
    # so mid-battle resume settles cleanly with `exact_slots=True`.
    full_catalogue = sorted(set(ambiguous_deck) | {"基本", "アピール", "アイドル宣言"})
    monkeypatch.setattr(road, "CATALOGUE", list(full_catalogue))
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], full_catalogue)) == ([], [])
    r.road_tracked_deck = list(deck)
    hud_startup = asyncio.run(road.read_hud(r, full_catalogue))
    assert hud_startup["exact_slots"] is True
    assert not hud_startup.get("evidence_obstructed")
    assert [n for n, _ in hud_startup["hand"]] == ["楽観的", "成就", "祝福+", "立ち位置チェック+", "鳴り止まない拍手+"]
    # Explicit verified deck still enforces the ambiguity guard even if `road_tracked_deck` is set.
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], ambiguous_deck)) == ([], [])


def test_five_card_hand_slot_ocr_generated_clipped_card_and_fail_closed(monkeypatch):
    """Wave 58M regression: 5-card overlapping hand after drink-generated cards (Run #17 W14 T1)
    resolves right-clipped deck and unique generated cards with exact_slots=True while failing
    closed on ambiguous, too-short, unoccluded-clipped, or selected hands."""
    import asyncio
    from types import SimpleNamespace
    import numpy as np

    frame = np.full((960, 540, 3), 210, dtype=np.uint8)
    regions = {
        "turn": (15, 22, 120, 70),
        "hp": (428, 128, 44, 30),
        "genki": (472, 128, 36, 30),
        "meter": (218, 66, 104, 58),
        "goal": (222, 46, 96, 24),
        "icon": (245, 26, 48, 24),
        "before": (218, 66, 104, 58),
        "cleared": (222, 46, 96, 24),
        "skip": (468, 558, 60, 56),
        "hand": (0, 796, 540, 66),
    }
    monkeypatch.setattr(road, "lesson_boxes", lambda _f: dict(regions))
    monkeypatch.setattr(road, "lesson_meter", lambda _f, _r, v: v)
    monkeypatch.setattr(road, "lesson_turn", lambda _f, _r, v: v)

    hx, hy, hw, hh = regions["hand"]
    edges = [14, 106, 202, 294, 384, 526]
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = hy + round(0.9 * hh)
    strip_y0 = hy + round(0.43 * hh)
    strip_y1 = hy + round(0.94 * hh)
    for x0, x1 in zip(edges, edges[1:]):
        frame[body_y0:strip_y0, x0 + 2:x1 - 1] = 220
        frame[body_y0 + 14:body_y0 + 54, x0 + 12:x1 - 12] = 140
        frame[strip_y0:strip_y1, x0 + 2:x1 - 1] = 245
        frame[strip_y0 + 8:strip_y0 + 18, x0 + 8:x1 - 8] = 40
    for edge in edges:
        frame[body_y0:body_y1, edge - 1:edge + 1] = 30

    deck = ["静かな意志", "ステージングの基本", "ステップの基本+", "鳴り止まない拍手"]
    catalogue = sorted(set(deck) | {
        "静かな意志+", "ステージングの基本+", "バズワード", "バズワード+",
        "叶えたい夢", "叶えたい夢+", "アピール", "アピールの基本",
    })
    monkeypatch.setattr(road, "CATALOGUE", list(catalogue))

    title_y = hy + round(0.45 * hh)
    slot_texts = ["静かな意", "静かな意", "ステージンク", "バズワー", "叶えたい夢+"]
    seen_slot_y0s: list[int] = []

    async def fake_ocr_regions(_r, _f, regs):
        if "hand" in regs:
            return {
                "turn": [{"text": "8", "box": regs["turn"][:4]}],
                "hp": [{"text": "45", "box": regs["hp"][:4]}],
                "genki": [],
                "meter": [{"text": "245", "box": regs["meter"][:4]}],
                "goal": [{"text": "CLEARまで", "box": regs["goal"][:4]}],
                "icon": [],
                "before": [],
                "cleared": [],
                "skip": [{"text": "SKIP", "box": regs["skip"][:4]}],
                "hand": [
                    {"text": "静かな意", "box": (45.0, float(title_y), 64.0, 20.0)},
                    {"text": "静かな意ステーング", "box": (136.0, float(title_y), 160.0, 22.0)},
                    {"text": "バズワー", "box": (313.0, float(title_y), 71.0, 24.0)},
                    {"text": "叶えたい夢+", "box": (409.0, float(title_y), 90.0, 20.0)},
                ],
            }
        out = {}
        for i, txt in enumerate(slot_texts):
            key = f"slot{i}"
            if key in regs:
                sx, sy, sw, sh = regs[key][:4]
                seen_slot_y0s.append(int(sy))
                out[key] = [{"text": txt, "box": (float(sx + 2), float(title_y), float(sw - 4), 20.0)}]
        return out

    def fail_reader(*_args, **_kwargs):
        raise AssertionError("full-frame OCR fallback should not run when per-slot OCR resolves all 5 cards")

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    monkeypatch.setattr(road.battle_targets, "selected_card", lambda *a: None)
    r = SimpleNamespace(
        frame=lambda: asyncio.sleep(0, result=frame),
        road_lesson={"turns": 8, "clear_score": 245, "perfect_score": 470},
        road_tracked_deck=list(deck),
        service=SimpleNamespace(reader=fail_reader),
    )

    # 1. Starting deck without generated バズワード: resolves via unique catalogue base name.
    hud = asyncio.run(road.read_hud(r, deck))
    assert hud["exact_slots"] is True
    assert [n for n, _ in hud["hand"]] == ["静かな意志", "静かな意志", "ステージングの基本", "バズワード", "叶えたい夢+"]
    assert seen_slot_y0s and all(y0 >= hy + round(0.42 * hh) for y0 in seen_slot_y0s)

    # 2. 3-char exact folded prefix (`バズワ`) with tracked `バズワード+` preserves `+` upgrade.
    slot_texts[3] = "バズワ"
    r.road_tracked_deck = [*deck, "バズワード+"]
    hud_plus = asyncio.run(road.read_hud(r, [*deck, "バズワード+"]))
    assert hud_plus["exact_slots"] is True
    assert [n for n, _ in hud_plus["hand"]] == ["静かな意志", "静かな意志", "ステージングの基本", "バズワード+", "叶えたい夢+"]

    # 3. Startup `CATALOGUE` with `road_tracked_deck` also resolves cleanly.
    hud_cat = asyncio.run(road.read_hud(r, catalogue))
    assert hud_cat["exact_slots"] is True
    assert [n for n, _ in hud_cat["hand"]] == ["静かな意志", "静かな意志", "ステージングの基本", "バズワード+", "叶えたい夢+"]

    # 4. Fail-closed negative cases:
    # (a) Ambiguous deck with both `静かな意志` and `静かな意志+` must refuse to guess.
    ambiguous_deck = [*deck, "静かな意志+", "バズワード+"]
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], ambiguous_deck)) == ([], [])

    # (b) Ambiguous 3-char catalogue prefix (`アピー` -> `アピール` & `アピールの基本`) fails closed.
    slot_texts[3] = "アピー"
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])

    # (c) Too-short 2-char prefix or non-exact 3-char typo fails closed.
    slot_texts[3] = "バズ"
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])
    slot_texts[3] = "バズア"
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])

    # (d) Selected/lifted card (`SELEC`) fails closed.
    slot_texts[3] = "SELECT"
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])

    # (e) Unoccluded rightmost slot with clipped text fails closed.
    slot_texts[3] = "バズワー"
    slot_texts[4] = "叶えたい"
    assert asyncio.run(road._read_hand_slots(r, frame, regions["hand"], deck)) == ([], [])


def test_multiplier_sanity_repairs_setup_and_adopts_sane_hud_over_impossible_stored():
    """Run #13 W18 Final regression: `vi=98.84` (9884% from stray leading '9' on 884%) must be
    repaired at battle setup and unconditionally overwritten by sane HUD `vi=8.84` if ever stored,
    while normal small HUD jitter or an absurd HUD `98.84` when stored is `8.84` keeps `8.84`."""
    # 1. Battle setup sanitization with master `battle_spec["mults"]` (Run #13 W18 Final shape).
    cleaned, notes = road.sanitize_setup_mults(
        {"vo": 8.33, "da": 10.97, "vi": 98.84},
        {"vo": 8.27, "da": 10.94, "vi": 8.82},
    )
    assert cleaned == {"vo": 8.33, "da": 10.97, "vi": 8.84}
    assert any("vi ×98.84 repaired to ×8.84" in n for n in notes)

    # 2. Battle setup sanitization without `battle_spec` (Road stage shape) repairs stray leading digit.
    cleaned_road, _ = road.sanitize_setup_mults({"vo": 18.4, "da": 3.44, "vi": 98.65})
    assert cleaned_road == {"vo": 18.4, "da": 3.44, "vi": 8.65}

    # 3. High legitimate Road Stage 26 multiplier (46.98) stays untouched.
    cleaned_s26, notes_s26 = road.sanitize_setup_mults({"vo": 19.18, "da": 7.77, "vi": 46.98})
    assert cleaned_s26 == {"vo": 19.18, "da": 7.77, "vi": 46.98} and not notes_s26

    # 4. Irreparable setup multiplier falls back to spec when available, else drops.
    cleaned_spec, _ = road.sanitize_setup_mults({"vi": 999.0}, {"vi": 8.82})
    assert cleaned_spec == {"vi": 8.82}
    cleaned_drop, _ = road.sanitize_setup_mults({"vo": 8.33, "vi": 999.0})
    assert cleaned_drop == {"vo": 8.33}

    # 5. Live HUD reconcile: stored impossible `98.84` or `<= 0` adopts sane HUD `8.84`.
    adopted, warn = road.reconcile_hud_mult(8.84, 98.84, "vi")
    assert adopted == 8.84 and warn is not None and "replaced impossible" in warn
    adopted_zero, warn_zero = road.reconcile_hud_mult(8.84, 0.0, "vi")
    assert adopted_zero == 8.84 and warn_zero is not None

    # 6. Live HUD reconcile: absurd HUD `98.84` or stray leading-digit `18.84` keeps stored `8.84`.
    adopted_absurd, warn_absurd = road.reconcile_hud_mult(98.84, 8.84, "vi")
    assert adopted_absurd is None and warn_absurd is not None and "kept" in warn_absurd
    adopted_far, warn_far = road.reconcile_hud_mult(18.84, 8.84, "vi")
    assert adopted_far is None and warn_far is not None and "kept" in warn_far

    # 7. Normal small HUD jitter / exact match stays accepted without warning.
    assert road.reconcile_hud_mult(8.84, 8.84, "vi") == (8.84, None)
    assert road.reconcile_hud_mult(8.85, 8.84, "vi") == (8.85, None)


def test_inventory_title_accepts_truncated_prefix_only_when_corroborated():
    """Run #13 W18 Attempt 2 regression: truncated/garbled top-left title (`所持スキルカ`,
    `所持スキルカ 人"`, `所持Pアイテ`, `所持Pアイテ ム"`) must match `scroll_anchor` and
    `card_panel` when corroborated by the `スキルカード(26)` + `Pアイテム` tab row and `閉じる`
    button, and fail closed when corroborating modal chrome is absent or displaced."""
    from gk.agent import pile_scan
    from gk.agent.actions import Failed
    from gk.agent.scene import El, View

    def make_modal(title_text: str, *, with_card_tab=True, with_item_tab=True, with_close=True,
                   title_y=0.0219, with_dialog=False) -> View:
        els = [El("button", (0.0, title_y, 0.3944, 0.0437), title_text, state="secondary")]
        if with_card_tab:
            els.append(El("button", (0.037, 0.7885, 0.4889, 0.0583), "スキルカード(26)", state="secondary"))
        if with_item_tab:
            els.append(El("button", (0.5259, 0.7885, 0.437, 0.0583), "Pアイテム", state="secondary"))
        if with_close:
            els.append(El("button", (0.3222, 0.875, 0.3556, 0.0625), "閉じる", state="secondary"))
        if with_dialog:
            els.append(El("dialog", (0.1, 0.4, 0.8, 0.1), "確認"))
        return View(elements=els, ts=10.0)

    for title_text in ("所持スキルカ", '所持スキルカ 人"', "所持スキル", '□ 所持スキルカ 人"'):
        v = make_modal(title_text)
        assert pile_scan.card_panel(v) is True, title_text
        anchor = pile_scan.scroll_anchor(v, (540, 960))
        assert 250 <= anchor[0] <= 310 and 380 <= anchor[1] <= 440, (title_text, anchor)

    for item_title in ("所持Pアイテ", '所持Pアイテ ム"'):
        v = make_modal(item_title)
        anchor = pile_scan.scroll_anchor(v, (540, 960))
        assert 250 <= anchor[0] <= 310 and 380 <= anchor[1] <= 440, (item_title, anchor)

    # Without corroborating tabs, `閉じる`, top-band placement, or clean non-dialog state,
    # garbled truncated titles must fail closed.
    for bad_view in (
        make_modal('所持スキルカ 人"', with_card_tab=False),
        make_modal('所持スキルカ 人"', with_item_tab=False),
        make_modal('所持スキルカ 人"', with_close=False),
        make_modal('所持スキルカ 人"', title_y=0.35),
        make_modal('所持スキルカ 人"', with_dialog=True),
        make_modal('所持Pアイテ ム"', with_close=False),
    ):
        assert pile_scan.card_panel(bad_view) is False
        with pytest.raises(Failed, match="could not locate the inventory title and tab row"):
            pile_scan.scroll_anchor(bad_view, (540, 960))


def test_landed_skip_requires_hud_confirmation_after_transient_skip_flicker(monkeypatch):
    """Wave 58G (Run #17 W4 T6): for `is_skip=True`, a transient local SKIP disappearance (camera cut)
    must NOT mark SKIP landed when `read_hud` still shows SKIP on the same turn; it must return False
    so the attempt loop retries `tap_battle_skip`."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    f_gone = np.zeros((960, 540, 3), np.uint8)
    f_back = np.full((960, 540, 3), 255, np.uint8)
    sig = (["眠気", "なりきりデビル+", "視線の基本"], 3)

    # 1. Negative (swallowed SKIP + transient pixel flicker): local SKIP disappears briefly, but
    #    read_hud still shows skip=True, turns_left=3, same hand -> _landed must return False.
    now = [100.0]
    monkeypatch.setattr(road.time, "time", lambda: now[0])

    async def fake_nap(r, s):
        now[0] += max(s, 1.5)

    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "skip_changes", lambda *a, **kw: asyncio.sleep(0, result=True))
    monkeypatch.setattr(road, "_skip_visible", lambda r, f: f is f_back)

    async def fake_hud_still_t6(r, names):
        return {
            "turns_left": 3,
            "hand": [("眠気", 100.0), ("なりきりデビル+", 270.0), ("視線の基本", 440.0)],
            "skip": True,
            "select": False,
            "frame": f_back,
        }

    monkeypatch.setattr(road, "read_hud", fake_hud_still_t6)
    r_swallowed = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f_gone), _skip_local_trusted=True)
    assert asyncio.run(road._landed(r_swallowed, ["眠気", "なりきりデビル+", "視線の基本"], sig, is_skip=True)) is False

    # 2. Positive (modal opened / turn ended): read_hud confirms skip=False -> returns True.
    now[0] = 100.0

    async def fake_hud_modal(r, names):
        return {"turns_left": 3, "hand": [], "skip": False, "select": False, "frame": f_gone}

    monkeypatch.setattr(road, "read_hud", fake_hud_modal)
    assert asyncio.run(road._landed(r_swallowed, ["眠気", "なりきりデビル+", "視線の基本"], sig, is_skip=True)) is True

    # 3. Positive (turn already decremented): read_hud shows turns_left=2 < 3 -> returns True.
    now[0] = 100.0

    async def fake_hud_next_turn(r, names):
        return {"turns_left": 2, "hand": [("視線の基本", 270.0)], "skip": True, "select": False, "frame": f_back}

    monkeypatch.setattr(road, "read_hud", fake_hud_next_turn)
    assert asyncio.run(road._landed(r_swallowed, ["眠気", "なりきりデビル+", "視線の基本"], sig, is_skip=True)) is True


def test_skip_swallowed_predicate_positive_and_fail_closed():
    """Wave 58G: `_skip_swallowed` matches only when SKIP is still visible on an unpartial identical
    hand with unchanged score/HP/genki, and fails closed on any state change or partial read."""
    from types import SimpleNamespace

    pre = SimpleNamespace(score=143.0, stamina=32, genki=0)
    before = ["眠気", "なりきりデビル+", "視線の基本"]
    same_hud = {
        "skip": True,
        "hand_partial": False,
        "hand": [("眠気", 100.0), ("なりきりデビル+", 270.0), ("視線の基本", 440.0)],
        "score": 143,
        "hp": 32,
        "genki": 0,
    }

    assert road._skip_swallowed(("SKIP", before), same_hud, pre) is True
    # Fail-closed negatives:
    assert road._skip_swallowed(("視線の基本", before), same_hud, pre) is False
    assert road._skip_swallowed(None, same_hud, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "skip": False}, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "hand_partial": True}, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "hp": 34}, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "score": 160}, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "genki": 5}, pre) is False
    assert road._skip_swallowed(("SKIP", before), {**same_hud, "hand": same_hud["hand"][:2]}, pre) is False


def test_play_battle_lesson_swallowed_skip_recovers_and_bounds_retries(tmp_path, monkeypatch):
    """Wave 58G (Run #17 W4 T6): when a lesson SKIP does not register (turns_left=3 unchanged with
    identical hand/HP/score/genki and SKIP visible), `play_battle` rolls back the mirror and retries
    cleanly; if SKIP keeps failing past MAX_SKIP_SWALLOWS (or if HUD changed), it fails closed."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from gk.agent.actions import Failed
    from gk.exam import search, sim

    deck = ["視線の基本", "視線の基本", "視線の基本", "眠気", "眠気", "眠気"]
    (tmp_path / "zukan").mkdir(exist_ok=True)
    (tmp_path / "zukan" / "zukan.json").write_text('{"kinds": {"item": [], "card": [], "drink": []}}')

    def make_run():
        steps = []
        r = SimpleNamespace(
            args={"fast": "1", "script": "SKIP*"},
            road_produce=True,
            road_lesson={"turns": 8, "clear_score": 85, "perfect_score": 250, "max_stamina": 45, "turn_type": "da"},
            road_trace=None,
            road_deck_read=None,
            road_drinks=[],
            road_items=[],
            service=SimpleNamespace(
                cfg=SimpleNamespace(data=tmp_path, logs=tmp_path),
                send=lambda *a, **kw: asyncio.sleep(0),
            ),
            tapped_at=0.0,
            steps=steps,
        )
        async def _step(msg, level="info"):
            steps.append((level, msg))
        async def _frame():
            return np.zeros((960, 540, 3), np.uint8)
        async def _scene(*a, **kw):
            from gk.agent.scene import View
            return View([], 0.0)
        r.step = _step
        r.frame = _frame
        r._scene = _scene
        return r

    def hud(turns_left, hp=32, score=143, hand=None):
        h = hand if hand is not None else [("眠気", 100.0), ("視線の基本", 270.0), ("視線の基本", 440.0)]
        return {
            "turns_left": turns_left,
            "lesson_dial": True,
            "hp": hp,
            "genki": 0,
            "score": score,
            "rivals": [],
            "type": "da",
            "mult": 1.0,
            "skip": True,
            "select": False,
            "hand": h,
            "hand_count": len(h),
            "hand_partial": False,
            "frame": np.zeros((960, 540, 3), np.uint8),
        }

    def run_scenario(wait_seq):
        skip_taps = []

        fake_wait_ready = scripted_wait_ready(wait_seq)

        async def fake_read_piles(r, names, item_names=()):
            return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [],
                    "counts": {"手札": 3, "山札": 3, "捨札": 0, "除外": 0}, "texts": {}, "items": {}}

        async def fake_read_statuses(r):
            return None

        async def fake_tap_skip(r):
            skip_taps.append(True)

        async def fake_landed(r, names, sig):
            return True

        async def fake_skip_changes(r, limit, shown):
            return True

        async def fake_nap(r, s):
            pass

        monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
        monkeypatch.setattr(road, "read_piles", fake_read_piles)
        monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
        monkeypatch.setattr(road, "tap_battle_skip", fake_tap_skip)
        monkeypatch.setattr(road, "landed", fake_landed)
        monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
        monkeypatch.setattr(road, "nap", fake_nap)
        monkeypatch.setattr(road, "save_battle_state", lambda *a, **kw: None)
        monkeypatch.setattr(road, "trace", lambda *a, **kw: None)
        monkeypatch.setattr(search, "evaluate", lambda s, budget, **kw: search.Stats({sim.REST: (s.score, 10)}, samples={sim.REST: [s.score] * 10}))

        r = make_run()
        spec = {
            "kind": "lesson",
            "deck": list(deck),
            "stamina": 32,
            "max_stamina": 45,
            "turns": 8,
            "turn_type": "da",
            "clear_score": 85,
            "perfect_score": 250,
            "items": [],
        }
        asyncio.run(road.play_battle(r, 0.05, is_lesson=True, clear_score=85, perfect_score=250, battle_spec=spec))
        return r, skip_taps

    # 1. Positive: first SKIP swallowed (two settled reads stay at turns_left=3 with identical HUD),
    #    mirror rolls back and retries SKIP -> second SKIP advances to turns_left=2 -> lesson ends cleanly.
    r_ok, taps_ok = run_scenario([
        hud(3),  # opening before read_piles
        hud(3),  # loop iter 1 T6 -> taps SKIP #1
        hud(3),  # post-SKIP #1 read 1 (swallowed)
        hud(3),  # post-SKIP #1 re-read `again` (still swallowed -> rollback & retry -> taps SKIP #2)
        hud(2, hp=34),  # post-SKIP #2 read (turn advanced!)
        None,    # post-status confirm -> battle over
    ])
    assert len(taps_ok) == 2
    assert any("rolling back mirror and retrying (1/2)" in msg for _, msg in r_ok.steps)

    # 2. Fail-closed negative: SKIP stays swallowed past MAX_SKIP_SWALLOWS (2) -> raises Failed.
    with pytest.raises(Failed, match="lesson counter stayed at 3 after turn end"):
        run_scenario([
            hud(3),  # opening
            hud(3),  # loop iter 1
            hud(3), hud(3),  # swallow 1 -> retry
            hud(3), hud(3),  # swallow 2 -> retry
            hud(3), hud(3),  # swallow 3 -> exceeds MAX_SKIP_SWALLOWS -> fail closed!
        ])

    # 3. Fail-closed negative: HP changed (32 -> 34) while turns_left stayed at 3 -> NOT a swallowed SKIP -> raises Failed immediately.
    with pytest.raises(Failed, match="lesson counter stayed at 3 after turn end"):
        run_scenario([
            hud(3, hp=32),  # opening
            hud(3, hp=32),  # loop iter 1
            hud(3, hp=34),
            hud(3, hp=34),
        ])


def test_five_card_exam_hand_slot_ocr_disambiguates_plus_pair_by_score_and_fails_closed(monkeypatch):
    """Wave 58T regression: 5-card overlapping exam hand containing both `X` and `X+` (Run #18 W18 T12)
    disambiguates the occluded active `X`/`X+` pair using live on-card predicted scores when the tracked
    deck has exactly one copy of each, while failing closed on equal/missing/non-digit scores, single-slot
    ambiguity, multi-copy decks, and non-score-dominant (e.g. mental) pairs."""
    import asyncio
    from types import SimpleNamespace
    import numpy as np

    frame = np.full((960, 540, 3), 210, dtype=np.uint8)
    hand_box = (0, 818, 540, 42)
    hx, hy, hw, hh = hand_box
    edges = [14, 106, 198, 290, 384, 526]
    body_y0 = max(0, hy - round(2.0 * hh))
    body_y1 = hy + round(0.9 * hh)
    for x0, x1 in zip(edges, edges[1:]):
        frame[body_y0:body_y1, x0 + 2:x1 - 1] = 220
        frame[body_y0 + 10:body_y0 + 50, x0 + 10:x1 - 10] = 140
    for edge in edges:
        frame[body_y0:body_y1, edge - 1:edge + 1] = 30

    deck = [
        "オトメゴコロ+",
        "ラブリーウインク",
        "ラブリーウインク+",
        "パステル気分+",
        "幸せのおまじない+",
        "ゆめみごこち",
        "ゆめみごこち+",
    ]
    full_catalogue = sorted(road.load_cards())
    slot_texts = ["オトメゴコ", "ラプリーウ", "パステル", "ラブリーウイ", "幸せのおまじない+"]
    slot_scores: dict[int, list[str]] = {1: ["4509"], 3: ["6039"]}

    async def fake_ocr_regions(_r, _f, regs):
        out = {}
        for key, reg in regs.items():
            sx, sy, sw, sh = reg[:4]
            if key.startswith("slot"):
                i = int(key[4:])
                out[key] = [{"text": slot_texts[i], "box": (float(sx + 2), float(hy + 6), float(sw - 4), 22.0)}]
            elif key.startswith("score"):
                i = int(key[5:])
                out[key] = [{"text": t, "box": (float(sx + 2), float(sy + 4), float(sw - 4), 32.0)}
                            for t in slot_scores.get(i, ())]
        return out

    monkeypatch.setattr(road, "ocr_regions", fake_ocr_regions)
    r = SimpleNamespace(road_produce=True, road_tracked_deck=list(deck))

    # 1. Positive: play_battle path (CATALOGUE populated, deduplicated names + tracked deck).
    monkeypatch.setattr(road, "CATALOGUE", list(full_catalogue))
    _, labels = asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck) | {"眠気"})))
    assert [n for n, _ in labels] == [
        "オトメゴコロ+", "ラブリーウインク", "パステル気分+", "ラブリーウインク+", "幸せのおまじない+",
    ]

    # 2. Positive: exam_resume.verify path (CATALOGUE empty, full catalogue passed, tracked deck set).
    monkeypatch.setattr(road, "CATALOGUE", [])
    _, labels_resume = asyncio.run(road._read_hand_slots(r, frame, hand_box, list(full_catalogue)))
    assert [n for n, _ in labels_resume] == [
        "オトメゴコロ+", "ラブリーウインク", "パステル気分+", "ラブリーウインク+", "幸せのおまじない+",
    ]

    # 3. Positive: reversed score ordering swaps base and plus cleanly.
    slot_scores[1], slot_scores[3] = ["6039"], ["4509"]
    _, labels_swapped = asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck))))
    assert [n for n, _ in labels_swapped] == [
        "オトメゴコロ+", "ラブリーウインク+", "パステル気分+", "ラブリーウインク", "幸せのおまじない+",
    ]

    # 4. Fail-closed: equal scores (e.g. temporary in-battle upgrade made both copies equal).
    slot_scores[1], slot_scores[3] = ["6039"], ["6039"]
    assert asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck)))) == ([], [])

    # 5. Fail-closed: missing, multi-number, or non-digit score badge.
    for bad in ([], ["4509", "12"], ["45a9"]):
        slot_scores[1], slot_scores[3] = bad, ["6039"]
        assert asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck)))) == ([], [])

    # 6. Fail-closed: only one occluded `{X, X+}` slot in hand (cannot guess base vs plus alone).
    slot_scores[1], slot_scores[3] = ["4509"], ["6039"]
    slot_texts[3] = "オトメゴコ"
    assert asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck)))) == ([], [])
    slot_texts[3] = "ラブリーウイ"

    # 7. Fail-closed: tracked deck has 2 copies of base (2x X + 1x X+), so two slots need not be {X, X+}.
    r_dup = SimpleNamespace(road_produce=True, road_tracked_deck=list(deck) + ["ラブリーウインク"])
    assert asyncio.run(road._read_hand_slots(r_dup, frame, hand_box, sorted(set(deck)))) == ([], [])

    # 7b. Fail-closed: road_tracked_deck=None must not fall back to deduplicated `names`.
    r_untracked = SimpleNamespace(road_produce=True, road_tracked_deck=None)
    assert asyncio.run(road._read_hand_slots(r_untracked, frame, hand_box, sorted(set(deck)))) == ([], [])

    # 8. Fail-closed: clipped mental `{X, X+}` pair (no higher direct score in card_db).
    assert not road._plus_strictly_higher_score("ゆめみごこち", "ゆめみごこち+")
    slot_texts[1], slot_texts[3] = "ゆめみごこ", "ゆめみごこ"
    assert asyncio.run(road._read_hand_slots(r, frame, hand_box, sorted(set(deck)))) == ([], [])


def test_plus_strictly_higher_score_reads_value_times_and_fails_closed(monkeypatch):
    """Wave 58T Critic regression: `_plus_strictly_higher_score` reads rulelang's `value`/`times`
    keys for `score` actions and fails closed on score modifiers, `growth`, and unrecognized actions."""
    from gk.exam import rulelang

    # Real card_db pure `score` pairs (value/times).
    assert road._plus_strictly_higher_score("お姉ちゃんだもの!", "お姉ちゃんだもの!+")
    assert road._plus_strictly_higher_score("せーのっ!", "せーのっ!+")
    assert road._plus_strictly_higher_score("ラブリーウインク", "ラブリーウインク+")

    # Real card_db fail-closed cases: self-growing (`growth`) and unhandled `good_mult`.
    assert not road._plus_strictly_higher_score("アイドルにしてくれた", "アイドルにしてくれた+")
    assert not road._plus_strictly_higher_score("いつもあなたの隣で", "いつもあなたの隣で+")
    assert not road._plus_strictly_higher_score("これまでもこれからも", "これまでもこれからも+")

    def active(upgraded: bool, rules: list[dict]) -> dict:
        return {"type": "active", "upgraded": upgraded, "rules": rules}

    fake_db = {
        # Pure `score` using `value` and `times` (strictly higher total score, same or higher hits).
        "multi": active(False, [{"do": "score", "value": 4, "times": 2}]),
        "multi+": active(True, [{"do": "score", "value": 4, "times": 3}]),
        # Fewer hits in `+` can invert under high focus -> fail closed.
        "fewer_hits": active(False, [{"do": "score", "value": 4, "times": 2}]),
        "fewer_hits+": active(True, [{"do": "score", "value": 10, "times": 1}]),
        # Unhandled score modifiers (`per_used`, `focus_mult`, `enth_mult`, `fp_pct`) -> fail closed.
        "mod_per_used": active(False, [{"do": "score", "value": 5, "per_used": 1}]),
        "mod_per_used+": active(True, [{"do": "score", "value": 8, "per_used": 1}]),
        "mod_focus": active(False, [{"do": "score", "value": 5, "focus_mult": 1.5}]),
        "mod_focus+": active(True, [{"do": "score", "value": 8, "focus_mult": 2.0}]),
        "mod_enth": active(False, [{"do": "score", "value": 5, "enth_mult": 1.5}]),
        "mod_enth+": active(True, [{"do": "score", "value": 8, "enth_mult": 1.5}]),
        "mod_fp": active(False, [{"do": "score", "value": 5, "fp_pct": 50}]),
        "mod_fp+": active(True, [{"do": "score", "value": 8, "fp_pct": 50}]),
        # Self-growing card (`growth`) can invert scores in-battle -> fail closed.
        "grow": active(False, [{"do": "score", "value": 5}, {"do": "growth", "event": {}, "mods": []}]),
        "grow+": active(True, [{"do": "score", "value": 8}, {"do": "growth", "event": {}, "mods": []}]),
        # Unrecognized action -> fail closed.
        "weird": active(False, [{"do": "score", "value": 5}, {"do": "custom_scaling"}]),
        "weird+": active(True, [{"do": "score", "value": 8}, {"do": "custom_scaling"}]),
    }
    monkeypatch.setattr(rulelang, "card_db", lambda: fake_db)

    assert road._plus_strictly_higher_score("multi", "multi+")
    assert not road._plus_strictly_higher_score("fewer_hits", "fewer_hits+")
    assert not road._plus_strictly_higher_score("mod_per_used", "mod_per_used+")
    assert not road._plus_strictly_higher_score("mod_focus", "mod_focus+")
    assert not road._plus_strictly_higher_score("mod_enth", "mod_enth+")
    assert not road._plus_strictly_higher_score("mod_fp", "mod_fp+")
    assert not road._plus_strictly_higher_score("grow", "grow+")
    assert not road._plus_strictly_higher_score("weird", "weird+")


def test_lift_preview_cost_badge_and_selec1_ocr_and_fail_closed(monkeypatch):
    """Wave 58T regression: `recovered_lift_x` ignores the top-right resource cost badge (`3`) on
    lifted `++` tooltips and `selected_label` accepts `SELEC1` OCR variants while failing closed on
    wrong cards, base/+ mismatches, centered stray title text, and non-SELECT labels."""
    import numpy as np
    from gk.agent import battle_targets, pile_scan
    from gk.agent.scene import View

    frame = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 289, 398, 339))
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (84, 728))
    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (417, 899, 52, 52))

    def make_view(title_text: str, select_text: str, extra_title: list[dict] | None = None) -> View:
        els = [
            {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "state": "secondary"},
            {"kind": "text", "box": [0.3519, 0.3115, 0.3019, 0.026], "text": title_text, "score": 0.99},
            {"kind": "text", "box": [0.813, 0.3115, 0.0315, 0.0219], "text": "3", "score": 0.91},
            {"kind": "text", "box": [0.0519, 0.8406, 0.213, 0.0208], "text": title_text, "score": 0.98},
            {"kind": "text", "box": [0.0926, 0.8729, 0.1148, 0.0219], "text": select_text, "score": 0.85},
        ]
        if extra_title:
            els.extend(extra_title)
        return View.parse({"ts": 1.0, "size": [540, 960], "elements": els})

    hand = [("オトメゴコロ+", 60.0), ("ラブリーウインク", 152.0), ("幸せのおまじない+", 455.0)]
    view_ok = make_view("オトメゴコロ++", "SELEC1")

    # Positive: selected_label accepts SELEC1 and recovered_lift_x ignores top-right cost badge '3'.
    assert road.selected_label(frame, view_ok, 65.9, "オトメゴコロ+") == (81, 738)
    monkeypatch.setattr(road, "selected_label", lambda *a, **kw: None)
    assert road.recovered_lift_x(frame, view_ok, hand, "オトメゴコロ+", None) == 84
    assert road.recovered_lift_x(frame, view_ok, hand, "オトメゴコロ+", "オトメゴコロ++") == 84

    # Fail-closed: wrong card, base-vs-+ mismatch, and centered stray title text in tooltip band.
    assert road.recovered_lift_x(frame, make_view("眠気", "SELEC1"), hand, "オトメゴコロ+", None) is None
    assert road.recovered_lift_x(frame, view_ok, [("オトメゴコロ", 60.0), ("眠気", 152.0)], "オトメゴコロ", None) is None
    view_stray = make_view(
        "オトメゴコロ++",
        "SELEC1",
        extra_title=[{"kind": "text", "box": [0.22, 0.3115, 0.09, 0.022], "text": "ノイズ", "score": 0.9}],
    )
    assert road.recovered_lift_x(frame, view_stray, hand, "オトメゴコロ+", None) is None

    # Fail-closed: non-SELECT label rejected by selected_label.
    monkeypatch.undo()
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 289, 398, 339))
    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (417, 899, 52, 52))
    assert road.selected_label(frame, make_view("オトメゴコロ++", "OTHER"), 65.9, "オトメゴコロ+") is None
    assert road.selected_label(frame, make_view("眠気", "SELEC1"), 65.9, "オトメゴコロ+") is None
    assert road.selected_label(frame, view_ok, 65.9, "オトメゴコロ") is None


def _road24_paused_ranking_view():
    from gk.agent.scene import View

    return View.parse({
        "ms": 417,
        "size": [540, 960],
        "misses": 19,
        "elements": [
            {"kind": "text", "box": [0.0426, 0.2625, 0.1463, 0.0635], "text": "1st", "score": 0.986},
            {"kind": "text", "box": [0.2926, 0.2562, 0.2111, 0.0312], "text": "氷渡 香名江", "score": 0.93},
            {"kind": "text", "box": [0.2981, 0.2958, 0.1926, 0.025], "text": "692,035Pt", "score": 0.954},
            {"kind": "text", "box": [0.8463, 0.2802, 0.0685, 0.024], "text": "ログ", "score": 0.996},
            {"kind": "button", "box": [0.2259, 0.5708, 0.5296, 0.0625], "text": "天城さくら", "score": 1.0, "fill": [124, 114, 87], "state": "dim"},
            {"kind": "text", "box": [0.1759, 0.149, 0.037, 0.0177], "text": "位", "score": 0.999},
            {"kind": "text", "box": [0.3, 0.3698, 0.1648, 0.0292], "text": "白草 四音", "score": 0.971},
            {"kind": "text", "box": [0.063, 0.3854, 0.1352, 0.0458], "text": "2nd", "score": 0.973},
            {"kind": "text", "box": [0.2926, 0.4062, 0.2, 0.0302], "text": "215,927Pt", "score": 0.982},
            {"kind": "text", "box": [0.0463, 0.4875, 0.1463, 0.0583], "text": "3rd", "score": 0.957},
            {"kind": "text", "box": [0.2963, 0.4823, 0.1704, 0.0292], "text": "神崎 けい", "score": 0.931},
            {"kind": "text", "box": [0.2981, 0.5208, 0.1944, 0.025], "text": "127,710pt", "score": 0.966},
            {"kind": "text", "box": [0.0611, 0.6135, 0.1185, 0.0417], "text": "4th", "score": 0.993},
            {"kind": "text", "box": [0.2963, 0.6323, 0.1741, 0.0281], "text": "39,046Pt", "score": 0.976},
            {"kind": "text", "box": [0.0426, 0.7094, 0.15, 0.0646], "text": "5th", "score": 0.969},
            {"kind": "text", "box": [0.2926, 0.7042, 0.2074, 0.0344], "text": "高円寺レイ", "score": 1.0},
            {"kind": "text", "box": [0.2944, 0.7448, 0.1759, 0.0281], "text": "19,667Pt", "score": 0.953},
            {"kind": "button", "box": [0.3222, 0.875, 0.3556, 0.0625], "text": "刁", "score": 0.829, "fill": [255, 109, 66], "state": "primary"},
        ],
        "ts": 1798595714.7595406,
    })


def test_road_ranking_next_button_matches_mangled_ocr_and_fails_closed():
    from gk.agent import produce_guard
    from gk.agent.scene import El, View

    v = _road24_paused_ranking_view()
    btn = road.road_ranking_next_button(v)
    assert btn is not None
    assert btn.text == "刁"
    assert btn.state == "primary"
    assert btn.box == pytest.approx((0.3222, 0.875, 0.3556, 0.0625), abs=1e-4)
    assert produce_guard.ProduceGuard().check_tap(v, btn.text, "advance battle result")["decision"] == "allow"

    # Fail-closed: open dialog
    with_dialog = View([*v.elements, El("dialog", (0.1, 0.3, 0.8, 0.4), "確認")], ts=v.ts)
    assert road.road_ranking_next_button(with_dialog) is None

    # Fail-closed: danger cues
    for danger in ("ジュエルを消費", "購入確認", "データ削除", "AP回復"):
        dangerous = View([*v.elements, El("text", (0.2, 0.1, 0.6, 0.04), danger)], ts=v.ts)
        assert road.road_ranking_next_button(dangerous) is None

    # Fail-closed: two wide bottom primary buttons (ambiguous)
    two_primaries = View(
        [*v.elements, El("button", (0.04, 0.875, 0.28, 0.0625), "別", "primary")],
        ts=v.ts,
    )
    assert road.road_ranking_next_button(two_primaries) is None

    # Fail-closed: dim bottom button only
    dim_only = View(
        [e for e in v.elements if e.text != "刁"]
        + [El("button", (0.3222, 0.875, 0.3556, 0.0625), "刁", "dim")],
        ts=v.ts,
    )
    assert road.road_ranking_next_button(dim_only) is None

    # Fail-closed: non-ranking screen
    non_ranking = View(
        [
            El("text", (0.2, 0.2, 0.5, 0.04), "ホーム"),
            El("button", (0.3222, 0.875, 0.3556, 0.0625), "刁", "primary"),
        ],
        ts=v.ts,
    )
    assert road.road_ranking_next_button(non_ranking) is None


def test_open_idol_advances_mangled_ranking_without_hardcoded_poke(monkeypatch):
    import asyncio
    from gk.agent.scene import El, View

    ranking = _road24_paused_ranking_view()
    perfect = View(
        [
            El("text", (0.19, 0.14, 0.62, 0.06), "PERFECT"),
            El("button", (0.03, 0.88, 0.26, 0.05), "再挑戦", "secondary"),
            El("button", (0.32, 0.875, 0.36, 0.06), "→ 一覧に戻る", "primary"),
        ],
        ts=2.0,
    )
    idol_map = View(
        [
            El("text", (0.1, 0.1, 0.4, 0.04), "氷渡 香名江"),
            El("text", (0.1, 0.2, 0.4, 0.04), "ステージ別ランキング"),
            El("button", (0.3, 0.85, 0.4, 0.06), "挑戦する", "primary"),
        ],
        ts=3.0,
    )

    async def _fast_nap(_r, _s):
        return None

    monkeypatch.setattr(road, "nap", _fast_nap)

    class _FakeRun:
        def __init__(self):
            self.screens = [ranking, perfect, idol_map]
            self.idx = 0
            self.taps: list[tuple[str, str]] = []
            self.pokes: list[tuple[int, int]] = []
            self.tapped_at = 0.0

        async def frame(self):
            import numpy as np
            return np.zeros((960, 540, 3), np.uint8)

        async def scene(self, pred=None, _want="", timeout=15):
            v = self.screens[min(self.idx, len(self.screens) - 1)]
            if pred is None or pred(v):
                return v
            raise AssertionError(f"predicate missed on {v.name}")

        async def tap(self, el, why="", *_args):
            self.taps.append((el.text, why))
            self.idx += 1

        async def poke(self, x, y, *_args):
            self.pokes.append((x, y))
            raise AssertionError(f"unexpected hardcoded poke({x}, {y})")

    r = _FakeRun()
    out = asyncio.run(road.open_idol(r, "氷渡香名江"))
    assert road.on_map(out)
    assert r.pokes == []
    assert [t for t, _ in r.taps] == ["刁", "→ 一覧に戻る"]


def test_road_clear_spend_all_advances_mangled_ranking_to_retry(monkeypatch):
    import asyncio
    from gk.agent.scene import El, View

    ranking = _road24_paused_ranking_view()
    perfect = View(
        [
            El("text", (0.19, 0.14, 0.62, 0.06), "PERFECT"),
            El("button", (0.03, 0.88, 0.26, 0.05), "再挑戦", "secondary"),
            El("button", (0.32, 0.875, 0.36, 0.06), "→ 一覧に戻る", "primary"),
        ],
        ts=2.0,
    )
    battle = View(
        [
            El("button", (0.87, 0.58, 0.10, 0.06), "SKIP", "secondary"),
            El("text", (0.05, 0.05, 0.2, 0.03), "残りターン 10"),
        ],
        ts=3.0,
    )

    battle_calls = 0

    async def _fake_open_idol(_r, _idol):
        return battle

    async def _fake_play_battle(r, _budget):
        nonlocal battle_calls
        battle_calls += 1
        if battle_calls == 2:
            r.idx += 1  # battle finished -> second mangled ranking screen
        r.road_rank = 1
        r.road_retired = False
        return "合格: 1st 692,035Pt"

    monkeypatch.setattr(road, "open_idol", _fake_open_idol)
    monkeypatch.setattr(road, "play_battle", _fake_play_battle)
    monkeypatch.setattr(road, "battle_stage", lambda _r, s: s or 24)

    class _FakeRun:
        def __init__(self):
            self.args = {
                "idol": "氷渡香名江",
                "upto": "24",
                "rank": "1",
                "stage": "24",
                "tries": "2",
                "use_sets": "0",
            }
            self.screens = [ranking, perfect, battle, ranking, perfect]
            self.idx = 0
            self.taps: list[tuple[str, str]] = []
            self.steps: list[str] = []
            self.tapped_at = 0.0

        async def scene(self, pred=None, _want="", timeout=15):
            v = self.screens[min(self.idx, len(self.screens) - 1)]
            if pred is None or pred(v):
                return v
            raise AssertionError(f"predicate missed on idx={self.idx}")

        async def tap(self, el, why="", *_args):
            self.taps.append((el.text, why))
            self.idx += 1

        async def step(self, msg, *_args):
            self.steps.append(msg)

    r = _FakeRun()
    res = asyncio.run(road.road_clear(r))
    assert battle_calls == 2
    assert res == "24: 1位 in 2"
    assert [t for t, _ in r.taps] == ["刁", "再挑戦", "刁", "→ 一覧に戻る"]


def test_wave72e_lift_verdict_decorative_symbol_ocr_and_fail_closed():
    """Wave 72E: lifted card titles match when OCR reads decorative symbols (`♡`, `♪`, `★`, ...) as `+`
    or drops them, while staying strictly fail-closed on `+` vs non-`+`, `+++`, and distinct cards."""
    from gk.exam import rulelang

    catalogue = sorted(rulelang.load_cards())

    # Positive: ♡ read as + (`++`) or dropped (`+`), plus general decorative symbols without rule aliases.
    assert road.lift_verdict("スイートトラップ++", "スイートトラップ♡+", catalogue) == "ok"
    assert road.lift_verdict("スイートトラップ+", "スイートトラップ♡+", catalogue) == "ok"
    assert road.lift_verdict("スイートトラップ♡+", "スイートトラップ♡+", catalogue) == "ok"
    assert road.lift_verdict("スイートトラップ♡++", "スイートトラップ♡+", catalogue) == "ok"
    assert road.lift_verdict("スイートトラップ", "スイートトラップ♡", catalogue) == "ok"
    assert road.lift_verdict("お茶会へようこそ++", "お茶会へようこそ♪+", catalogue) == "ok"
    assert road.lift_verdict("お茶会へようこそ+", "お茶会へようこそ♪+", catalogue) == "ok"
    assert road.lift_verdict("お茶会へようこそ", "お茶会へようこそ♪", catalogue) == "ok"
    assert road.lift_verdict("あさり推し++", "あさり推し♡+", catalogue) == "ok"
    assert road.lift_verdict("あさり推し★+", "あさり推し♡+", catalogue) == "ok"

    # Fail-closed: upgrade mismatch (`+` vs non-`+`) must NEVER match.
    assert road.lift_verdict("スイートトラップ++", "スイートトラップ♡", catalogue) == "unknown"
    assert road.lift_verdict("スイートトラップ♡+", "スイートトラップ♡", catalogue) == "unknown"
    assert road.lift_verdict("スイートトラップ+", "スイートトラップ♡", catalogue) == "unknown"
    assert road.lift_verdict("スイートトラップ", "スイートトラップ♡+", catalogue) == "unknown"
    assert road.lift_verdict("スイートトラップ♡", "スイートトラップ♡+", catalogue) == "unknown"
    assert road.lift_verdict("お茶会へようこそ++", "お茶会へようこそ♪", catalogue) == "unknown"
    assert road.lift_verdict("お茶会へようこそ+", "お茶会へようこそ♪", catalogue) == "unknown"
    assert road.lift_verdict("お茶会へようこそ", "お茶会へようこそ♪+", catalogue) == "unknown"
    assert road.lift_verdict("スイートトラップ+++", "スイートトラップ♡+", catalogue) == "unknown"

    # Fail-closed: distinct canonical cards whose names differ only by a decorative symbol.
    assert road.lift_verdict("微熱ノスタルジー+", "微熱ノスタルジー♡+", catalogue) == "unknown"
    assert road.lift_verdict("微熱ノスタルジー++", "微熱ノスタルジー♡+", catalogue) == "unknown"
    assert road.lift_verdict("微熱ノスタルジー", "微熱ノスタルジー♡", catalogue) == "unknown"

    # Fail-closed: different card base name and empty/symbol-only noise.
    assert road.lift_verdict("励まし+", "スイートトラップ♡+", catalogue) == "wrong"
    assert road.lift_verdict("+", "スイートトラップ♡+", catalogue) == "unknown"
    assert road.lift_verdict("++", "スイートトラップ♡+", catalogue) == "unknown"


def test_wave72e_saved_lift_preview_replay_sweet_trap(monkeypatch):
    """Wave 72E live replay: saved W4 Da Lesson lift preview (`スイートトラップ♡+` OCR'd as
    `スイートトラップ++`) verifies cleanly and fails closed on unupgraded/wrong targets."""
    import json
    from pathlib import Path
    import numpy as np
    from gk.agent import battle_targets, exam_resume, pile_scan
    from gk.agent.scene import View
    from gk.exam import rulelang

    saved_payload = {
        "ts": 1798631259.7104445,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "state": "secondary"},
            {"kind": "button", "box": [0.4852, 0.8229, 0.2574, 0.0406], "text": "スイート ップ♡++", "state": "secondary"},
            {"kind": "text", "box": [0.2907, 0.35, 0.4204, 0.0281], "text": "スイートトラップ++", "score": 0.949},
            {"kind": "text", "box": [0.4574, 0.3802, 0.0852, 0.0177], "text": "Mental", "score": 0.999},
            {"kind": "text", "box": [0.5444, 0.8646, 0.1296, 0.0208], "text": "SELECT", "score": 0.983},
        ],
    }
    view = View.parse(saved_payload)
    frame = np.zeros((960, 540, 3), np.uint8)
    panel = (71, 330, 398, 298)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: panel)
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: (329, 724))
    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (418, 900))

    hand = [
        ("励まし", 85.0),
        ("ありがとうの言葉+", 212.0),
        ("スイートトラップ♡+", 322.0),
        ("仕切り直し+", 455.0),
    ]
    assert exam_resume.tooltip_titles(frame, view, panel) == {"スイートトラップ♡+"}
    assert road.selected_label(frame, view, 322.0, "スイートトラップ♡+") == (329, 734)
    assert road.selected_label(frame, view, 322.0, "スイートトラップ♡") is None
    assert road.recovered_lift_x(frame, view, hand, "スイートトラップ♡+", "スイートトラップ++") == 329
    assert road.recovered_lift_x(
        frame, view, [("励まし", 85.0), ("スイートトラップ♡", 322.0)], "スイートトラップ♡", "スイートトラップ++"
    ) is None

    # Direct on-disk artifact replay when present on the live box.
    trace_json = Path(
        "/media/gakumas/data/road/traces/花海咲季【Agitato】-produce-lesson-1798631250.lift-1798631260275316281.json"
    )
    trace_jpg = trace_json.with_suffix(".jpg")
    if trace_json.is_file() and trace_jpg.is_file():
        import cv2

        monkeypatch.undo()
        live_frame = cv2.imread(str(trace_jpg))
        live_data = json.loads(trace_json.read_text())
        live_view = View.parse(live_data["scene"])
        live_meant = live_data["meant"]
        live_x = live_data["slot_x"]
        catalogue = sorted(rulelang.load_cards())
        assert road.lift_verdict("スイートトラップ++", live_meant, catalogue) == "ok"
        assert road.selected_label(live_frame, live_view, live_x, live_meant) is not None
        assert road.recovered_lift_x(live_frame, live_view, hand, live_meant, "スイートトラップ++") is not None
        assert road.selected_label(live_frame, live_view, live_x, live_meant.removesuffix("+")) is None


def test_wave72f_merged_select_marker_replay_and_fail_closed(monkeypatch):
    """Wave 72F: `selected_label` and `_confirm_lift` handle OCR-merged `SELECT` boxes
    (`ワクワクが止まらないSELECT` / `SELECT励まし`) while staying strictly fail-closed on
    mismatched detail-panel titles, misaligned slots, non-SELECT text, and ambiguous markers.
    """
    import asyncio
    import json
    from pathlib import Path

    import numpy as np

    from gk.agent import battle_targets, pile_scan
    from gk.agent.scene import View

    saved_payload = {
        "ts": 1798632126.088088,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0278, 0.0219, 0.2222, 0.0729], "text": "残りターン数 8", "score": 0.952},
            {"kind": "button", "box": [0.3926, 0.0344, 0.2167, 0.126], "text": "CLEARまで 60", "score": 0.998},
            {"kind": "button", "box": [0.8704, 0.5813, 0.1037, 0.0583], "text": "SKIP", "score": 0.996},
            {"kind": "text", "box": [0.4296, 0.4313, 0.1407, 0.0354], "text": "成長痛", "score": 0.994},
            {"kind": "text", "box": [0.4574, 0.4646, 0.0852, 0.0177], "text": "Mental", "score": 0.999},
            {"kind": "text", "box": [0.287, 0.4896, 0.1222, 0.026], "text": "元気+2", "score": 0.986},
            {"kind": "text", "box": [0.4556, 0.8417, 0.0407, 0.0167], "text": "成", "score": 0.996},
            {"kind": "text", "box": [0.0685, 0.8604, 0.1352, 0.0208], "text": "距離感の", "score": 0.999},
            {"kind": "text", "box": [0.1926, 0.8573, 0.3648, 0.0292], "text": "ワクワクが止まらないSELECT", "score": 0.84},
            {"kind": "text", "box": [0.6222, 0.8583, 0.0981, 0.026], "text": "励まし", "score": 0.997},
            {"kind": "text", "box": [0.7519, 0.8583, 0.1778, 0.024], "text": "距離感の基本", "score": 1.0},
        ],
    }
    view = View.parse(saved_payload)
    frame = np.zeros((960, 540, 3), np.uint8)
    panel = (71, 411, 398, 217)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: panel)
    monkeypatch.setattr(pile_scan, "inventory_button", lambda _f: (418, 900))

    # Positive: suffix-merged `"ワクワクが止まらないSELECT"` locates the right-end SELECT marker (~269px).
    assert road.selected_label(frame, view, 270.0, "成長痛") == (269, 733)

    # Positive: prefix-merged `"SELECT励まし"` locates the left-end SELECT marker (~268px).
    prefix_payload = {
        "ts": 1798632126.0,
        "size": [540, 960],
        "elements": [
            {"kind": "text", "box": [0.4296, 0.4313, 0.1407, 0.0354], "text": "成長痛", "score": 0.994},
            {"kind": "text", "box": [0.4370, 0.8573, 0.2833, 0.0292], "text": "SELECT励まし", "score": 0.91},
        ],
    }
    assert road.selected_label(frame, View.parse(prefix_payload), 270.0, "成長痛") == (268, 733)

    # Fail-closed negatives: wrong detail panel title, upgrade mismatch, and misaligned slots.
    assert road.selected_label(frame, view, 270.0, "ワクワクが止まらない") is None
    assert road.selected_label(frame, view, 170.0, "ワクワクが止まらない") is None
    assert road.selected_label(frame, view, 270.0, "成長痛+") is None
    assert road.selected_label(frame, view, 170.0, "成長痛") is None
    assert road.selected_label(frame, view, 362.5, "成長痛") is None

    # Fail-closed negatives: non-SELECT / English-word / double-SELECT / ambiguous markers.
    for bad_text in ("ワクワクが止まらない", "SELECTION", "UNSELECT", "SELECT励ましSELECT", "OTHER"):
        bad_view = View.parse(
            {
                "ts": 1798632126.0,
                "size": [540, 960],
                "elements": [
                    {"kind": "text", "box": [0.4296, 0.4313, 0.1407, 0.0354], "text": "成長痛", "score": 0.994},
                    {"kind": "text", "box": [0.1926, 0.8573, 0.3648, 0.0292], "text": bad_text, "score": 0.9},
                ],
            }
        )
        assert road.selected_label(frame, bad_view, 270.0, "成長痛") is None

    ambiguous_view = View.parse(
        {
            "ts": 1798632126.0,
            "size": [540, 960],
            "elements": [
                {"kind": "text", "box": [0.4296, 0.4313, 0.1407, 0.0354], "text": "成長痛", "score": 0.994},
                {"kind": "text", "box": [0.1926, 0.8573, 0.3648, 0.0292], "text": "ワクワクが止まらないSELECT", "score": 0.84},
                {"kind": "text", "box": [0.7519, 0.8583, 0.1778, 0.024], "text": "SELECT", "score": 0.99},
            ],
        }
    )
    assert road.selected_label(frame, ambiguous_view, 270.0, "成長痛") is None

    # End-to-end `_confirm_lift` fallback when HSV `selected_card` misses the marker.
    pokes: list[tuple[int, int]] = []
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, _x=None: None)

    async def _fast_nap(_r, _dt):
        return None

    monkeypatch.setattr(road, "nap", _fast_nap)

    class _FakeService:
        def reader(self, _f):
            return {"size": saved_payload["size"], "elements": saved_payload["elements"]}

    class _FakeRun:
        service = _FakeService()

        async def frame(self):
            return frame

        async def poke(self, x, y, *_args):
            pokes.append((x, y))

    asyncio.run(road._confirm_lift(_FakeRun(), 270.0, "成長痛"))
    assert pokes == [(269, 733)]

    # Direct on-disk live-pause replay (`/tmp/speedrun_paused3.{jpg,json}`) when present.
    live_jpg = Path("/tmp/speedrun_paused3.jpg")
    live_json = Path("/tmp/speedrun_paused3_scene.json")
    if live_jpg.is_file() and live_json.is_file():
        import cv2

        monkeypatch.undo()
        live_frame = cv2.imread(str(live_jpg))
        live_raw = json.loads(live_json.read_text())
        live_view = View.parse(live_raw.get("payload", live_raw))
        assert road.selected_label(live_frame, live_view, 270.0, "成長痛") == (269, 733)
        assert road.selected_label(live_frame, live_view, 270.0, "ワクワクが止まらない") is None
        assert road.selected_label(live_frame, live_view, 170.0, "成長痛") is None


def test_parse_statuses_normalizes_stamina_reduce_and_lookalikes_wave72g():
    """Wave 72G: PP-OCR lookalikes (`消費休力减少` -> `消費体力減少`, `休力`->`体力`, `减`->`減`, etc.)
    must resolve cleanly in `parse_statuses`, while unrelated status titles stay fail-closed as `?…`."""
    from gk.exam.effects import load_cards

    # Exact live-pause misread (`消費休力减少`) as the sole status on a page.
    sole_page = [
        el("消費休力减少", 104, 100, 150, 26),
        el("1ターン", 105, 130, 80, 24),
    ]
    st_sole = road.parse_statuses([sole_page])
    assert set(st_sole) == {"消費体力減少"}
    assert st_sole["消費体力減少"] == {"line": "1ターン", "turns": 1, "n": 1}

    m = road.Mirror(["私がスター"], [10.0] * 10, 30, load_cards())
    m.sync_status(st_sole, 30, 0)
    assert m.s.tbuff["half_cost"] == 1

    # Related battle status names sharing `体`/`減` and simplified-Chinese kanji, plus description
    # line and genuinely unrelated unknown status text (fail-closed).
    multi_page = [
        el("消費休力増加", 104, 80, 150, 26), el("2ターン", 105, 110, 80, 24),
        el("消費体カ削减", 104, 180, 150, 26), el("3", 105, 210, 30, 24),
        el("パラメータ上昇量减少", 104, 280, 210, 26), el("50%", 105, 310, 50, 24), el("2ターン", 160, 310, 70, 24),
        el("手札减少", 104, 380, 110, 26), el("1ターン", 105, 410, 80, 24),
        el("絕好调", 104, 480, 90, 26), el("4ターン", 105, 510, 80, 24),
        el("低下状态无效", 104, 580, 150, 26), el("1回", 105, 610, 50, 24),
        el("発動予约", 104, 680, 110, 26), el("1ターン", 105, 710, 80, 24),
        el("消費休力减少のターン数を+1", 104, 750, 240, 24),  # description line: ignored
        el("完全未知ステータス", 104, 800, 190, 26), el("9ターン", 105, 830, 80, 24),
        el("休むだけ", 104, 890, 100, 26), el("2ターン", 105, 920, 80, 24),
    ]
    st_multi = road.parse_statuses([multi_page])
    assert st_multi["消費体力増加"]["turns"] == 2
    assert st_multi["消費体力削減"]["n"] == 3
    assert st_multi["パラメータ上昇量減少"]["stacks"] == [(50, 2)]
    assert st_multi["手札減少"]["turns"] == 1
    assert st_multi["絶好調"]["turns"] == 4
    assert st_multi["低下状態無効"]["times"] == 1
    assert st_multi["発動予約"]["turns"] == 1
    # Description line must not appear as status or unknown.
    assert not any("ターン数" in k for k in st_multi)
    # Fail-closed: genuinely unrelated text stays `?…` and never maps to a known status.
    assert "?完全未知ステータス" in st_multi
    assert "?休むだけ" in st_multi
    assert "消費体力減少" not in st_multi


def test_wave72g_paused4_resume_lesson_ready(tmp_path, monkeypatch):
    """Wave 72G live-pause check: `resume_lesson` cleanly resumes Turn 2 on `/tmp/speedrun_paused4.{jpg,json}`."""
    import json
    import shutil
    from pathlib import Path
    from gk.agent import lesson_hud, produce
    from gk.agent.scene import View

    live_jpg = Path("/tmp/speedrun_paused4.jpg")
    live_json = Path("/tmp/speedrun_paused4_scene.json")
    live_data = Path("/media/gakumas/data")
    run_id = "20261230-121021-初-legend-花海咲季_Agitato_"
    run_file = live_data / "produce" / "runs" / f"{run_id}.json"
    trace_file = live_data / "road" / "traces" / "花海咲季【Agitato】-produce-lesson-1798632669.jsonl"
    if not (live_jpg.is_file() and live_json.is_file() and run_file.is_file() and trace_file.is_file()):
        pytest.skip("live Wave 72G paused4 artifacts not present")

    import cv2

    monkeypatch.setenv("GK_DATA", str(live_data))
    iso_runs = tmp_path / "produce" / "runs"
    iso_runs.mkdir(parents=True)
    saved = json.loads(run_file.read_text())
    origin = saved.get("campaign_origin") or run_id
    for src in sorted((live_data / "produce" / "runs").glob("*-花海咲季_Agitato_.json")):
        if src.stem > run_id:
            continue
        row = json.loads(src.read_text())
        if row.get("run_id") == origin or row.get("campaign_origin") == origin:
            shutil.copy2(src, iso_runs / src.name)

    st = produce.ProduceState(
        "test-wave72g-resume",
        idol=saved["idol"],
        plan=saved["plan"],
        difficulty=saved["difficulty"],
        scenario=saved["scenario"],
        dry_run=False,
    )
    assert produce._resume_stopped_lesson(tmp_path, st, run_id) is True
    assert st.week == 4
    assert st.resume_lesson is not None
    assert st.resume_lesson["stat"] == "da"
    assert st.resume_lesson["sp"] is False

    frame = cv2.imread(str(live_jpg))
    raw = json.loads(live_json.read_text())
    view = View.parse(raw.get("payload", raw))
    info = produce.inspect_produce_screen(view)
    assert info.kind == "lesson_or_exam"
    assert not info.danger.dangerous
    assert lesson_hud.lesson_boxes(frame) is not None
    assert road.lesson_position(7, 8) == 2
    assert road.lesson_trace_fits(trace_file, now=2, total=8, spec=saved["last_battle_spec"]) is True


def test_sharp_genki_drop_requires_corroboration_before_mirror_overwrite(monkeypatch):
    """Wave 76R: an uncorroborated single-frame >50% downward HUD `genki` drop (such as W18
    `1,227 -> 22` or non-substring `213 -> 42`) must never overwrite `sim.genki` or launch
    a corrupted lookahead guess, while multi-frame corroboration, authoritative status-panel
    confirmation, ordinary shield consumption, and already-simulated shield spend stay allowed."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np
    from gk.exam.effects import load_cards

    m = road.Mirror(["私がスター", "届いて！+"], [10.0] * 12, 40, load_cards())

    # 1. Single-frame uncorroborated >50% drops (substring and non-substring) are rejected.
    for before, dropped in ((1227, 22), (213, 42), (341, 92), (92, 13), (100, 0)):
        m.s.genki = before
        assert road.plausible_genki(dropped, m.s) is True
        m.sync_hud(None, {"hp": 23, "genki": dropped})
        assert m.s.genki == before
        # A status panel without an authoritative `元気` count does NOT corroborate the drop.
        m.sync_hud({"やる気": {"n": 118}}, {"hp": 23, "genki": dropped})
        assert m.s.genki == before

    # 2. Lookahead `turn_change_guess` also ignores uncorroborated >50% drops.
    m.s.genki = 1227
    guess = road.turn_change_guess(
        m.s, {"hp": 23, "genki": 22, "score": 41781, "turns_left": 3, "hand": []}, 12, False
    )
    assert guess is not None and guess.genki == 1227

    # 3. `_verify_shield` multi-frame checks on `1227 -> 22`.
    frame = np.zeros((80, 100, 3), np.uint8)
    box = (10, 12, 28, 22)
    monkeypatch.setattr(road, "_hud_roi_boxes", lambda r, h, f: {"genki": box})
    monkeypatch.setattr(road, "shield_digits", lambda f, b: None)

    async def fake_nap(_r, _secs):
        return None

    monkeypatch.setattr(road, "nap", fake_nap)

    def crops(val):
        if val is None:
            return {"genki": [], "genki_inv": []}
        return {"genki": [{"text": str(val)}], "genki_inv": [{"text": str(val)}]}

    # 3a. Transient glitch: fresh frame 1 recovers true `1227` -> 1 frame suffices, mirror stays 1227.
    run_recover = SimpleNamespace(frame=AsyncMock(return_value=frame))
    monkeypatch.setattr(road, "ocr_regions", AsyncMock(return_value=crops(1227)))
    checked = asyncio.run(road._verify_shield(run_recover, {"hp": 23, "genki": 22, "frame": frame}, 1227))
    assert run_recover.frame.await_count == 1
    assert checked["genki"] == 1227 and checked["genki_verified"] is True and not checked["genki_conflict"]
    m.s.genki = 1227
    m.sync_hud(None, checked)
    assert m.s.genki == 1227

    # 3b. Uncorroborated 1-frame sharp drop: frame 1 reads `22`, frame 2 disagrees (`1227` or unreadable) -> fail closed.
    for second_val in (1227, None):
        run_disagree = SimpleNamespace(frame=AsyncMock(return_value=frame))
        monkeypatch.setattr(road, "ocr_regions", AsyncMock(side_effect=[crops(22), crops(second_val)]))
        checked = asyncio.run(road._verify_shield(run_disagree, {"hp": 23, "genki": 22, "frame": frame}, 1227))
        assert run_disagree.frame.await_count == 2
        assert checked["genki"] is None and checked["genki_conflict"] is True and checked["genki_verified"] is False
        m.s.genki = 1227
        m.sync_hud(None, checked)
        assert m.s.genki == 1227
        assert road.status_check_due(m.s, checked, 10, set(), 9, None) == "元気 unresolved"

    # 3c. Multi-frame corroboration: two independent fresh frames agree on `22` (or `0`) -> accepted.
    for confirmed in (22, 0):
        run_confirm = SimpleNamespace(frame=AsyncMock(return_value=frame))
        monkeypatch.setattr(road, "ocr_regions", AsyncMock(side_effect=[crops(confirmed), crops(confirmed)]))
        checked = asyncio.run(road._verify_shield(run_confirm, {"hp": 23, "genki": confirmed, "frame": frame}, 1227))
        assert run_confirm.frame.await_count == 2
        assert checked["genki"] == confirmed and checked["genki_verified"] is True and not checked["genki_conflict"]
        m.s.genki = 1227
        m.sync_hud(None, checked)
        assert m.s.genki == confirmed

    # 4. Authoritative status-panel confirmation updates `m.s.genki`; mismatched status does not.
    m.s.genki = 1227
    m.sync_status({"元気": {"n": 1227}}, 23, 22)
    assert m.s.genki == 1227
    m.sync_status({"元気": {"n": 22}}, 23, 22)
    assert m.s.genki == 22

    # 5. Legitimate ordinary shield consumption (<=50% or low shield) and already-simulated drops stay immediate.
    run_unused = SimpleNamespace(frame=AsyncMock())
    for before, after in ((100, 80), (100, 50), (30, 26), (12, 4), (0, 0)):
        m.s.genki = before
        hud = {"hp": 23, "genki": after}
        checked = asyncio.run(road._verify_shield(run_unused, hud, m.s.genki))
        assert checked is hud
        m.sync_hud(None, checked)
        assert m.s.genki == after
    run_unused.frame.assert_not_awaited()


def test_observe_late_hud_reports_missing_score_distinct_from_hand_and_stays_fail_closed(monkeypatch):
    """Wave 76Z regression: a clean 3-card unselected hand with `score=None` (e.g. corrupt
    `clear_score=32` vs dial `60`) must still fail closed, reporting `incomplete HUD (missing score)`
    rather than `incomplete or selected hand`, while genuinely selected/incomplete hands keep
    `incomplete or selected hand` and a valid settled lesson HUD resolves cleanly.
    """
    import asyncio
    import time
    from types import SimpleNamespace
    from gk.agent.actions import Failed
    from gk.agent.scene import El, View

    base_hud = {
        "turns_left": 8,
        "mult": None,
        "type": None,
        "hp": 32,
        "genki": None,
        "score": 0,
        "hand": [("眠気", 107.5), ("止められない想い", 270.5), ("ワクワクが止まらない+", 433.0)],
        "select": False,
        "skip": True,
        "rivals": [],
        "lesson_dial": True,
        "exact_slots": True,
    }
    scene_el = El("button", (0.87, 0.58, 0.10, 0.06), "SKIP", "secondary")

    def make_run(huds, *, tapped_at=0.0):
        reads = iter(huds)
        clock = iter(range(1, 20))

        async def fake_scene(*_a, **_kw):
            return View([scene_el], time.time() + next(clock))

        async def fake_read(_r, _names):
            return dict(next(reads))

        monkeypatch.setattr(road, "read_hud", fake_read)
        return SimpleNamespace(scene=fake_scene, road_produce=True, tapped_at=tapped_at)

    # 1. Missing score on clean unselected hand fails closed with exact missing-field reason.
    r_missing_score = make_run([dict(base_hud, score=None)] * 6)
    with pytest.raises(Failed, match=r"incomplete HUD \(missing score\)"):
        asyncio.run(road.observe_late_hud(r_missing_score, []))

    # 2. Missing turns_left + hp also fail closed with exact missing-field reason.
    r_missing_both = make_run([dict(base_hud, turns_left=None, hp=None)] * 6)
    with pytest.raises(Failed, match=r"incomplete HUD \(missing turns_left, hp\)"):
        asyncio.run(road.observe_late_hud(r_missing_both, []))

    # 3. Genuinely selected, partial, empty, or missing-SKIP hands keep `incomplete or selected hand`.
    for bad in ({"select": True}, {"hand_partial": True}, {"hand": []}, {"skip": False}):
        r_bad_hand = make_run([dict(base_hud, **bad)] * 6)
        with pytest.raises(Failed, match="incomplete or selected hand"):
            asyncio.run(road.observe_late_hud(r_bad_hand, []))

    # 4. Stale scene after newer input still fails closed with `stale scene`.
    r_stale = make_run([dict(base_hud)] * 6, tapped_at=time.time() + 100.0)
    with pytest.raises(Failed, match="stale scene"):
        asyncio.run(road.observe_late_hud(r_stale, []))

    # 5. Valid settled lesson HUD (`score=0`, 3 unselected cards) resolves cleanly on 2 agreeing reads.
    r_ok = make_run([dict(base_hud), dict(base_hud)])
    settled = asyncio.run(road.observe_late_hud(r_ok, []))
    assert settled["score"] == 0
    assert settled["turns_left"] == 8
    assert settled["hp"] == 32
    assert len(settled["hand"]) == 3


def test_exam_shield_mask_drops_specular_speck_between_digits(monkeypatch):
    """Wave 77A regression: a sub-digit specular highlight speck between digits (`872` -> `8.72`)
    must be excluded by the shared `_shield_digit_components` helper in both `_exam_shield_region`
    and `ocr_regions` inverse masking (`reg[5] == 2`), while genuine achromatic ambiguity and
    border-touching glyphs still fail closed."""
    import asyncio
    from types import SimpleNamespace
    import cv2
    import numpy as np

    frame = np.zeros((40, 80, 3), np.uint8)
    box = (24, 6, 32, 28)
    # Cyan shield fill behind the digits + border-touching bright blob on the right edge.
    frame[6:34, 8:42] = (230, 210, 60)
    frame[6:34, 70:80] = (255, 255, 255)
    # Three 3-digit-shield interior white glyphs (like `8`, `7`, `2` in a 64x28 wide box).
    for x in (18, 36, 51):
        frame[11:27, x:x + 10] = (255, 255, 255)
    # Baseline specular speck between digits 1 and 2 (4x8, pale cyan-white, minBGR > 195).
    frame[20:28, 30:34] = (243, 246, 218)

    wide, count = road._exam_shield_region(frame, box)
    assert count == 3 and wide == (8, 6, 64, 28)

    captured: list[np.ndarray] = []

    def fake_ocr(_reader, canvas):
        captured.append(canvas.copy())
        return {"elements": [{"text": "872", "box": [0.1, 0.1, 0.8, 0.8]}]}

    monkeypatch.setattr(road, "_read_ocr_only", fake_ocr)
    r = SimpleNamespace(service=SimpleNamespace(reader=object()))
    got = asyncio.run(road.ocr_regions(r, frame, {"genki_inv": (*wide, 3, 2)}))
    assert got["genki_inv"][0]["text"] == "872"
    assert len(captured) == 1
    # Inverse mask renders digits as black (0) on white (255): exactly 3 digit blobs, zero speck.
    black = (captured[0].min(axis=2) < 128).astype(np.uint8)
    n_cc, _, stats, _ = cv2.connectedComponentsWithStats(black)
    assert n_cc - 1 == 3
    assert all(h >= 36 for _, _, _, h, _ in stats[1:])

    # Fail-closed negative: genuine achromatic ambiguity on one digit still triggers conflict.
    frame[11:27, 51:61] = (200, 200, 200)
    _, disputed = road._exam_shield_region(frame, box)
    assert road._shield_fields({"genki": [{"text": "87"}]}, disputed)["genki_conflict"]


def test_bonus_exam_live_mult_and_snapshot_genki_drift_fail_closed(tmp_path, monkeypatch):
    """Wave 77A regression: `verify_bonus` + `exam_resume.identify` accept small live Turn-1 mult
    rounding (`14.78` vs pre-exam `14.64`) and small uncontaminated snapshot genki drift (`872`
    confirmed by full-HUD replay vs `868` no-genki replay), while failing closed on large mult
    scale errors, schedule/live-mult mismatches, clipped shields, or unreproduced snapshot genki."""
    import json
    from types import SimpleNamespace
    from gk.agent import exam_checkpoint, exam_resume

    spec = dict(kind="midterm", week=10, turns=10, rank_threshold=3, criteria={"vo": 1, "da": 2, "vi": 3},
                battle_config_id="mid-stage", audition_difficulty_id="difficulty",
                mults={"vo": 9.93, "da": 10.5, "vi": 14.64})
    live_mults = {"vo": 9.93, "da": 10.5, "vi": 14.78}
    master = SimpleNamespace(schedule_exam_kind=lambda _, title, *args:
                             "midterm" if "中間試験" in title else "final" if "最終試験" in title else None)
    monkeypatch.setattr(exam_resume.produce_master, "_rust_master", lambda: master)
    monkeypatch.setattr(exam_resume.produce_master, "exam_spec", lambda kind, idol:
                        SimpleNamespace(**spec) if kind == "midterm" else SimpleNamespace(kind=kind, turns=12))
    monkeypatch.setattr(road.resolve, "card_key", lambda name: name)

    schedule = dict(current=11, heading="3位以上で中間試験突破", pass_rank=3, later={1: "da"},
                    pct={"vo": 993, "da": 1050, "vi": 1478}, events={})
    hud = dict(turns_left=2, hp=22, score=21361, genki=872, skip=True, exact_slots=True,
               type="da", mult=1050, hand=[("a", 1), ("b", 2)])
    current = dict(idol="idol", stage_key="produce-midterm", trace="mid.jsonl", t=2)
    run = dict(run_id="run", campaign_origin="run", idol="idol", dry_run=False, status="failed",
               started_at=0, updated_at=20, last_battle_spec=spec, history=[dict(screen="lesson_or_exam")])
    (tmp_path / "produce/runs").mkdir(parents=True)
    (tmp_path / "produce/runs/run.json").write_text(json.dumps(run))
    path = tmp_path / "road/traces" / current["trace"]
    path.parent.mkdir(parents=True)
    cfg = dict(saved=1, idol="idol", stage_key="produce-midterm", reference={"kind": "midterm"},
               from_turn=1, turns=["da"] * 10, pass_rank=3, mults=dict(live_mults))
    monkeypatch.setattr(road.traces, "compiled", lambda c: c)
    road.traces.snapshot_path(path).write_text(json.dumps(cfg))
    rows = [dict(t=i + 2, turn=i, turns_left=max(1, 11 - i), hud={"genki": 872 if i == 11 else i * 70}, play="move")
            for i in range(1, 12)]
    rows[-1]["sim_after"] = dict(genki=872, stamina=22, plays_left=1)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    state = dict(turn=11, max_turns=12, stamina=22, genki=872, score=21361, plays_left=1,
                 is_lesson=False, done=False, turn_over=False, turn_types=["da"] * 12, mults=[10.5] * 12,
                 hand=[0, 1], card_names=["a", "b"], held=[], deck=[], discard=[], removed=[])
    snap = dict(version=1, last_row_t=13, turn=11, turns_left=1, state=state)
    snap_path = road.traces.state_snapshot_path(path)
    snap_path.write_text(json.dumps(snap))

    live_replay_genki = [872]

    def fake_run(actions, _cfg, **_kwargs):
        no_genki = all(r["hud"]["genki"] is None for r in actions)
        g = 868 if no_genki else live_replay_genki[0]
        plays = [dict(at="play", ok=True, card="move", turn=i, ended=i < 11) for i in range(1, 12)]
        return plays + [dict(at="stop", state=SimpleNamespace(**dict(state, genki=g)), rng=None)]

    monkeypatch.setattr(road.traces, "run", fake_run)

    # Positive: small live mult rounding (14.78 vs 14.64) + confirmed snapshot genki (872 vs 868 no-genki).
    bonus = exam_checkpoint.verify_bonus(tmp_path, current, ("run", ["run"]), "run", "idol",
                                         spec, schedule, hud, hud)
    assert bonus.genki == 872 and bonus.mults == live_mults
    assert exam_resume.identify("idol", schedule, 2, bonus=bonus).kind == "midterm"

    # Negative 1: schedule pct disagreeing with verified live mults still fails closed.
    with pytest.raises(ValueError, match="inconsistent bonus exam schedule"):
        exam_resume.identify("idol", schedule | {"pct": {"vo": 993, "da": 1050, "vi": 1464}}, 2, bonus=bonus)

    # Negative 2: unreproduced live replay genki (870 != 872) fails closed.
    live_replay_genki[0] = 870
    with pytest.raises(ValueError, match="bonus exam replay disagrees"):
        exam_checkpoint.verify_bonus(tmp_path, current, ("run", ["run"]), "run", "idol",
                                     spec, schedule, hud, hud)
    live_replay_genki[0] = 872

    # Negative 3: clipped shield (87 vs 868) fails closed even if snapshot were also mutated to 87.
    clipped_hud = dict(hud, genki=87)
    rows[-1]["sim_after"]["genki"] = 87
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    snap_path.write_text(json.dumps(snap | {"state": state | {"genki": 87}}))
    live_replay_genki[0] = 87
    with pytest.raises(ValueError, match="bonus exam replay disagrees"):
        exam_checkpoint.verify_bonus(tmp_path, current, ("run", ["run"]), "run", "idol",
                                     spec, schedule, clipped_hud, clipped_hud)

    # Restore valid state and test Negative 4: large mult divergence (>5%) fails closed.
    rows[-1]["sim_after"]["genki"] = 872
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    snap_path.write_text(json.dumps(snap))
    live_replay_genki[0] = 872
    bad_cfg = dict(cfg, mults={"vo": 9.93, "da": 10.5, "vi": 18.5})
    road.traces.snapshot_path(path).write_text(json.dumps(bad_cfg))
    with pytest.raises(ValueError, match="inconsistent bonus exam trace"):
        exam_checkpoint.verify_bonus(tmp_path, current, ("run", ["run"]), "run", "idol",
                                     spec, schedule | {"pct": {"vo": 993, "da": 1050, "vi": 1850}}, hud, hud)


def test_wave77c_restore_state_snapshot_advances_turn_over_extra_turn_and_preserves_mid_turn():
    """Wave 77C: resuming on an added turn (`0 +3` after turn 8 ended with `turn_over=True` and
    `max_turns=11`) must advance the restored mirror to turn 9 (`turns_left=3`, `plays_left=1`)
    while preserving mid-turn states and fail-closed non-added-turn boundaries."""
    from gk.exam import sim

    lib = sim.load_cards()
    deck = ["成長痛+", "止められない想い", "距離感の基本", "元気な挨拶+", "励まし", "眠気"]

    def make_mirror(max_turns: int = 8, turn: int = 8) -> road.Mirror:
        m = road.Mirror(deck, [1.0] * max_turns, 33, lib, is_lesson=True, clear_score=155, perfect_score=330)
        m.s.turn_types = ["vo"] * max_turns
        m.s.turn = turn
        return m

    # Build a realistic turn-8-ended snapshot with 3 pending extra turns (max_turns=11).
    src = make_mirror(max_turns=11, turn=8)
    src.s.score = 140
    src.s.stamina = 32
    src.s.genki = 105
    src.s.impression = 3
    src.s.tbuff["half_cost"] = 3
    src.s.plays_left = 0
    src.s.turn_over = True
    snap_t8_over = {
        "version": 1,
        "turn": 8,
        "turns_left": 1,
        "last_row_t": 1000.0,
        "state": src.s.to_snapshot(),
    }
    rows = [{"t": 1000.0, "turn": 8, "turns_left": 1, "play": "距離感の基本"}]

    # Case A: Resume at T9 (`0 +3` -> left=1, extra_turns=3) advances once to T9 with turns_left=3.
    m_t9 = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_t9, snap_t8_over, rows, now=8, left=1, extra_turns=3) == 1
    assert (m_t9.s.turn, m_t9.s.max_turns, m_t9.s.turns_left) == (9, 11, 3)
    assert m_t9.s.turn_over is False and m_t9.s.plays_left == 1
    assert m_t9.s.score == 143 and m_t9.s.impression == 2 and m_t9.s.tbuff.get("half_cost") == 2
    # Dial-mapped ceiling (`total = m.s.turn + left - 1`) stays 9 < max_turns 11 so T9->T10->T11 advance cleanly.
    total_t9 = m_t9.s.turn + 1 - 1
    assert total_t9 == 9 and m_t9.s.max_turns > total_t9

    # Case B: Resume without `extra_turns` (e.g. exam) still advances one turn past `turn_over=True`.
    m_no_extra = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_no_extra, snap_t8_over, rows, now=8, left=1) == 1
    assert (m_no_extra.s.turn, m_no_extra.s.max_turns, m_no_extra.s.turns_left) == (9, 11, 3)
    assert m_no_extra.s.plays_left == 1

    # Case C: Resume at T10 (`0 +2` -> extra_turns=2) advances two turns to T10 (`turns_left=2`).
    m_t10 = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_t10, snap_t8_over, rows, now=8, left=1, extra_turns=2) == 1
    assert (m_t10.s.turn, m_t10.s.max_turns, m_t10.s.turns_left) == (10, 11, 2)

    # Case D: Mid-turn T8 (`1 +3`, `turn_over=False`, `extra_turns=0`) must NOT advance.
    src_mid = make_mirror(max_turns=11, turn=8)
    src_mid.s.plays_left = 1
    src_mid.s.turn_over = False
    snap_t8_mid = {**snap_t8_over, "state": src_mid.s.to_snapshot()}
    m_mid8 = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_mid8, snap_t8_mid, rows, now=8, left=1, extra_turns=0) == 1
    assert (m_mid8.s.turn, m_mid8.s.max_turns, m_mid8.s.turns_left) == (8, 11, 4)

    # Case E: Mid-turn T9 (`0 +3`, `turn=9, turn_over=False, extra_turns=3`) must NOT advance to T10.
    src_mid9 = make_mirror(max_turns=11, turn=9)
    src_mid9.s.plays_left = 1
    src_mid9.s.turn_over = False
    rows_t9 = [*rows, {"t": 1010.0, "turn": 9, "turns_left": 1, "play": "成長痛+"}]
    snap_t9_mid = {"version": 1, "turn": 9, "turns_left": 1, "last_row_t": 1010.0, "state": src_mid9.s.to_snapshot()}
    m_mid9 = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_mid9, snap_t9_mid, rows_t9, now=8, left=1, extra_turns=3) == 2
    assert (m_mid9.s.turn, m_mid9.s.max_turns, m_mid9.s.turns_left) == (9, 11, 3)

    # Case F: Non-added-turn dial (`left != 1`) never triggers added-turn advancement.
    assert road._added_turn_target(src.s, at=7, left=2, extra_turns=3) == 7


def test_wave77d_extra_turn_align_restore_and_turn_end_gate():
    """Wave 77D: rebuilding or restoring a lesson with `0 +N` extra turns aligns `max_turns`
    (`turn + N - 1`), advances turn-over snapshots whose saved `max_turns == turn`, and checks
    extra-turn decrements (`+3 -> +2`, `+2 -> +1`) while failing closed on stuck `+2 -> +2`."""
    from gk.exam import sim

    lib = sim.load_cards()
    deck = ["成長痛+", "止められない想い", "距離感の基本", "元気な挨拶+", "励まし", "眠気"]

    def make_mirror(max_turns: int = 8, turn: int = 8) -> road.Mirror:
        m = road.Mirror(deck, [1.0] * max_turns, 33, lib, is_lesson=True, clear_score=190, perfect_score=400)
        m.s.turn_types = ["vo"] * max_turns
        m.s.turn = turn
        return m

    # 1. Rebuilt-from-HUD alignment (`turn=8, max_turns=8` with `0 +3` -> `max_turns=10`, `0 +2` -> `9`).
    m_rebuilt = make_mirror(max_turns=8, turn=8)
    road._align_lesson_extra_turns(m_rebuilt.s, {"lesson_dial": True, "turns_left": 1, "lesson_extra_turns": 3})
    assert (m_rebuilt.s.turn, m_rebuilt.s.max_turns, m_rebuilt.s.turns_left) == (8, 10, 3)
    assert len(m_rebuilt.s.mults) == 10 and len(m_rebuilt.s.turn_types) == 10
    # Non-lesson or scheduled turn (`turns_left != 1`) must not extend `max_turns`.
    m_sched = make_mirror(max_turns=8, turn=7)
    road._align_lesson_extra_turns(m_sched.s, {"lesson_dial": True, "turns_left": 2, "lesson_extra_turns": 3})
    assert m_sched.s.max_turns == 8

    # 2. Restoring a turn-ended snapshot rebuilt without extra turns (`turn=8, max_turns=8, turn_over=True`)
    #    onto `0 +2` advances once to T9 with `max_turns=10, turns_left=2` and ticks end-of-turn impression.
    src = make_mirror(max_turns=8, turn=8)
    src.s.score = 178
    src.s.stamina = 33
    src.s.impression = 10
    src.s.tbuff["half_cost"] = 2
    src.s.plays_left = 0
    src.s.turn_over = True
    snap = {"version": 1, "turn": 8, "turns_left": 1, "last_row_t": 2000.0, "state": src.s.to_snapshot()}
    rows = [{"t": 2000.0, "turn": 8, "turns_left": 1, "play": "SKIP"}]
    m_resumed = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_resumed, snap, rows, now=8, left=1, extra_turns=2) == 1
    assert (m_resumed.s.turn, m_resumed.s.max_turns, m_resumed.s.turns_left) == (9, 10, 2)
    assert m_resumed.s.turn_over is False and m_resumed.s.plays_left == 1
    assert m_resumed.s.score == 188 and m_resumed.s.impression == 9 and m_resumed.s.tbuff.get("half_cost") == 1

    # Mid-turn snapshot (`turn_over=False, max_turns=8`) on `0 +2` extends `max_turns` to 9 without advancing turn.
    src_mid = make_mirror(max_turns=8, turn=8)
    src_mid.s.turn_over = False
    src_mid.s.plays_left = 1
    snap_mid = {**snap, "state": src_mid.s.to_snapshot()}
    m_mid = make_mirror(max_turns=8, turn=8)
    assert road.restore_state_snapshot(m_mid, snap_mid, rows, now=8, left=1, extra_turns=2) == 1
    assert (m_mid.s.turn, m_mid.s.max_turns, m_mid.s.turns_left) == (8, 9, 2)

    # 3. Turn-end advance helper truth table.
    assert road._lesson_turn_end_advanced(1, 1, max_turns=8, total=8, prev_extra=3, new_extra=2) is True
    assert road._lesson_turn_end_advanced(1, 1, max_turns=10, total=9, prev_extra=2, new_extra=1) is True
    assert road._lesson_turn_end_advanced(1, 1, max_turns=8, total=8, prev_extra=0, new_extra=3) is True
    assert road._lesson_turn_end_advanced(1, 1, max_turns=10, total=9, prev_extra=2, new_extra=2, added_since_obs=1) is True
    assert road._lesson_turn_end_advanced(1, 1, max_turns=10, total=9, prev_extra=2, new_extra=2) is False
    assert road._lesson_turn_end_advanced(1, 1, max_turns=10, total=9, prev_extra=1, new_extra=1) is False
    assert road._lesson_turn_end_advanced(1, 1, max_turns=10, total=9, prev_extra=3, new_extra=1) is False
    assert road._lesson_turn_end_advanced(3, 3, max_turns=10, total=8, prev_extra=0, new_extra=0) is False
    assert road._lesson_turn_end_advanced(3, 2, max_turns=8, total=8, prev_extra=0, new_extra=0) is True
    assert road._lesson_turn_end_advanced(1, None, max_turns=10, total=8, prev_extra=2, new_extra=1) is False


def test_wave77d_play_battle_lesson_extra_turn_advance_and_fail_closed(monkeypatch, tmp_path):
    """Wave 77D end-to-end `play_battle` regression:
    1. Rebuilt-from-HUD lesson starting at `0 +3` aligns `m.s.max_turns == 10` (`turns_left == 3`)
       and advances cleanly across `0 +3 -> 0 +2 -> 0 +1 -> battle end`.
    2. Stuck extra turn `0 +2 -> 0 +2` with changed HUD (not a swallowed SKIP) fails closed even
       though `m.s.max_turns > total`.
    3. Swallowed SKIP on `0 +2` rolls back and retries SKIP, then advances cleanly on `0 +2 -> 0 +1`."""
    import asyncio
    from types import SimpleNamespace
    import numpy as np
    from gk.agent.actions import Failed
    from gk.exam import search, sim

    deck = ["眠気", "届いて！+", "ラブリーウインク", "成長痛+", "止められない想い", "距離感の基本"]
    (tmp_path / "zukan").mkdir(exist_ok=True)
    (tmp_path / "zukan" / "zukan.json").write_text('{"kinds": {"item": [], "card": [], "drink": []}}')
    hand_t9 = [("成長痛+", 100.0), ("止められない想い", 270.0), ("距離感の基本", 440.0)]
    hand_t10 = [("眠気", 100.0), ("届いて！+", 270.0), ("ラブリーウインク", 440.0)]
    hand_t11 = [("眠気", 100.0), ("成長痛+", 270.0), ("距離感の基本", 440.0)]

    def make_hud(extra: int, *, hp: int = 33, score: int = 178, hand=hand_t9):
        return {
            "turns_left": 1,
            "lesson_extra_turns": extra,
            "lesson_dial": True,
            "hp": hp,
            "genki": 0,
            "score": score,
            "rivals": [],
            "type": "vo",
            "mult": 1.0,
            "skip": True,
            "select": False,
            "hand": hand,
            "hand_count": len(hand),
            "hand_partial": False,
            "frame": np.zeros((960, 540, 3), np.uint8),
        }

    def run_scenario(wait_seq):
        seen_turns_left = []
        skip_taps = []

        async def fake_read_piles(r, names, item_names=()):
            return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [],
                    "counts": {"手札": 3, "山札": 3, "捨札": 0, "除外": 0}, "texts": {}, "items": {}}

        async def fake_read_statuses(r):
            return None

        async def fake_tap_skip(r):
            skip_taps.append(True)

        async def fake_landed(r, names, sig):
            return True

        async def fake_skip_changes(r, limit, shown):
            return True

        async def fake_nap(r, s):
            pass

        def fake_eval(s, budget, **kw):
            seen_turns_left.append((s.turn, s.max_turns, s.turns_left))
            return search.Stats({sim.REST: (s.score, 10)}, samples={sim.REST: [s.score] * 10})

        monkeypatch.setattr(road, "wait_ready", scripted_wait_ready(wait_seq))
        monkeypatch.setattr(road, "read_piles", fake_read_piles)
        monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
        monkeypatch.setattr(road, "tap_battle_skip", fake_tap_skip)
        monkeypatch.setattr(road, "landed", fake_landed)
        monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
        monkeypatch.setattr(road, "nap", fake_nap)
        monkeypatch.setattr(road, "save_battle_state", lambda *a, **kw: None)
        monkeypatch.setattr(road, "trace", lambda *a, **kw: None)
        monkeypatch.setattr(search, "evaluate", fake_eval)

        steps = []
        r = SimpleNamespace(
            args={"idol": "藤田ことね【ガラクタロード】", "fast": "1"},
            service=SimpleNamespace(
                cfg=SimpleNamespace(data=tmp_path, logs=tmp_path),
                send=lambda *a, **kw: asyncio.sleep(0),
            ),
            steps=steps,
            road_lesson={"turns": 8, "clear_score": 190, "perfect_score": 400, "max_stamina": 33, "turn_type": "vo"},
            road_produce=True,
            road_trace=None,
            road_deck_read=None,
            road_drinks=[],
            road_items=[],
            tapped_at=0.0,
            step=lambda msg, kind="info": asyncio.sleep(0, result=steps.append((kind, msg))),
            frame=lambda: asyncio.sleep(0, result=np.zeros((960, 540, 3), np.uint8)),
        )
        async def _scene(*a, **kw):
            from gk.agent.scene import View
            return View([], 0.0)
        r._scene = _scene
        spec = {
            "kind": "lesson",
            "deck": list(deck),
            "stamina": 33,
            "max_stamina": 33,
            "turns": 8,
            "turn_type": "vo",
            "clear_score": 190,
            "perfect_score": 400,
            "items": [],
        }
        asyncio.run(road.play_battle(r, 0.05, is_lesson=True, clear_score=190, perfect_score=400, battle_spec=spec))
        return r, seen_turns_left, skip_taps

    # 1. Positive: rebuilt from verified HUD at `0 +3`, advances cleanly across `+3 -> +2 -> +1 -> end`.
    r_ok, seen_ok, taps_ok = run_scenario([
        make_hud(3, score=178, hand=hand_t9),   # opening before read_piles
        make_hud(3, score=178, hand=hand_t9),   # T8 (+3) -> SKIP
        make_hud(2, score=189, hand=hand_t10),  # post-SKIP read 1 (+2)
        make_hud(2, score=189, hand=hand_t10),  # post-SKIP re-read `again` (+2)
        make_hud(2, score=189, hand=hand_t10),  # post-status confirm (+2) -> SKIP
        make_hud(1, score=210, hand=hand_t11),  # post-SKIP read 1 (+1)
        make_hud(1, score=210, hand=hand_t11),  # post-SKIP re-read `again` (+1)
        make_hud(1, score=210, hand=hand_t11),  # post-status confirm (+1) -> SKIP
        None,                                   # battle over
    ])
    assert len(taps_ok) == 3
    assert seen_ok == [(8, 10, 3), (9, 10, 2), (10, 10, 1)]
    assert any("a turn was added (now 9)" in msg for _, msg in r_ok.steps)
    assert any("a turn was added (now 10)" in msg for _, msg in r_ok.steps)

    # 2. Fail-closed: `0 +2 -> 0 +2` with changed score/hand MUST raise Failed even though `max_turns > total`.
    with pytest.raises(Failed, match="lesson counter stayed at 1 after turn end"):
        run_scenario([
            make_hud(2, score=189, hand=hand_t10),
            make_hud(2, score=189, hand=hand_t10),
            make_hud(2, score=210, hand=hand_t11),
            make_hud(2, score=210, hand=hand_t11),
        ])

    # 3. Positive: swallowed SKIP on `0 +2` (identical HUD/hand) rolls back and retries, then `+2 -> +1` succeeds.
    r_retry, seen_retry, taps_retry = run_scenario([
        make_hud(2, score=189, hand=hand_t10),  # opening
        make_hud(2, score=189, hand=hand_t10),  # T8 (+2) -> SKIP #1 (swallowed)
        make_hud(2, score=189, hand=hand_t10),  # read 1 unchanged
        make_hud(2, score=189, hand=hand_t10),  # `again` unchanged -> rollback & retry SKIP #2
        make_hud(1, score=210, hand=hand_t11),  # post-SKIP #2 read 1 (+1)
        make_hud(1, score=210, hand=hand_t11),  # `again` (+1)
        None,                                   # post-status confirm -> battle over
    ])
    assert len(taps_retry) == 2
    assert seen_retry == [(8, 9, 2), (8, 9, 2)]
    assert any("rolling back mirror and retrying (1/2)" in msg for _, msg in r_retry.steps)


def test_wait_scroll_frame_x11_settle_early_return_and_max_wait_fallback(monkeypatch):
    """Wave 78L-2: X11 `_wait_scroll_frame` polls `_frame_part(r, scroll_roi)` every 40ms within
    `[0.10s, scroll_wait]`, returns early after movement + 2 consecutive still frames (`diff < 0.5`),
    handles `expect_change=False`, and falls back to full `max_wait` on no-movement or continuous motion."""
    import asyncio
    from types import SimpleNamespace
    import numpy as np

    roi = (0, 80, 540, 660)
    prev = np.full((960, 540, 3), 20, np.uint8)
    moved = np.full((960, 540, 3), 90, np.uint8)
    moving_frames = [np.full((960, 540, 3), 40 + 15 * i, np.uint8) for i in range(15)]

    def run_case(seq: list[np.ndarray], *, expect_change: bool = True, scroll_wait: float = 0.45):
        naps: list[float] = []
        parts_seen: list[tuple[int, int, int, int] | None] = []
        idx = [0]
        clock_s = [0.0]

        async def fake_nap(_r, sec: float) -> None:
            naps.append(round(sec, 4))
            clock_s[0] += sec

        async def fake_frame(part=None):
            parts_seen.append(part)
            cur = seq[min(idx[0], len(seq) - 1)]
            idx[0] += 1
            if part is not None:
                if not (isinstance(cur, np.ndarray) and cur.ndim == 3 and cur.shape == prev.shape):
                    return cur
                x, y, w, h = part
                return cur[y:y + h, x:x + w]
            return cur

        monkeypatch.setattr(road.time, "monotonic", lambda: clock_s[0])
        monkeypatch.setattr(road, "nap", fake_nap)
        monkeypatch.setattr(road, "_is_adb", lambda _r: False)
        r = SimpleNamespace(frame=fake_frame)
        out = asyncio.run(
            road._wait_scroll_frame(
                r,
                prev,
                notches=6,
                scroll_wait=scroll_wait,
                expect_change=expect_change,
                scroll_roi=roi,
            )
        )
        return out, naps, parts_seen

    # 1. Early return: moved at 0.10s, then 2 consecutive still frames at 0.14s & 0.18s -> exits at 0.18s.
    out_fast, naps_fast, parts_fast = run_case([moved, moved, moved, moved])
    assert out_fast.shape == (960, 540, 3) and int(out_fast[200, 200, 0]) == 90
    assert naps_fast == [0.1, 0.04, 0.04]
    assert sum(naps_fast) < 0.45
    assert parts_fast[:-1] == [roi, roi, roi]
    assert parts_fast[-1] is None

    # 2. Delayed movement: still at 0.10s, moves at 0.14s, settles at 0.18s & 0.22s -> exits at 0.22s.
    out_delay, naps_delay, _ = run_case([prev, moved, moved, moved, moved])
    assert int(out_delay[200, 200, 0]) == 90
    assert naps_delay == [0.1, 0.04, 0.04, 0.04]

    # 3. `expect_change=False`: already still -> exits after 2 consecutive still polls at 0.18s.
    _, naps_nochange, _ = run_case([prev, prev, prev, prev], expect_change=False)
    assert naps_nochange == [0.1, 0.04, 0.04]

    # 4. Fail-closed `max_wait` fallback when `expect_change=True` and frame never moves (foot of list).
    _, naps_still, _ = run_case([prev] * 20, expect_change=True, scroll_wait=0.45)
    assert pytest.approx(sum(naps_still), abs=1e-3) == 0.45

    # 5. Fail-closed `max_wait` fallback when frame keeps moving continuously.
    _, naps_moving, _ = run_case(moving_frames, expect_change=True, scroll_wait=0.45)
    assert pytest.approx(sum(naps_moving), abs=1e-3) == 0.45

    # 6. Fail-closed `max_wait` fallback when mid-loop `_frame_part` returns an empty/uncomparable frame (`diff is None`).
    bad = np.empty((0, 0, 3), np.uint8)
    out_bad, naps_bad, _ = run_case([moved, bad, moved], expect_change=True, scroll_wait=0.45)
    assert out_bad.shape == (960, 540, 3)
    assert pytest.approx(sum(naps_bad), abs=1e-3) == 0.45


def test_read_popup_texts_crop_region_round_trip_and_fallback(monkeypatch):
    """Wave 78L-2: `read_popup_texts(..., crop_region=...)` OCRs only the cropped popup band and
    translates returned boxes back into exact full-frame pixel coordinates; invalid crops fall back."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np

    crop = (30, 120, 480, 620)
    f0 = np.full((960, 540, 3), 15, np.uint8)
    f1 = np.full((960, 540, 3), 85, np.uint8)
    # Full-frame pixel box: (x=120, y=300, w=96, h=31) -> inside crop (90, 180, 96, 31).
    seen_shapes: list[tuple[int, int]] = []
    seen_scroll_rois: list[tuple[int, int, int, int] | None] = []

    def fake_reader(img, ocr_only=True):
        seen_shapes.append(img.shape[:2])
        val = int(img[0, 0, 0])
        if val == 15:
            return {"elements": [{"text": "好調", "box": (90 / 480, 180 / 620, 96 / 480, 31 / 620)}]}
        return {"elements": [{"text": "集中", "box": (150 / 480, 240 / 620, 72 / 480, 24 / 620)}]}

    async def fake_wait_scroll(r, prev_frame, *, notches, scroll_wait=None, expect_change=True, scroll_roi=None):
        seen_scroll_rois.append(scroll_roi)
        return f1

    monkeypatch.setattr(road, "_wait_scroll_frame", fake_wait_scroll)
    monkeypatch.setattr(road, "_is_adb", lambda _r: False)
    r = SimpleNamespace(
        frame=AsyncMock(return_value=f0),
        wheel=AsyncMock(),
        service=SimpleNamespace(reader=fake_reader),
    )
    pages = asyncio.run(road.read_popup_texts(r, 1, (270, 400), notches=6, crop_region=crop))
    assert seen_shapes == [(620, 480), (620, 480)]
    assert seen_scroll_rois == [crop]
    assert pages[0][0]["text"] == "好調"
    assert pages[0][0]["box"] == pytest.approx((120.0, 300.0, 96.0, 31.0))
    assert pages[1][0]["text"] == "集中"
    assert pages[1][0]["box"] == pytest.approx((180.0, 360.0, 72.0, 24.0))

    # Out-of-bounds crop falls back safely to full-frame OCR.
    seen_shapes.clear()
    seen_scroll_rois.clear()
    pages_fb = asyncio.run(road.read_popup_texts(r, 0, (270, 400), crop_region=(0, 900, 540, 200)))
    assert seen_shapes == [(960, 540)]
    assert pages_fb[0][0]["text"] == "好調"


def test_read_statuses_desktop_six_notches_and_anchor_crop(monkeypatch):
    """Wave 78L-2: `_status_popup_crop` derives the popup band strictly above the detected `×` close
    anchor (never hardcoded), and `_read_statuses` scans desktop at `notches=6` in a single pass."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import numpy as np

    frame = np.zeros((960, 540, 3), np.uint8)
    assert road._status_popup_crop(frame, (270, 568)) == (0, 0, 540, 568 - round(0.03 * 540))
    assert road._status_popup_crop(frame, None) is None
    assert road._status_popup_crop(frame, (270, 80)) is None

    seen_calls: list[tuple[int, tuple[int, int, int, int] | None]] = []

    async def fake_read_popup(_r, _scrolls, _at, notches=6, to_end=False, crop_region=None, **_kw):
        seen_calls.append((notches, crop_region))
        return [
            [{"text": "好調", "box": (104, 220, 60, 20)}, {"text": "4ターン", "box": (104, 248, 60, 20)}],
            [{"text": "好調", "box": (104, 220, 60, 20)}, {"text": "4ターン", "box": (104, 248, 60, 20)}],
        ]

    monkeypatch.setattr(road.battle_targets, "status", lambda _f: (35, 200))
    monkeypatch.setattr(road, "_wait_round_x", AsyncMock(return_value=(270, 568)))
    monkeypatch.setattr(road, "read_popup_texts", fake_read_popup)
    monkeypatch.setattr(road, "close_popup", AsyncMock())
    monkeypatch.setattr(road, "corroborate_statuses", AsyncMock())
    monkeypatch.setattr(road, "nap", AsyncMock())
    monkeypatch.setattr(road, "_is_adb", lambda _r: False)

    wheel_mock = AsyncMock()
    r = SimpleNamespace(frame=AsyncMock(return_value=frame), poke=AsyncMock(), wheel=wheel_mock, step=AsyncMock())
    got = asyncio.run(road._read_statuses(r))
    assert got is not None and got["好調"]["turns"] == 4
    assert seen_calls == [(6, (0, 0, 540, 568 - round(0.03 * 540)))]
    assert wheel_mock.await_count == 1  # initial -30 top reset only; zero gap-retry rewinds
