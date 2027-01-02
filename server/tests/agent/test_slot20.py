"""Slot-20 writer and Challenge P-items on real /api/scene reads of the setup (fixtures/setup/, Android 540×960,
2026-12-12; docs/architecture.md, Slot 20 writer)."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import produce
from gk.agent import slot20 as z
from gk.agent.produce_guard import ProduceGuard
from gk.agent.scene import View

FIX = Path(__file__).parent / "fixtures" / "setup"


def scene(name: str, ts: float = 1.0) -> dict:
    return {**json.loads((FIX / f"{name}.json").read_text()), "ts": ts}


def frame(name: str):
    return cv2.imread(str(FIX / f"{name}.jpg"))


# ── pure parsers ──

@pytest.mark.parametrize("name", ["step1-idol", "step2-support-20", "step2-support-20-rental-filled",
                                  "step3-memory-20-empty", "step3-memory-5"])
def test_challenge_panel_on_steps_1_to_3(name):
    p = z.challenge_panel(scene(name))
    assert p is not None and p.total == 0
    xs = [x for x, _ in p.slots]
    # slots 1..3 right of the panel, ~0.13 apart (live: 0.61, 0.74, 0.87); slot 1 is derived when OCR missed it
    assert 0.58 < xs[0] < 0.64 and 0.72 < xs[1] < 0.76 and 0.85 < xs[2] < 0.89
    assert all(0.50 < y < 0.55 for _, y in p.slots)


def test_challenge_panel_from_frame_when_ocr_reads_no_slot_number():
    # DMM / x11 backend, 2026-12-12: OCR reads no 「1」「2」「3」; the empty slots are the dark squares on the frame
    s = scene("x11-step2-support-20")
    assert z.challenge_panel(s) is None
    p = z.challenge_panel(s, frame("x11-step2-support-20"))
    assert p is not None and p.total == 0
    xs = [x * 540 for x, _ in p.slots]
    assert abs(xs[0] - 335) < 8 and abs(xs[1] - 407) < 8 and abs(xs[2] - 479) < 8


def test_step4_shows_challenge_slots_read_only():
    s = scene("step4-confirm")
    assert z.challenge_panel(s) is None  # no slot buttons to open on 開始確認
    assert z.step4_empty_challenge_slots(s) == 3  # 「未設定」 ×3, OCR 「未股定」; 合計 read 「合叶」


@pytest.mark.parametrize("name,item", [("challenge-picker-empty", None), ("challenge-picker-book", "ボーカルの教科書"),
                                       ("challenge-picker-mirror", "メイクアップミラー"),
                                       ("challenge-picker-speaker", "ポータブルスピーカー"),
                                       ("challenge-picker-recorder", "ボイスレコーダー"),
                                       ("challenge-picker-scrolled", "ボーカルの教科書")])
def test_challenge_picker(name, item):
    cp = z.challenge_picker(scene(name))
    assert cp is not None and cp["selected"] == item
    assert len(cp["rows"]) == 3 and cp["confirm"] is not None
    assert all(cp["heading"].y1 <= r.y0 + 0.01 and r.y1 <= cp["cancel"].y0 + 0.01 for r in cp["rows"])


def test_choose_challenge_items_from_what_the_player_owns():
    owned = ["ボーカルの教科書", "ダンスの教科書", "ビジュアルの教科書", "ボイスレコーダー", "ポータブルスピーカー",
             "メイクアップミラー"]  # the live account, 2026-12-12
    recs = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    assert z.choose_challenge_items(owned, recs, ["vi", "da", "vo"]) == [
        "メイクアップミラー", "ポータブルスピーカー", "ボイスレコーダー"]
    assert z.choose_challenge_items(owned + ["はつぼし手鏡（紫）"], recs, ["vi", "da", "vo"])[:2] == [
        "メイクアップミラー", "はつぼし手鏡（紫）"]
    assert z.choose_challenge_items(["ダンスの教科書", "ビジュアルの教科書"], recs, ["vi", "da", "vo"]) == [
        "ビジュアルの教科書", "ダンスの教科書"]


def test_setup_slot_grids_from_anchors():
    g = z.setup_slot_grid(scene("step2-support-20"), memory=False)
    centres = [g.centre(i) for i in range(6)]
    for (x, y), (wx, wy) in zip(centres, [(0.2, 0.62), (0.5, 0.62), (0.8, 0.62), (0.2, 0.72), (0.5, 0.72),
                                          (0.8, 0.72)]):
        assert abs(x - wx) < 0.03 and abs(y - wy) < 0.03
    s = scene("step3-memory-20-empty")
    g = z.setup_slot_grid(s, memory=True)
    assert [z.slot_is_empty(s, g, i) for i in range(4)] == [True] * 4
    s = scene("step2-support-20")
    g = z.setup_slot_grid(s, memory=False)
    assert not any(z.slot_is_empty(s, g, i) for i in range(5))


def test_picker_headers():
    assert z.support_header_name(scene("support-picker")) == "こいつらめんどくさ"
    assert z.support_header_name(scene("support-picker-other-selected")) == "次の桜の季節には。"
    assert z.memory_header(scene("memory-picker")) == {"card": "存在感+", "upgraded": True, "phase": "ProduceStart",
                                                        "plan": "センス"}
    assert len(z.memory_header_abilities(scene("memory-picker-page2"))) == 3
    assert z.page_indicator(scene("memory-picker-page2")).text == "212"  # 「2/2」


@pytest.mark.parametrize("name,n", [("support-picker", 9), ("memory-picker", 6)])
def test_grid_tiles_from_frame(name, n):
    band = z.list_band(scene(name))
    tiles = z.grid_tiles(frame(name), band)
    assert len(tiles) == n
    # scale-free: the same tiles on a 1080×1920 frame
    big = cv2.resize(frame(name), (1080, 1920))
    assert len(z.grid_tiles(big, band)) == n
    if name == "support-picker":  # 編成中 on tiles 2, 5 and 7 (the live frame)
        assert [i for i, t in enumerate(tiles) if "編成中" in z.tile_badges(scene(name), t)] == [1, 4, 6]


def test_never_tap_words():
    for word in ("強化", "上限解放", "変換", "合成", "購入", "おまかせ", "リセット", "プロデュース開始", "使う", "外す"):
        assert z.forbidden_label(f"x{word}") is not None
    assert z.forbidden_label("決定") is None and z.forbidden_label("OK") is None


# ── the winner and the plan guard ──

def _inventory(tmp: Path) -> Path:
    d = tmp / "inventory"
    d.mkdir()
    (d / "supports.json").write_text(json.dumps({"supports": [
        {"id": "s_card-3-0005", "name": "次の桜の季節には。", "plan": "フリー", "level": 55},
        {"id": "s_card-3-0009", "name": "ロジックの", "plan": "ロジック", "level": 60},
        {"id": "s_card-3-0041", "name": "キラキラ", "plan": "センス", "level": 60}]}))
    (d / "memories.json").write_text(json.dumps({"memories": [
        {"idx": 0, "plan": "ロジック", "cards": [{"name": "仕切り直し", "produce": True}]},
        {"idx": 4, "plan": "センス", "cards": [{"name": "存在感+", "produce": True}]}]}))
    return d


def test_load_winner_and_plan_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    (tmp_path / "master").mkdir()
    (tmp_path / "master/cards.json").write_text(json.dumps([
        dict(id="sense", name="存在感", plan="センス"),
        dict(id="free", name="仕切り直し", plan="フリー"),
    ]))
    inv = _inventory(tmp_path)
    rep = tmp_path / "loadout.json"
    rep.write_text(json.dumps({"idol": "葛城リーリヤ【Agitato】", "plan": "センス", "preset_slot": 20,
                               "supports": [{"id": "s_card-3-0005"}, {"id": "s_card-3-0041"}],
                               "memories": [{"idx": 4}]}))
    w = z.load_winner(rep, inv)
    assert [s["name"] for s in w.supports] == ["次の桜の季節には。", "キラキラ"]
    assert z.plan_problems(w, "センス") == []
    assert any("searched for センス" in p for p in z.plan_problems(w, "ロジック"))
    rep.write_text(json.dumps({"plan": "センス", "supports": ["s_card-3-0009"], "memories": [0]}))
    probs = z.plan_problems(z.load_winner(rep, inv), "センス")
    assert any("ロジックの is ロジック" in p for p in probs) and any("memory #0" in p for p in probs)


# ── the per-scene classifier on the real setup reads ──

@pytest.mark.parametrize("name,screen,action", [
    ("step4-confirm", "setup_wizard", "stop_challenge_items_missing"),  # was: start_produce with 0 items
    ("memory-picker", "setup_wizard", "cancel_setup_picker"),
    ("step3-memory-20-empty", "setup_wizard", "write_slot20"),
    ("step2-support-20", "setup_wizard", "write_slot20"),
    ("challenge-cancel-confirm", "setup_modal", "dismiss_setup_modal"),
    ("memory-empty-confirm", "setup_modal", "dismiss_setup_modal"),
    ("memory-rental-modal", "setup_modal", "dismiss_setup_modal"),
    ("support-picker", "setup_wizard", "cancel_setup_picker"),
    ("challenge-picker-mirror", "setup_wizard", "cancel_setup_picker"),
])
def test_real_setup_reads_classify(name, screen, action):
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    rep = produce.scout_scene(scene(name), state=st, guard=ProduceGuard())
    assert rep["screen"] == screen and rep["recommendation"]["action"] == action
    if name == "challenge-cancel-confirm":
        assert rep["planned_tap"]["label"].upper() == "OK"
    if name == "memory-empty-confirm":
        assert rep["planned_tap"]["label"] == "キャンセル"


def test_rental_picker_skips_plan_mismatch_row():
    st = produce.ProduceState(run_id="t", plan="センス", dry_run=False)
    rep = produce.scout_scene(scene("rental-picker"), state=st, guard=ProduceGuard())
    assert rep["recommendation"]["action"] == "select_rental_card"
    assert rep["planned_tap"]["point"][1] > 0.58
    rep2 = produce.scout_scene(scene("rental-picker-second-selected", 2.0), state=st, guard=ProduceGuard())
    assert rep2["recommendation"]["action"] == "confirm_rental"



class FakeGame:
    """Plays the setup from fixtures: a step screen whose slots open the picker; rows select items."""

    def __init__(self, row_items: list[str]):
        self.row_items = row_items
        self.pickers = {"メイクアップミラー": "challenge-picker-mirror", "ポータブルスピーカー": "challenge-picker-speaker",
                        "ボイスレコーダー": "challenge-picker-recorder"}
        self.current = "step2-support-20"
        self.ts = 1.0
        self.taps: list[str] = []
        self.equipped: list[str] = []
        self.selected: str | None = None
        self.tapped_at = 0.0
        self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))
        self.args = {}

    def raw(self) -> dict:
        self.ts += 1
        s = scene(self.current, self.ts)
        self.service.scene_raw = s
        return s

    async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
        return View.parse(self.raw())

    async def step(self, text, kind="info"):
        pass

    async def tap(self, el, why, point=None):
        self.taps.append(el.text)
        x, y = point
        if self.current.startswith("step"):
            assert 0.5 < y < 0.56 and x > 0.55, (x, y)
            self.current = "challenge-picker-empty"
        elif el.text == "決定":
            self.equipped.append(self.selected)
            self.current = "step2-support-20"
        else:
            rows = z.challenge_picker(scene(self.current))["rows"]
            i = min(range(len(rows)), key=lambda k: abs(rows[k].cy - y))
            self.selected = self.row_items[i]
            self.current = self.pickers[self.selected]

    async def drag(self, *a, **k):
        pass

    async def wheel(self, *a, **k):
        pass

    async def frame(self):
        import numpy as np
        return np.zeros((960, 540, 3), np.uint8)  # a list that never moves: one page


def test_equip_challenge_flow():
    g = FakeGame(["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"])
    w = z.Writer(g, ProduceGuard(), "センス")
    got = asyncio.run(w.equip_challenge(scene("step2-support-20"), ["メイクアップミラー", "はつぼし手鏡（紫）",
                                                                     "初星名刺ケース（橙）"], ["vi", "da", "vo"]))
    assert got == ["メイクアップミラー", "ポータブルスピーカー", "ボイスレコーダー"]
    assert g.equipped == got
    assert not any(z.forbidden_label(t) for t in g.taps)


class FakePicker:
    def __init__(self):
        self.current = "support-picker"
        self.ts = 1.0
        self.taps: list[tuple[float, float]] = []
        self.tapped_at = 0.0
        self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

    async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
        self.ts += 1
        s = scene(self.current, self.ts)
        self.service.scene_raw = s
        return View.parse(s)

    async def frame(self, part=None):
        return frame("support-picker")

    async def step(self, text, kind="info"):
        pass

    async def tap(self, el, why, point=None):
        self.taps.append(point)
        self.current = "support-picker-other-selected"

    async def drag(self, *a, **k):
        pass


def test_support_grid_search_skips_badged_tiles_and_reads_the_header():
    g = FakePicker()
    w = z.Writer(g, ProduceGuard(), "センス")

    async def wanted(s):
        return z.support_header_name(s) == "次の桜の季節には。"

    hit = asyncio.run(w._search_grid(scene("support-picker"), wanted, "support"))
    assert hit is not None and len(g.taps) == 1
    x, y = g.taps[0]
    assert x < 0.35 and 0.45 < y < 0.55


# ── 2026-12-18 DMM/x11 regression: text-only Challenge rows + merged footer button ──

# Exact perception elements from data/produce/evidence/20261218-080052-初-legend-葛城リーリヤ_白線_/events.jsonl (seq=18).
_X11_CHALLENGE_PICKER_20261218 = {
    "ts": 1797580855.3821397,
    "elements": [
        {"kind": "button", "text": "アアイテム チャレンジ 1 2 3 通常・SPレッスン上限 合計④+0", "box": [0.0, 0.1292, 1.0, 0.0917], "state": "primary"},
        {"kind": "button", "text": "外す", "box": [0.7926, 0.4677, 0.1481, 0.0312], "state": "secondary"},
        {"kind": "text", "text": "パラメータ上昇量增加", "box": [0.25, 0.5406, 0.2389, 0.024], "state": ""},
        {"kind": "text", "text": "通常・SPレッスン上限", "box": [0.6944, 0.5375, 0.2426, 0.0208], "state": ""},
        {"kind": "text", "text": "ライバルのスコア", "box": [0.2519, 0.574, 0.1907, 0.024], "state": ""},
        {"kind": "text", "text": "+20", "box": [0.8019, 0.5687, 0.0907, 0.026], "state": ""},
        {"kind": "text", "text": "パラメータ上昇量增加", "box": [0.2481, 0.6438, 0.2389, 0.0208], "state": ""},
        {"kind": "text", "text": "通常・SPレッス上限", "box": [0.6944, 0.6396, 0.2389, 0.0198], "state": ""},
        {"kind": "text", "text": "ライバルのスコア", "box": [0.25, 0.675, 0.1926, 0.025], "state": ""},
        {"kind": "text", "text": "+20", "box": [0.8037, 0.6708, 0.0889, 0.026], "state": ""},
        {"kind": "text", "text": "パラメータ上昇量增加", "box": [0.2463, 0.7438, 0.2444, 0.026], "state": ""},
        {"kind": "text", "text": "通常・SPレッス上限", "box": [0.6926, 0.7396, 0.2426, 0.0229], "state": ""},
        {"kind": "text", "text": "ライバルのスコア", "box": [0.25, 0.7781, 0.1926, 0.024], "state": ""},
        {"kind": "text", "text": "+20", "box": [0.8037, 0.7729, 0.0889, 0.026], "state": ""},
        {"kind": "button", "text": "ボーカル上昇 通常・SPレッスン上限 X キャンセル 決定", "box": [0.0556, 0.8354, 0.8889, 0.1021], "state": "secondary"},
        {"kind": "text", "text": "白線", "box": [0.1463, 0.0208, 0.0741, 0.0271], "state": ""},
        {"kind": "text", "text": "葛城リーリヤ", "box": [0.1444, 0.0427, 0.2907, 0.0312], "state": ""},
        {"kind": "text", "text": "チャレンジPアイテムが選択されていません", "box": [0.1704, 0.3219, 0.6593, 0.025], "state": ""},
        {"kind": "text", "text": "チャレンジPアイテム選択", "box": [0.0519, 0.4719, 0.3944, 0.024], "state": ""},
    ],
}


def test_challenge_picker_text_rows_and_merged_footer():
    cp = z.challenge_picker(_X11_CHALLENGE_PICKER_20261218)
    assert cp is not None
    assert cp["selected"] is None
    # All 3 visible rows are recovered from text elements, clustered to 1 entry per card.
    assert len(cp["rows"]) == 3
    ys = [r.cy for r in cp["rows"]]
    assert 0.54 < ys[0] < 0.60 and 0.64 < ys[1] < 0.70 and 0.74 < ys[2] < 0.80
    # Footer buttons are split from the merged box instead of tapping the dead centre (0.50).
    cancel, confirm = cp["cancel"], cp["confirm"]
    assert cancel is not None and confirm is not None
    assert cancel.text == "キャンセル" and confirm.text == "決定"
    assert 0.25 < cancel.cx < 0.36 and 0.88 < cancel.cy < 0.93
    assert 0.64 < confirm.cx < 0.75 and 0.88 < confirm.cy < 0.93
    # Standalone buttons are still preferred over any wide merged element.
    standalone_scene = {
        "ts": 1.0,
        "elements": [
            {"kind": "button", "text": "X キャンセル", "box": [0.148, 0.881, 0.332, 0.059], "state": "secondary"},
            {"kind": "button", "text": "決定", "box": [0.520, 0.883, 0.332, 0.055], "state": "primary"},
            {"kind": "button", "text": "ボーカル上昇 X キャンセル 決定", "box": [0.056, 0.835, 0.889, 0.102], "state": "secondary"},
        ],
    }
    sc_cancel, sc_confirm = z.picker_footer_buttons(standalone_scene)
    assert sc_cancel is not None and sc_cancel.text == "X キャンセル" and abs(sc_cancel.cx - 0.314) < 0.005
    assert sc_confirm is not None and sc_confirm.text == "決定" and abs(sc_confirm.cx - 0.686) < 0.005


def test_resume_from_challenge_item_picker_with_merged_footer():
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False)
    guard = ProduceGuard()
    rep = produce.scout_scene(_X11_CHALLENGE_PICKER_20261218, state=st, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "challenge_item_picker"
    assert rep["recommendation"]["action"] == "cancel_setup_picker"
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == "キャンセル"
    assert 0.25 < tap["point"][0] < 0.36 and 0.88 < tap["point"][1] < 0.93
    guard.check_tap(_X11_CHALLENGE_PICKER_20261218, tap["label"], tap["reason"])


def test_scout_live_scene_allows_split_cancel_pill_on_merged_footer():
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False)
    guard = ProduceGuard()
    v = View.parse(_X11_CHALLENGE_PICKER_20261218)
    fake_run = SimpleNamespace(service=SimpleNamespace(scene_raw=_X11_CHALLENGE_PICKER_20261218))
    rep = asyncio.run(produce._scout_live_scene(fake_run, v, st, 16, guard))
    assert rep["screen"] == "setup_wizard"
    assert rep["recommendation"]["action"] == "cancel_setup_picker"
    assert not rep.get("target_unreadable")
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == "キャンセル"
    assert 0.25 < tap["point"][0] < 0.36 and 0.88 < tap["point"][1] < 0.93


def test_cancel_picker_taps_split_cancel_not_merged_centre():
    taps: list[tuple[str, tuple[float, float]]] = []

    class FakeRun:
        tapped_at = 0.0
        service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def tap(self, el, why, point=None):
            taps.append((el.text, point))

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            s = scene("step2-support-20", ts=2.0)
            self.service.scene_raw = s
            return View.parse(s)

    w = z.Writer(FakeRun(), ProduceGuard(), "ロジック")
    asyncio.run(w._cancel_picker(_X11_CHALLENGE_PICKER_20261218, "Challenge P-item picker"))
    assert len(taps) == 1
    label, (x, y) = taps[0]
    assert label == "キャンセル"
    assert 0.25 < x < 0.36 and 0.88 < y < 0.93


def test_dismiss_another_ver_modal_and_cancel_picker_use_moderate_settle():
    assert produce._post_tap_settle_s(
        "setup_wizard",
        {"action": "dismiss_another_ver_modal", "step": "another_ver_modal"},
        {"label": "切り替えない"},
    ) == produce.SETTLE_MODERATE_S
    assert produce._post_tap_settle_s(
        "setup_wizard",
        {"action": "cancel_setup_picker", "step": "challenge_item_picker"},
        {"label": "キャンセル"},
    ) == produce.SETTLE_MODERATE_S


# ── 2026-12-18 DMM/x11 regression: memory_picker scroll tracking & OCR '所持メモリ' resume ──

# Exact perception elements from data/produce/evidence/20261218-082211-初-legend-葛城リーリヤ_白線_/events.jsonl (seq=153).
_X11_MEMORY_PICKER_20261218 = {
    "ts": 1797582190.8832607,
    "elements": [
        {"kind": "button", "text": "センスのみ", "box": [0.3278, 0.2135, 0.2315, 0.026], "state": "secondary"},
        {"kind": "button", "text": "プラン不一致", "box": [0.063, 0.2938, 0.2, 0.025], "state": "primary"},
        {"kind": "icon", "text": "開", "box": [0.0574, 0.5229, 0.1, 0.0917], "state": ""},
        {"kind": "icon", "text": "編成詳細", "box": [0.1148, 0.6448, 0.1463, 0.1052], "state": ""},
        {"kind": "button", "text": "所持メモリ", "box": [0.0741, 0.7792, 0.4333, 0.0583], "state": "secondary"},
        {"kind": "button", "text": "レンタル", "box": [0.5074, 0.7792, 0.4185, 0.0583], "state": "secondary"},
        {"kind": "button", "text": "決定", "box": [0.5185, 0.875, 0.3556, 0.0625], "state": "dim"},
        {"kind": "text", "text": "獲得可能スキルカード", "box": [0.0611, 0.1396, 0.3352, 0.0208], "state": ""},
        {"kind": "text", "text": "開始時に獲得", "box": [0.4315, 0.1427, 0.1852, 0.024], "state": ""},
        {"kind": "text", "text": "存在感+", "box": [0.2685, 0.1688, 0.1593, 0.0323], "state": ""},
        {"kind": "text", "text": "1/2", "box": [0.4463, 0.4, 0.1056, 0.0312], "state": ""},
        {"kind": "text", "text": "04圖團図", "box": [0.0722, 0.4458, 0.2333, 0.025], "state": ""},
        {"kind": "text", "text": "プラン適正", "box": [0.7981, 0.6896, 0.1519, 0.0219], "state": ""},
        {"kind": "text", "text": "本日残り3回", "box": [0.737, 0.7781, 0.1926, 0.024], "state": ""},
        {"kind": "text", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3278, 0.0573], "state": ""},
    ],
}


def test_list_band_ignores_bloated_icon_and_measures_shift_on_compact_band():
    # Bloated icon '編成詳細' (y0=0.6448) must not shrink list_band below 'プラン適正' (y0=0.6896).
    band = z.list_band(_X11_MEMORY_PICKER_20261218)
    assert band == pytest.approx((0.4312, 0.6896))
    # Even on a compact 205px band (0.4312..0.6448), measure_shift must track a ~100px vertical scroll.
    import numpy as np
    rng = np.random.default_rng(7)
    before = rng.integers(0, 255, size=(960, 540, 3), dtype=np.uint8)
    after = np.zeros_like(before)
    after[:-100] = before[100:]
    after[-100:] = rng.integers(0, 255, size=(100, 540, 3), dtype=np.uint8)
    assert z.list_shift(before, after, (0.4312, 0.6448)) == 100
    assert z.list_shift(before, after, band) == 100


def test_resume_from_memory_picker_when_ocr_truncates_owned_tab():
    # OCR '所持メモリ' (missing trailing 'ー') must still classify as memory_picker (not rental_picker)
    # and cancel cleanly via _scout_live_scene.
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【白線】", plan="ロジック", dry_run=False)
    guard = ProduceGuard()
    v = View.parse(_X11_MEMORY_PICKER_20261218)
    fake_run = SimpleNamespace(service=SimpleNamespace(scene_raw=_X11_MEMORY_PICKER_20261218))
    rep = asyncio.run(produce._scout_live_scene(fake_run, v, st, 16, guard))
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "memory_picker"
    assert rep["recommendation"]["action"] == "cancel_setup_picker"
    tap = rep["planned_tap"]
    assert tap is not None and "キャンセル" in tap["label"]
    assert 0.20 < tap["point"][0] < 0.36 and 0.87 < tap["point"][1] < 0.94


# ── 2026-12-19 DMM/x11 regression: page_indicator emitted as oversized icon ('1/2') ──

# Exact perception elements from data/inventory/raw/failed-read.json
# (run 20261219-090551-初-legend-葛城リーリヤ_Agitato_, "the memory picker after selection").
_X11_MEMORY_PICKER_20261219 = {
    "ts": 1797671553.1347768,
    "elements": [
        {"kind": "button", "text": "中間試験/1次オーディション後に獲得", "box": [0.4204, 0.1427, 0.5167, 0.025], "state": "primary"},
        {"kind": "button", "text": "アノマリーのみ", "box": [0.3333, 0.2135, 0.2259, 0.026], "state": "dim"},
        {"kind": "button", "text": "プラン不- 一致", "box": [0.063, 0.2938, 0.2, 0.025], "state": "primary"},
        {"kind": "icon", "text": "1/2", "box": [0.4259, 0.3156, 0.1278, 0.1146], "state": ""},
        {"kind": "icon", "text": "41プラン適正", "box": [0.6537, 0.6375, 0.3, 0.0813], "state": ""},
        {"kind": "button", "text": "所持メモリ", "box": [0.0741, 0.7792, 0.4333, 0.0583], "state": "secondary"},
        {"kind": "button", "text": "レンタル", "box": [0.5074, 0.7792, 0.4185, 0.0583], "state": "secondary"},
        {"kind": "button", "text": "×キャンセル", "box": [0.1259, 0.875, 0.3556, 0.0615], "state": "secondary"},
        {"kind": "button", "text": "決定", "box": [0.5222, 0.8771, 0.35, 0.0583], "state": "primary"},
        {"kind": "text", "text": "獲得可能スキルカード", "box": [0.0611, 0.1396, 0.3333, 0.0208], "state": ""},
        {"kind": "text", "text": "プライド", "box": [0.2815, 0.1719, 0.1574, 0.0281], "state": ""},
        {"kind": "text", "text": "レッスン開始時手札に入る", "box": [0.2815, 0.251, 0.4019, 0.024], "state": ""},
        {"kind": "text", "text": "温存に変更", "box": [0.4056, 0.2792, 0.1815, 0.025], "state": ""},
        {"kind": "text", "text": "元気+5", "box": [0.4037, 0.3073, 0.1278, 0.025], "state": ""},
        {"kind": "text", "text": "全力值+2", "box": [0.4037, 0.3354, 0.1593, 0.025], "state": ""},
        {"kind": "text", "text": "レッスン中1回", "box": [0.2796, 0.3635, 0.2278, 0.024], "state": ""},
        {"kind": "text", "text": "編成詳細", "box": [0.1148, 0.7219, 0.1463, 0.0281], "state": ""},
    ],
}


def test_page_indicator_and_list_band_when_detector_emits_icon_box():
    # Detector emitted '1/2' as an oversized kind='icon' box (y0=0.3156..y1=0.4302) and '41プラン適正'
    # as an icon box (y0=0.6375). page_indicator must still resolve, trim the oversized box so header
    # abilities & < / > arrow taps stay accurate, and list_band must anchor on '編成詳細' (y0=0.7219).
    pi = z.page_indicator(_X11_MEMORY_PICKER_20261219)
    assert pi is not None and pi.text == "1/2"
    assert pi.y1 == pytest.approx(0.4302)
    assert 0.39 < pi.y0 < 0.41  # trimmed to bottom text band, does not clip abilities at y=0.33..0.37
    assert 0.40 < pi.cy < 0.43
    assert 0.30 < pi.cx - 1.6 * pi.w < 0.35  # lands on '<' arrow
    assert 0.65 < pi.cx + 1.6 * pi.w < 0.70  # lands on '>' arrow
    assert z.list_band(_X11_MEMORY_PICKER_20261219) == pytest.approx((0.4302, 0.7219))
    assert z.memory_header(_X11_MEMORY_PICKER_20261219) == {
        "card": "プライド",
        "upgraded": False,
        "phase": "EndAuditionMid",
        "plan": "アノマリー",
    }
    assert len(z.memory_header_abilities(_X11_MEMORY_PICKER_20261219)) >= 3


def test_resume_from_icon_page_indicator_memory_picker():
    info = produce.inspect_produce_screen(_X11_MEMORY_PICKER_20261219)
    assert info.kind == "setup_wizard" and info.setup_step == "memory_picker"
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    guard = ProduceGuard()
    v = View.parse(_X11_MEMORY_PICKER_20261219)
    fake_run = SimpleNamespace(service=SimpleNamespace(scene_raw=_X11_MEMORY_PICKER_20261219))
    rep = asyncio.run(produce._scout_live_scene(fake_run, v, st, 8, guard))
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "memory_picker"
    assert rep["recommendation"]["action"] == "cancel_setup_picker"
    tap = rep["planned_tap"]
    assert tap is not None and "キャンセル" in tap["label"]
    assert 0.25 < tap["point"][0] < 0.36 and 0.87 < tap["point"][1] < 0.94


# ── 2026-12-19 DMM/x11 regression: top-bar Dance stat '212' masquerading as page_indicator '2/2' ──

# Exact perception elements from run 20261219-092150-初-legend-葛城リーリヤ_Agitato_ after opening memory3.
_X11_MEMORY_PICKER_STAT_212 = {
    "ts": 1797672457.8,
    "elements": [
        {"kind": "text", "text": "ボーカル", "box": [0.200, 0.024, 0.126, 0.021], "state": ""},
        {"kind": "text", "text": "ダンス", "box": [0.411, 0.025, 0.091, 0.019], "state": ""},
        {"kind": "text", "text": "ビジュアル", "box": [0.580, 0.026, 0.140, 0.018], "state": ""},
        {"kind": "text", "text": "162", "box": [0.215, 0.040, 0.096, 0.027], "state": ""},
        {"kind": "text", "text": "212", "box": [0.4056, 0.0396, 0.100, 0.0271], "state": ""},
        {"kind": "text", "text": "316", "box": [0.596, 0.036, 0.104, 0.033], "state": ""},
        {"kind": "text", "text": "獲得可能スキルカード", "box": [0.061, 0.141, 0.337, 0.020], "state": ""},
        {"kind": "text", "text": "開始時に獲得", "box": [0.420, 0.142, 0.197, 0.025], "state": ""},
        {"kind": "text", "text": "みんな大好き+", "box": [0.276, 0.173, 0.267, 0.025], "state": ""},
        {"kind": "button", "text": "ロジックのみ", "box": [0.333, 0.213, 0.226, 0.026], "state": "dim"},
        {"kind": "button", "text": "プラン不一致", "box": [0.063, 0.294, 0.200, 0.025], "state": "primary"},
        {"kind": "text", "text": "1/2", "box": [0.4481, 0.400, 0.1037, 0.0312], "state": ""},
        {"kind": "text", "text": "プラン適正", "box": [0.793, 0.6865, 0.159, 0.0255], "state": ""},
        {"kind": "text", "text": "編成詳細", "box": [0.115, 0.722, 0.148, 0.028], "state": ""},
        {"kind": "button", "text": "本日残り3回 所持メモリ レンタル", "box": [0.074, 0.779, 0.852, 0.059], "state": "secondary"},
        {"kind": "button", "text": "メキャンセル", "box": [0.128, 0.875, 0.354, 0.063], "state": "secondary"},
        {"kind": "text", "text": "決定", "box": [0.678, 0.891, 0.094, 0.031], "state": ""},
    ],
}


def test_page_indicator_ignores_top_bar_dance_stat_212():
    pi = z.page_indicator(_X11_MEMORY_PICKER_STAT_212)
    assert pi is not None and pi.text == "1/2"
    assert pi.y1 == pytest.approx(0.4312)
    band = z.list_band(_X11_MEMORY_PICKER_STAT_212)
    assert band == pytest.approx((0.4312, 0.6865))
    assert len(z.grid_tiles(frame("memory-picker"), band)) == 6
    # Clean cancel + resume via scout_scene.
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    rep = produce.scout_scene(_X11_MEMORY_PICKER_STAT_212, state=st, guard=ProduceGuard())
    assert rep["screen"] == "setup_wizard" and rep["parsed"]["step"] == "memory_picker"
    assert rep["recommendation"]["action"] == "cancel_setup_picker"
    assert rep["planned_tap"] is not None and "キャンセル" in rep["planned_tap"]["label"]


def test_page_indicator_ignores_stat_212_on_page2_and_prefers_explicit_slash():
    # On page 2 where OCR reads '2/2' as '212', the top-bar Dance stat '212' (y=0.04) is still ignored.
    page2 = scene("memory-picker-page2")
    page2["elements"] = [
        {"kind": "text", "text": "212", "box": [0.4056, 0.0396, 0.100, 0.0271], "state": ""},
        *page2["elements"],
    ]
    pi = z.page_indicator(page2)
    assert pi is not None and pi.text == "212" and pi.cy > 0.35

    # Even inside the y>0.25 region, an explicit '1/2' beats a fuzzy all-digit '212'.
    mixed = {
        "ts": 1.0,
        "elements": [
            {"kind": "text", "text": "212", "box": [0.44, 0.28, 0.10, 0.03], "state": ""},
            {"kind": "text", "text": "1/2", "box": [0.448, 0.40, 0.104, 0.031], "state": ""},
        ],
    }
    pi_mixed = z.page_indicator(mixed)
    assert pi_mixed is not None and pi_mixed.text == "1/2"


# ── 2026-12-20 DMM/x11 regression: transient None preset_counter after ×キャンセル ──

def test_cancel_picker_and_open_slot_retry_transient_empty_preset_counter(monkeypatch):
    monkeypatch.setattr(z, "PRESET_SETTLE_TIMEOUT_S", 0.5)
    monkeypatch.setattr(z, "PRESET_SETTLE_POLL_S", 0.0)
    blank = {"ts": 1.0, "elements": []}
    step3_20 = scene("step3-memory-20-empty", ts=4.0)
    picker = scene("memory-picker", ts=5.0)
    queue = [blank, blank, step3_20, picker]
    reads = 0
    taps: list[str] = []

    class FakeRun:
        tapped_at = 0.0
        service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def tap(self, el, why, point=None):
            taps.append(el.text)

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            nonlocal reads
            reads += 1
            s = queue.pop(0) if queue else step3_20
            s = {**s, "ts": float(reads + 1)}
            self.service.scene_raw = s
            return View.parse(s)

    w = z.Writer(FakeRun(), ProduceGuard(), "センス")
    settled = asyncio.run(
        w._cancel_picker(
            _X11_MEMORY_PICKER_20261218,
            "memory picker",
            returned=lambda sc: z.preset_counter(sc) is not None,
        )
    )
    assert z.preset_counter(settled) is not None and z.preset_counter(settled)[1] == 20
    assert reads == 3  # 2 transient blank frames + settled step3

    grid = z.setup_slot_grid(step3_20, memory=True)
    assert grid is not None
    # Even if _open_slot is handed a transient blank frame directly, it retries until preset 20 settles.
    queue[:] = [blank, step3_20, picker]
    opened = asyncio.run(w._open_slot(blank, grid, 0, "memory", lambda sc: z.memory_header(sc) is not None))
    assert z.memory_header(opened) is not None
    assert "memory1" in taps


def test_open_slot_fails_immediately_on_wrong_preset_and_after_timeout_on_nothing(monkeypatch):
    monkeypatch.setattr(z, "PRESET_SETTLE_TIMEOUT_S", 0.03)
    monkeypatch.setattr(z, "PRESET_SETTLE_POLL_S", 0.005)
    blank = {"ts": 1.0, "elements": []}
    step3_5 = scene("step3-memory-5", ts=2.0)
    grid = z.setup_slot_grid(scene("step3-memory-20-empty"), memory=True)
    assert grid is not None

    class CountingRun:
        def __init__(self, scenes):
            self.scenes = list(scenes)
            self.reads = 0
            self.taps = 0
            self.tapped_at = 0.0
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def tap(self, el, why, point=None):
            self.taps += 1

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            self.reads += 1
            s = self.scenes.pop(0) if self.scenes else blank
            s = {**s, "ts": float(self.reads + 10)}
            self.service.scene_raw = s
            return View.parse(s)

    # Wrong preset (5/20) must fail immediately with zero retries and zero taps.
    r_wrong = CountingRun([step3_5])
    w_wrong = z.Writer(r_wrong, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20 \(read 5\): slot 20 only"):
        asyncio.run(w_wrong._open_slot(step3_5, grid, 0, "memory", lambda sc: True))
    assert r_wrong.reads == 0 and r_wrong.taps == 0

    # Transient blank frame followed by wrong preset (5/20) must fail immediately once 5/20 is read.
    r_late_wrong = CountingRun([step3_5, scene("step3-memory-20-empty")])
    w_late_wrong = z.Writer(r_late_wrong, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20 \(read 5\): slot 20 only"):
        asyncio.run(w_late_wrong._open_slot(blank, grid, 0, "memory", lambda sc: True))
    assert r_late_wrong.reads == 1 and r_late_wrong.taps == 0

    # Persistent None past timeout still fails with the original "read nothing" message and zero taps.
    r_blank = CountingRun([])
    w_blank = z.Writer(r_blank, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20 \(read nothing\): slot 20 only"):
        asyncio.run(w_blank._open_slot(blank, grid, 0, "memory", lambda sc: True))
    assert r_blank.reads >= 1 and r_blank.taps == 0


# ── memory plan inference & strict plan guard (Wave 22D parity with Rust resolve_memory) ──

def _write_synthetic_master(tmp: Path) -> Path:
    mdir = tmp / "master"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "produce_hajime_legend.json").write_text(json.dumps({
        "idols": {
            "i_card-fktn-1-001": {
                "id": "i_card-fktn-1-001", "full_name": "藤田ことね【初声】", "plan": "センス",
                "signature_card_id": "p_card-01-ido-1_001", "signature_card_name": "初声ダミー",
            },
            "i_card-fktn-3-000": {
                "id": "i_card-fktn-3-000", "full_name": "藤田ことね【世界一可愛い私】", "plan": "ロジック",
                "signature_card_id": "p_card-02-ido-3_015", "signature_card_name": "よそ見はダメ♪",
            },
            "i_card-kllj-1-001": {
                "id": "i_card-kllj-1-001", "full_name": "葛城リーリヤ【初心】", "plan": "センス",
                "signature_card_id": "p_card-01-ido-1_002", "signature_card_name": "初心ダミー",
            },
            "i_card-kllj-3-000": {
                "id": "i_card-kllj-3-000", "full_name": "葛城リーリヤ【白線】", "plan": "ロジック",
                "signature_card_id": "p_card-02-ido-3_019", "signature_card_name": "もう怖くないから",
            },
            "i_card-hume-1-001": {
                "id": "i_card-hume-1-001", "full_name": "花海佑芽【初陣】", "plan": "センス",
                "signature_card_id": "p_card-01-ido-1_003", "signature_card_name": "初陣ダミー",
            },
            "i_card-hume-2-000": {
                "id": "i_card-hume-2-000", "full_name": "花海佑芽【The Rolling Riceball】", "plan": "ロジック",
                "signature_card_id": "p_card-02-ido-2_083", "signature_card_name": "打倒お姉ちゃん",
            },
            "i_card-hkne-3-000": {
                "id": "i_card-hkne-3-000", "full_name": "倉本千奈【Wonder Scale】", "plan": "センス",
                "signature_card_id": "p_card-01-ido-3_011", "signature_card_name": "センス固有",
            },
            "i_card-shro-3-022": {
                "id": "i_card-shro-3-022", "full_name": "篠澤広【め】", "plan": "アノマリー",
                "signature_card_id": "p_card-03-ido-3_099", "signature_card_name": "アノマリー固有",
            },
        }
    }))
    (mdir / "cards.json").write_text(json.dumps([
        {"id": "p_card-02-act-3_050", "name": "輝くキミへ", "upgrade": 0, "plan": "ロジック"},
        {"id": "p_card-02-men-3_002", "name": "私がスター", "upgrade": 0, "plan": "ロジック"},
        {"id": "p_card-02-men-3_042", "name": "虹色ドリーマー", "upgrade": 0, "plan": "ロジック"},
        {"id": "p_card-00-men-3_005", "name": "仕切り直し", "upgrade": 0, "plan": "フリー"},
        {"id": "p_card-02-act-3_039", "name": "届いて！", "upgrade": 0, "plan": "ロジック"},
        {"id": "p_card-01-men-3_011", "name": "国民的アイドル", "upgrade": 0, "plan": "センス"},
        {"id": "p_card-01-men-3_020", "name": "無自覚チャーム", "upgrade": 0, "plan": "センス"},
        {"id": "p_card-03-men-2_010", "name": "忍耐力", "upgrade": 0, "plan": "アノマリー"},
    ]))
    return mdir


def test_mis_tagged_portrait_fallback_logic_memories_pass_plan_guard(tmp_path):
    mdir = _write_synthetic_master(tmp_path)
    inv_dir = tmp_path / "inventory"
    inv_dir.mkdir()
    (inv_dir / "supports.json").write_text(json.dumps({"supports": [
        {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "plan": "フリー", "level": 40},
        {"id": "s_card-3-0026", "name": "もうっ！　冷たいよ！", "plan": "ロジック", "level": 40},
    ]}))
    # All 4 memories have stale default-R portrait fallback `plan: "センス"` in memories.json,
    # matching Live Run #4 (#35, #38, #116, #121).
    (inv_dir / "memories.json").write_text(json.dumps({"memories": [
        {
            "idx": 35, "idol_card_id": "i_card-fktn-1-001", "idol_name": "藤田ことね【初声】", "plan": "センス",
            "cards": [
                {"id": "p_card-02-act-3_050", "name": "輝くキミへ+", "upgraded": True, "produce": True},
                {"id": "p_card-02-ido-3_015", "name": "よそ見はダメ♪+", "upgraded": True},
            ],
        },
        {
            "idx": 38, "idol_card_id": "i_card-fktn-1-001", "idol_name": "藤田ことね【初声】", "plan": "センス",
            "cards": [
                {"id": "p_card-02-men-3_002", "name": "私がスター", "upgraded": False, "produce": True},
                {"id": "p_card-02-ido-3_015", "name": "よそ見はダメ♪+", "upgraded": True},
            ],
        },
        {
            "idx": 116, "idol_card_id": "i_card-kllj-1-001", "idol_name": "葛城リーリヤ【初心】", "plan": "センス",
            "cards": [
                {"id": "p_card-02-men-3_042", "name": "虹色ドリーマー", "upgraded": False, "produce": True},
                {"id": "p_card-02-ido-3_019", "name": "もう怖くないから+", "upgraded": True},
            ],
        },
        {
            "idx": 121, "idol_card_id": "i_card-hume-1-001", "idol_name": "花海佑芽【初陣】", "plan": "センス",
            "cards": [
                {"id": "p_card-00-men-3_005", "name": "仕切り直し+", "upgraded": True, "produce": True},
                {"id": "p_card-02-ido-2_083", "name": "打倒お姉ちゃん+", "upgraded": True},
            ],
        },
        # No signature card, unanimous Logic exclusive card overrides wrong Anomaly portrait fallback.
        {
            "idx": 52, "idol_card_id": "i_card-shro-3-022", "idol_name": "篠澤広【め】", "plan": "アノマリー",
            "cards": [
                {"id": "p_card-00-men-3_005", "name": "仕切り直し+", "upgraded": True},
                {"id": "p_card-02-act-3_039", "name": "届いて！+", "upgraded": True, "produce": True},
            ],
        },
    ]}))
    rep = tmp_path / "loadout_hakusen.json"
    rep.write_text(json.dumps({
        "idol": "葛城リーリヤ【白線】",
        "plan": "ロジック",
        "preset_slot": 20,
        "supports": [{"id": "s_card-3-0007"}, {"id": "s_card-3-0026"}],
        "memories": [
            {"idx": 35, "plan": "ロジック"},
            {"idx": 38, "plan": "ロジック"},
            {"idx": 116, "plan": "ロジック"},
            {"idx": 121, "plan": "ロジック"},
        ],
    }))
    w = z.load_winner(rep, inv_dir, master_dir=mdir)
    assert [m["plan"] for m in w.memories] == ["ロジック", "ロジック", "ロジック", "ロジック"]
    assert z.plan_problems(w, "ロジック", master_dir=mdir) == []

    # Unanimous plan-exclusive card fallback (no signature card) also resolves to ロジック.
    rep2 = tmp_path / "loadout_cards_only.json"
    rep2.write_text(json.dumps({
        "idol": "葛城リーリヤ【白線】", "plan": "ロジック",
        "supports": [{"id": "s_card-3-0007"}],
        "memories": [{"idx": 52, "plan": "ロジック"}],
    }))
    w2 = z.load_winner(rep2, inv_dir, master_dir=mdir)
    assert w2.memories[0]["plan"] == "ロジック"
    assert z.plan_problems(w2, "ロジック", master_dir=mdir) == []


def test_true_sense_and_anomaly_memories_still_refused_for_logic(tmp_path):
    mdir = _write_synthetic_master(tmp_path)
    inv_dir = tmp_path / "inventory"
    inv_dir.mkdir()
    (inv_dir / "supports.json").write_text(json.dumps({"supports": [
        {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "plan": "フリー", "level": 40},
    ]}))
    (inv_dir / "memories.json").write_text(json.dumps({"memories": [
        {
            "idx": 21, "idol_card_id": "i_card-hkne-3-000", "idol_name": "倉本千奈【Wonder Scale】", "plan": "センス",
            "cards": [
                {"id": "p_card-01-men-3_011", "name": "国民的アイドル+", "upgraded": True, "produce": True},
                {"id": "p_card-01-ido-3_011", "name": "センス固有+", "upgraded": True},
            ],
        },
        {
            "idx": 22, "idol_card_id": "i_card-kllj-3-000", "idol_name": "葛城リーリヤ【白線】", "plan": "ロジック",
            "cards": [
                {"id": "p_card-01-men-3_020", "name": "無自覚チャーム+", "upgraded": True, "produce": True},
            ],
        },
        {
            "idx": 23, "idol_card_id": "i_card-shro-3-022", "idol_name": "篠澤広【め】", "plan": "アノマリー",
            "cards": [
                {"id": "p_card-03-men-2_010", "name": "忍耐力+", "upgraded": True, "produce": True},
                {"id": "p_card-03-ido-3_099", "name": "アノマリー固有+", "upgraded": True},
            ],
        },
    ]}))
    # Even if a loadout report claims plan="ロジック", real センス / アノマリー memories MUST be refused.
    rep = tmp_path / "bad_loadout.json"
    rep.write_text(json.dumps({
        "idol": "葛城リーリヤ【白線】",
        "plan": "ロジック",
        "supports": [{"id": "s_card-3-0007"}],
        "memories": [
            {"idx": 21, "plan": "ロジック"},
            {"idx": 22, "plan": "ロジック"},
            {"idx": 23, "plan": "ロジック"},
        ],
    }))
    w = z.load_winner(rep, inv_dir, master_dir=mdir)
    probs = z.plan_problems(w, "ロジック", master_dir=mdir)
    assert any("memory #21" in p and "センス" in p for p in probs)
    assert any("memory #22" in p and "センス" in p for p in probs)
    assert any("memory #23" in p and "アノマリー" in p for p in probs)


def test_live_hakusen_memories_resolve_to_logic_when_data_present():
    data_dir = Path("/media/gakumas/data")
    loadout_path = data_dir / "produce" / "loadout_hakusen.json"
    inv_dir = data_dir / "inventory"
    master_dir = data_dir / "master"
    if not (loadout_path.is_file() and (inv_dir / "memories.json").is_file() and (master_dir / "cards.json").is_file()):
        pytest.skip("live /media/gakumas/data not present")
    w = z.load_winner(loadout_path, inv_dir, master_dir=master_dir)
    assert len(w.memories) == 4
    assert [m["plan"] for m in w.memories] == ["ロジック", "ロジック", "ロジック", "ロジック"]
    assert z.plan_problems(w, "ロジック", master_dir=master_dir) == []


def test_identify_memory_uses_inferred_plan_and_allows_free_header(tmp_path):
    mdir = _write_synthetic_master(tmp_path)
    inv_mems = [
        {
            "idx": 35, "idol_card_id": "i_card-fktn-1-001", "plan": "センス", "phase": "EndAuditionMid",
            "cards": [
                {"id": "p_card-02-act-3_050", "name": "輝くキミへ+", "upgraded": True, "produce": True},
                {"id": "p_card-02-ido-3_015", "name": "よそ見はダメ♪+", "upgraded": True},
            ],
        },
        {
            "idx": 121, "idol_card_id": "i_card-hume-1-001", "plan": "センス", "phase": "EndAuditionMid",
            "cards": [
                {"id": "p_card-00-men-3_005", "name": "仕切り直し+", "upgraded": True, "produce": True},
                {"id": "p_card-02-ido-2_083", "name": "打倒お姉ちゃん+", "upgraded": True},
            ],
        },
    ]
    w = z.Writer(SimpleNamespace(), ProduceGuard(), "ロジック", master_dir=mdir)
    # Header reading ロジックのみ matches #35 despite stale scraped plan="センス".
    hdr_35 = {
        "ts": 1.0,
        "elements": [
            {"kind": "text", "text": "獲得可能スキルカード", "box": [0.05, 0.20, 0.35, 0.03]},
            {"kind": "text", "text": "中間試験後に獲得", "box": [0.42, 0.20, 0.30, 0.03]},
            {"kind": "text", "text": "輝くキミへ+", "box": [0.05, 0.24, 0.30, 0.03]},
            {"kind": "text", "text": "ロジックのみ", "box": [0.05, 0.28, 0.20, 0.03]},
        ],
    }
    assert asyncio.run(w._identify_memory(hdr_35, inv_mems, lambda t: {"name": t})) == 35
    # Header reading プラン制限なし (フリー) matches #121 (仕切り直し+, plan=ロジック).
    hdr_121 = {
        "ts": 2.0,
        "elements": [
            {"kind": "text", "text": "獲得可能スキルカード", "box": [0.05, 0.20, 0.35, 0.03]},
            {"kind": "text", "text": "中間試験後に獲得", "box": [0.42, 0.20, 0.30, 0.03]},
            {"kind": "text", "text": "仕切り直し+", "box": [0.05, 0.24, 0.30, 0.03]},
            {"kind": "text", "text": "プラン制限なし", "box": [0.05, 0.28, 0.25, 0.03]},
        ],
    }
    assert asyncio.run(w._identify_memory(hdr_121, inv_mems, lambda t: {"name": t})) == 121


def test_produce_play_starts_cleanly_when_already_parked_on_step2_support_20(tmp_path):
    mdir = _write_synthetic_master(tmp_path)
    inv_dir = tmp_path / "inventory"
    inv_dir.mkdir()
    (inv_dir / "supports.json").write_text(json.dumps({"supports": [
        {"id": "s_card-3-0007", "name": "まるで王子様みたいな", "plan": "フリー", "level": 40},
        {"id": "s_card-3-0026", "name": "もうっ！　冷たいよ！", "plan": "ロジック", "level": 40},
    ]}))
    (inv_dir / "memories.json").write_text(json.dumps({"memories": [
        {
            "idx": 35, "idol_card_id": "i_card-fktn-1-001", "idol_name": "藤田ことね【初声】", "plan": "センス",
            "cards": [
                {"id": "p_card-02-act-3_050", "name": "輝くキミへ+", "upgraded": True, "produce": True},
                {"id": "p_card-02-ido-3_015", "name": "よそ見はダメ♪+", "upgraded": True},
            ],
        },
    ]}))
    loadout_path = tmp_path / "produce" / "loadout_hakusen.json"
    loadout_path.parent.mkdir(parents=True, exist_ok=True)
    loadout_path.write_text(json.dumps({
        "idol": "葛城リーリヤ【白線】",
        "plan": "ロジック",
        "preset_slot": 20,
        "supports": [{"id": "s_card-3-0007"}, {"id": "s_card-3-0026"}],
        "memories": [{"idx": 35, "plan": "ロジック"}],
    }))
    step2 = scene("step2-support-20", ts=10.0)
    steps: list[str] = []

    class ParkedRun:
        def __init__(self):
            self.args = {
                "dry_run": "1",
                "scenario": "初",
                "difficulty": "legend",
                "idol": "葛城リーリヤ【白線】",
                "plan": "ロジック",
                "loadout": str(loadout_path),
                "max_steps": "2",
            }
            self.service = SimpleNamespace(
                cfg=SimpleNamespace(data=tmp_path),
                scene_raw=step2,
                publish=lambda *a, **k: None,
            )
            self.ts = 10.0

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            self.ts += 1.0
            s = {**step2, "ts": self.ts}
            self.service.scene_raw = s
            return View.parse(s)

        async def step(self, text, kind="info"):
            steps.append(str(text))

        async def tap(self, *a, **k):
            raise AssertionError("dry_run must not tap")

    r = ParkedRun()
    summary = asyncio.run(produce.produce_play(r))
    assert "plan guard refused" not in summary
    assert any("would equip Challenge P-items" in s for s in steps)
    assert any("would write preset 20 step2_support" in s for s in steps)


def _run6_stop_support_picker_scene(ts: float = 1798008764.947) -> dict:
    """Exact Run #6 step 204 support-card picker scene (`食欲の秋なんです` selected, with
    `スキルカードを選択して削除 Lv40で解放` + `スキルカードサポート：ALすベてのレッスン/確率中`)."""
    return {
        "ts": ts,
        "elements": [
            {"kind": "button", "box": [0.4278, 0.1521, 0.5481, 0.074], "text": "体力回復7 Lv20で解放", "state": "dim"},
            {"kind": "button", "box": [0.4278, 0.2354, 0.5481, 0.074], "text": "スキルカードを選択して削除 Lv40で解放", "state": "dim"},
            {"kind": "button", "box": [0.0241, 0.2646, 0.3815, 0.0448], "text": "ごちそうさまでした", "state": "secondary"},
            {"kind": "button", "box": [0.0204, 0.3198, 0.9593, 0.0458], "text": "スキルカードサポート：ALすベてのレッスン/確率中", "state": "secondary"},
            {"kind": "button", "box": [0.7593, 0.4969, 0.1963, 0.025], "text": "一致", "state": "primary"},
            {"kind": "button", "box": [0.6574, 0.7104, 0.3093, 0.1042], "text": "プラン適正", "state": "secondary"},
            {"kind": "button", "box": [0.0407, 0.8094, 0.2537, 0.0448], "text": "国 編成詳細", "state": "secondary"},
            {"kind": "button", "box": [0.6333, 0.8229, 0.1926, 0.0292], "text": "Lv", "state": "dim"},
            {"kind": "icon", "box": [0.8889, 0.7698, 0.0685, 0.074], "text": "JE"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "決定", "state": "primary"},
            {"kind": "text", "box": [0.1981, 0.0219, 0.1278, 0.024], "text": "ボーカル"},
            {"kind": "text", "box": [0.4093, 0.025, 0.0926, 0.0187], "text": "ダンス"},
            {"kind": "text", "box": [0.5759, 0.024, 0.1444, 0.0208], "text": "ビジュアル"},
            {"kind": "text", "box": [0.8407, 0.0229, 0.0667, 0.0229], "text": "体力"},
            {"kind": "text", "box": [0.0315, 0.124, 0.2722, 0.024], "text": "食欲の秋なんです"},
            {"kind": "text", "box": [0.0407, 0.1573, 0.0741, 0.024], "text": "獲得"},
            {"kind": "text", "box": [0.4463, 0.399, 0.1074, 0.0312], "text": "1/2"},
            {"kind": "text", "box": [0.15, 0.4969, 0.1889, 0.025], "text": "プラン不一致"},
            {"kind": "text", "box": [0.4556, 0.4969, 0.1889, 0.025], "text": "プラン不一致"},
            {"kind": "text", "box": [0.7611, 0.4969, 0.1574, 0.025], "text": "プラン不ー"},
            {"kind": "text", "box": [0.4611, 0.6042, 0.1833, 0.024], "text": "プラン不ー致"},
            {"kind": "text", "box": [0.2241, 0.8906, 0.213, 0.0281], "text": "キャンセル"},
        ],
    }


def test_run6_step204_support_picker_not_dangerous_and_recovers_via_cancel():
    from gk.agent import inventory as inv

    raw = _run6_stop_support_picker_scene()
    guard = ProduceGuard()
    rep = guard.classify(inv.mask_chrome(raw))
    assert not rep.dangerous, f"expected safe support_picker, got {rep.matches}"

    assert z.support_header_name(raw) == "食欲の秋なんです"
    assert z.list_band(raw) is not None
    cancel, confirm = z.picker_footer_buttons(raw)
    assert cancel is not None and cancel.text == "キャンセル"
    assert confirm is not None and confirm.text == "決定"

    # Parked recovery: produce-play classifies this screen as setup_wizard/support_picker and plans キャンセル.
    v = View.parse(raw)
    info = produce.inspect_produce_screen(v)
    assert info.kind == "setup_wizard"
    assert info.setup_step == "support_picker"

    st = produce.ProduceState(run_id="run6-stop", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    step_report = produce.scout_scene(raw, state=st, guard=guard)
    assert step_report["screen"] == "setup_wizard"
    assert (step_report.get("recommendation") or {}).get("action") == "cancel_setup_picker"
    planned = step_report.get("planned_tap") or {}
    assert planned.get("label") == "キャンセル"
    guard.check_tap(raw, planned["label"], planned.get("reason") or "")

    # Guard must still hard-block if a real dialog or permanent destructive text appears on the same screen.
    bad_dialog = {**raw, "elements": [*raw["elements"], {"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.4], "text": "確認"}]}
    assert guard.classify(bad_dialog).dangerous or any(e["kind"] == "dialog" for e in bad_dialog["elements"])
    bad_convert = {**raw, "elements": [*raw["elements"], {"kind": "button", "box": [0.05, 0.72, 0.25, 0.05], "text": "サポート変換"}]}
    assert guard.classify(bad_convert).dangerous


def test_tile_badges_ignores_cross_row_icon_box_from_row_below():
    """Live Run #6 seq=1215 (`scene-380.png`) & seq=1204 (`scene-374.png`): perception's round-icon detector
    merged the bottom-right corner icon of `いつも頑張ってるね。` (row 2 col 2) with the red `プラン不ー致`
    ribbon of `会長、準備は万端です` (row 3 col 2), creating a tall `icon` box whose centre landed inside
    `いつも頑張ってるね。` and caused slot20 to skip it."""
    s = {
        "elements": [
            # Genuine top-edge badges on row 1 col 1 and row 2 col 0
            {"kind": "button", "box": [0.452, 0.472, 0.196, 0.025], "text": "プラン不一致"},
            {"kind": "text", "box": [0.154, 0.579, 0.185, 0.024], "text": "プラン不ー致"},
            # Bogus cross-row `icon` box spanning from row 2 col 2 (0.579..0.673) into row 3 col 2 (0.686..0.780)
            {"kind": "icon", "box": [0.765, 0.614, 0.187, 0.096], "text": "プラン不ー致"},
            # Genuine top-edge badge on row 3 col 0
            {"kind": "button", "box": [0.144, 0.686, 0.197, 0.026], "text": "プラン不ー致"},
        ],
    }
    row1_col1 = (0.352, 0.472, 0.648, 0.566)
    row2_col0 = (0.044, 0.579, 0.341, 0.673)
    row2_col2_itsumo = (0.659, 0.579, 0.956, 0.673)
    assert z.tile_badges(s, row1_col1) == {"プラン不一致"}
    assert z.tile_badges(s, row2_col0) == {"プラン不一致"}
    assert z.tile_badges(s, row2_col2_itsumo) == set()


def test_slot_is_empty_ignores_populated_card_plus_and_noise():
    """Run #9 regression: a populated memory slot can emit `+` / `×` from the upgraded card thumbnail on the
    right side of the cell or alongside rank/HIF badges. Only a centered empty-slot marker with no other
    populated-slot elements may classify the slot as empty."""
    base = scene("step3-memory-5")
    g = z.setup_slot_grid(base, memory=True)
    assert g is not None
    x0, y0, x1, y1 = g.cells[2]
    w, h = x1 - x0, y1 - y0

    # Off-center `+` on the right-hand card thumbnail alone (no other OCR text read in slot 3)
    only_right_plus = {
        "elements": [
            e for e in base["elements"]
            if not (x0 <= e["box"][0] + e["box"][2] / 2 <= x1 and y0 <= e["box"][1] + e["box"][3] / 2 <= y1)
        ] + [
            {"kind": "text", "box": [x1 - 0.12 * w, y0 + 0.42 * h, 0.06 * w, 0.12 * h], "text": "+"},
        ]
    }
    assert z.slot_is_empty(only_right_plus, g, 2) is False

    # Centered `×` noise alongside a populated rank badge `SS`
    centered_with_badge = {
        "elements": [
            e for e in base["elements"]
            if not (x0 <= e["box"][0] + e["box"][2] / 2 <= x1 and y0 <= e["box"][1] + e["box"][3] / 2 <= y1)
        ] + [
            {"kind": "text", "box": [x0 + 0.05 * w, y0 + 0.05 * h, 0.12 * w, 0.18 * h], "text": "SS"},
            {"kind": "icon", "box": [x0 + 0.45 * w, y0 + 0.42 * h, 0.10 * w, 0.16 * h], "text": "×"},
        ]
    }
    assert z.slot_is_empty(centered_with_badge, g, 2) is False

    # Genuine empty slot (only centered `+` marker) still returns True
    empty_s = scene("step3-memory-20-empty")
    empty_g = z.setup_slot_grid(empty_s, memory=True)
    assert empty_g is not None
    assert [z.slot_is_empty(empty_s, empty_g, i) for i in range(4)] == [True, True, True, True]


def _run9_parked_memory_picker_scene(ts: float = 1798052240.0) -> dict:
    """Run #9 parked memory picker for slot 3 (`#115 シュプレヒコール+` already equipped, `決定` dim)."""
    return {
        "ts": ts,
        "elements": [
            {"kind": "button", "box": [0.3278, 0.2135, 0.2315, 0.026], "text": "センスのみ", "state": "secondary"},
            {"kind": "icon", "box": [0.1148, 0.651, 0.1463, 0.099], "text": "編成詳細", "state": ""},
            {"kind": "button", "box": [0.0741, 0.7792, 0.8519, 0.0583], "text": "本日残り3回 所持メモリー レンタル", "state": "secondary"},
            {"kind": "button", "box": [0.1278, 0.875, 0.3537, 0.0625], "text": "メキャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5185, 0.875, 0.3556, 0.0625], "text": "決定", "state": "dim"},
            {"kind": "text", "box": [0.0611, 0.1396, 0.3352, 0.0208], "text": "獲得可能スキルカード"},
            {"kind": "text", "box": [0.4315, 0.1417, 0.1852, 0.025], "text": "開始時に獲得"},
            {"kind": "text", "box": [0.2741, 0.1719, 0.3481, 0.0271], "text": "シュプレヒコール+"},
            {"kind": "text", "box": [0.4463, 0.4, 0.1056, 0.0312], "text": "1/2"},
            {"kind": "text", "box": [0.7944, 0.6865, 0.1574, 0.025], "text": "プラン適正"},
        ],
    }


def test_write_memories_cancels_when_confirm_is_dim(tmp_path):
    """Run #9 regression: when `write_memories` opens a slot that already has the target memory equipped
    (`決定` is `state='dim'`), it must tap `キャンセル` cleanly instead of tapping disabled `決定`."""
    step3 = scene("step3-memory-20-empty")
    picker = _run9_parked_memory_picker_scene()

    class DimConfirmRun:
        def __init__(self):
            self.current = step3
            self.ts = 1.0
            self.tapped_at = 0.0
            self.taps: list[str] = []
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path))

        async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
            self.ts += 1.0
            s = {**self.current, "ts": self.ts}
            self.service.scene_raw = s
            return View.parse(s)

        async def step(self, text, kind="info"):
            pass

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)
            assert el.text != "決定", "must not tap disabled 決定 (state='dim')"
            if el.text.startswith("memory"):
                self.current = picker
            elif "キャンセル" in el.text:
                self.current = step3

        async def frame(self):
            import numpy as np
            return np.zeros((960, 540, 3), np.uint8)

    r = DimConfirmRun()
    w = z.Writer(r, ProduceGuard(), "センス")
    m115 = {
        "idx": 115,
        "plan": "センス",
        "phase": "ProduceStart",
        "cards": [{"name": "シュプレヒコール+", "upgraded": True, "produce": True}],
        "abilities": [],
    }
    asyncio.run(w.write_memories(step3, [m115], [m115], lambda name: {"name": name}))
    assert "決定" not in r.taps
    assert any("キャンセル" in t for t in r.taps)


def test_write_supports_cancels_when_confirm_is_dim(tmp_path):
    """When `write_supports` opens a slot that already has the target support equipped (`決定` is `state='dim'`),
    it must tap `キャンセル` cleanly instead of tapping disabled `決定`."""
    step2 = scene("step2-support-20")
    raw_picker = scene("support-picker")
    dim_picker = {
        **raw_picker,
        "elements": [
            {**e, "state": "dim"} if e.get("text") == "決定" else e
            for e in raw_picker["elements"]
        ],
    }
    # Make slot 1 look empty during scan so `write_supports` enters the write loop for slot 1.
    g = z.setup_slot_grid(step2, memory=False)
    assert g is not None
    x0, y0, x1, y1 = g.cells[0]
    step2_empty1 = {
        **step2,
        "elements": [
            *step2["elements"],
            {"kind": "button", "box": [(x0 + x1) / 2 - 0.02, (y0 + y1) / 2 - 0.02, 0.04, 0.04], "text": "+", "state": "secondary"},
        ],
    }

    class DimSupportRun:
        def __init__(self):
            self.current = step2_empty1
            self.ts = 1.0
            self.tapped_at = 0.0
            self.taps: list[str] = []
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path))

        async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
            self.ts += 1.0
            s = {**self.current, "ts": self.ts}
            self.service.scene_raw = s
            return View.parse(s)

        async def step(self, text, kind="info"):
            pass

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)
            assert el.text != "決定", "must not tap disabled 決定 (state='dim')"
            if el.text.startswith("support"):
                self.current = dim_picker
            elif "キャンセル" in el.text:
                self.current = step2

        async def frame(self):
            import numpy as np
            return np.zeros((960, 540, 3), np.uint8)

    r = DimSupportRun()
    w = z.Writer(r, ProduceGuard(), "センス")
    target = {"id": "s_card-3-0001", "name": "こいつらめんどくさ", "plan": "センス"}
    asyncio.run(w.write_supports(step2_empty1, [target], lambda name: target if "めんどくさ" in name else None))
    assert "決定" not in r.taps
    assert any("キャンセル" in t for t in r.taps)


def test_run9_parked_memory_picker_recovers_via_cancel():
    """Starting `produce-play` from the live parked Run #9 `所持メモリー` picker (`メキャンセル` active, `決定` dim)
    classifies as `setup_wizard/memory_picker` and cleanly taps `メキャンセル` (never disabled `決定`)."""
    raw = _run9_parked_memory_picker_scene()
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="run9-parked",
        scenario="初",
        difficulty="legend",
        idol="",
        plan="センス",
        dry_run=False,
        target_preset=20,
    )
    rep = produce.scout_scene(raw, state=st, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["recommendation"] == {"action": "cancel_setup_picker", "step": "memory_picker"}
    planned = rep.get("planned_tap") or {}
    assert "キャンセル" in (planned.get("label") or "")
    assert planned.get("label") != "決定"
    guard.check_tap(raw, planned["label"], planned.get("reason") or "")


# ── 2026-12-25 Wave 44C regression: 2.サポート選択 with all 3 Challenge P-items equipped (合計+60 / ④20) ──

# Exact perception elements from the live parked Run #13 `2.サポート選択` scene (`通常·SPL ッスン上限 合計+60`).
_X11_STEP2_EQUIPPED_CHALLENGE_20261225 = {
    "ts": 1798196619.1175866,
    "elements": [
        {"kind": "button", "box": [0.0556, 0.0208, 0.2667, 0.0333], "text": "2.サポート選択", "state": "dim"},
        {"kind": "button", "box": [0.2593, 0.4552, 0.2741, 0.0844], "text": "通常·SPL ッスン上限 合計+60", "state": "primary"},
        {"kind": "button", "box": [0.0333, 0.5083, 0.1759, 0.0292], "text": "三20/20", "state": "dim"},
        {"kind": "icon", "box": [0.7037, 0.4708, 0.0889, 0.0604], "text": "④20"},
        {"kind": "text", "box": [0.5815, 0.5094, 0.0759, 0.0219], "text": "④20"},
        {"kind": "text", "box": [0.8481, 0.5094, 0.0778, 0.0219], "text": "④20"},
        {"kind": "tile", "box": [0.8278, 0.4646, 0.1167, 0.0656], "class": "item"},
        {"kind": "button", "box": [0.6667, 0.6583, 0.2963, 0.0938], "text": "レンタルのみ", "state": "dim"},
        {"kind": "button", "box": [0.5519, 0.7604, 0.163, 0.0312], "text": "リセット", "state": "secondary"},
        {"kind": "button", "box": [0.7444, 0.7604, 0.2148, 0.0312], "text": "おまかせ", "state": "secondary"},
        {"kind": "button", "box": [0.3222, 0.8042, 0.3574, 0.0802], "text": "次", "state": "dim"},
        {"kind": "text", "box": [0.0352, 0.7667, 0.2981, 0.0208], "text": "サポートカード編成 20"},
    ],
}


def test_challenge_panel_detects_equipped_slots_from_scene_and_frame():
    """Wave 44C: `2.サポート選択` with 3 already-equipped `+20` Challenge P-items (`合計+60`, OCR `④20`)
    must resolve all 3 slot centres via both scene badges/tiles and frame fallback (scale-free)."""
    p = z.challenge_panel(_X11_STEP2_EQUIPPED_CHALLENGE_20261225)
    assert p is not None and p.total == 60
    xs = [x for x, _ in p.slots]
    ys = [y for _, y in p.slots]
    assert 0.60 < xs[0] < 0.64 and 0.73 < xs[1] < 0.77 and 0.86 < xs[2] < 0.90
    assert all(abs(y - p.anchor.cy) < 1e-6 for y in ys)

    # Also accepts `↑30` / `+30` / `④30` badge variants without folding `④` via NFKC.
    equipped_30 = {
        "ts": 2.0,
        "elements": [
            {"kind": "button", "box": [0.2593, 0.4552, 0.2741, 0.0844], "text": "通常・SPレッスン上限 合計+90", "state": "primary"},
            {"kind": "text", "box": [0.5815, 0.5094, 0.0759, 0.0219], "text": "↑30"},
            {"kind": "icon", "box": [0.7037, 0.4708, 0.0889, 0.0604], "text": "+30"},
            {"kind": "text", "box": [0.8481, 0.5094, 0.0778, 0.0219], "text": "④30"},
        ],
    }
    p30 = z.challenge_panel(equipped_30)
    assert p30 is not None and p30.total == 90
    assert [round(x, 2) for x, _ in p30.slots] == [0.62, 0.75, 0.89]

    # When OCR misses all equipped badges, `challenge_slots_from_frame` recovers the 3 bright-framed tiles.
    anchor_only = {
        "ts": 3.0,
        "elements": [
            {"kind": "button", "box": [0.2593, 0.4552, 0.2741, 0.0844], "text": "通常·SPL ッスン上限 合計+60", "state": "primary"},
        ],
    }
    assert z.challenge_panel(anchor_only) is None

    # Synthetic bright-framed equipped tiles (deterministic at 1x and 2x scale, independent of /tmp).
    import numpy as np
    synth = np.full((960, 540, 3), 90, dtype=np.uint8)
    for x0_px in (304, 376, 448):
        synth[445:508, x0_px:x0_px + 60] = 160
        synth[445:452, x0_px:x0_px + 60] = 240  # bright white top & bottom frame of equipped item tile
        synth[501:508, x0_px:x0_px + 60] = 240
    for scale in (1, 2):
        f = synth if scale == 1 else cv2.resize(synth, (synth.shape[1] * scale, synth.shape[0] * scale))
        p_synth = z.challenge_panel(anchor_only, f)
        assert p_synth is not None and p_synth.total == 60
        xs_synth = [x * 540 for x, _ in p_synth.slots]
        assert abs(xs_synth[0] - 334) < 6 and abs(xs_synth[1] - 406) < 6 and abs(xs_synth[2] - 478) < 6


# ── 2026-12-25 Wave 44D regression: Run #13 Ume step3_memory header page 1/2 timeout & parked recovery ──

# Exact perception elements from the live parked Run #13 Ume `所持メモリ` scene (`GET /api/scene`, 2026-12-25).
_X11_MEMORY_PICKER_UME_20261225 = {
    "ts": 1798198173.05657,
    "elements": [
        {"kind": "button", "box": [0.3333, 0.2135, 0.2259, 0.026], "text": "ロジックのみ", "state": "dim"},
        {"kind": "icon", "box": [0.4593, 0.4813, 0.1, 0.076], "text": "A"},
        {"kind": "icon", "box": [0.6444, 0.6062, 0.1222, 0.1083], "text": "S 開"},
        {"kind": "button", "box": [0.7407, 0.6854, 0.2241, 0.0323], "text": "プラン適正", "state": "secondary"},
        {"kind": "button", "box": [0.0741, 0.7792, 0.4333, 0.0583], "text": "所持メモリ", "state": "secondary"},
        {"kind": "button", "box": [0.5074, 0.7792, 0.4185, 0.0583], "text": "レンタル", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3574, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "決定", "state": "primary"},
        {"kind": "text", "box": [0.2, 0.024, 0.1259, 0.0208], "text": "ボーカル"},
        {"kind": "text", "box": [0.4111, 0.025, 0.0907, 0.0187], "text": "ダンス"},
        {"kind": "text", "box": [0.5796, 0.026, 0.1407, 0.0177], "text": "ビジュアル"},
        {"kind": "text", "box": [0.8426, 0.025, 0.063, 0.0198], "text": "体力"},
        {"kind": "text", "box": [0.2167, 0.0406, 0.1593, 0.025], "text": "105-10"},
        {"kind": "text", "box": [0.4056, 0.0385, 0.1426, 0.0292], "text": "192-5"},
        {"kind": "text", "box": [0.6019, 0.0396, 0.0926, 0.0271], "text": "167"},
        {"kind": "text", "box": [0.8426, 0.05, 0.0648, 0.025], "text": "44"},
        {"kind": "text", "box": [0.1926, 0.0677, 0.1333, 0.0208], "text": "33.3%"},
        {"kind": "text", "box": [0.3833, 0.0677, 0.1352, 0.0208], "text": "31.9%"},
        {"kind": "text", "box": [0.5796, 0.0698, 0.1889, 0.0177], "text": "19.9%-0.7"},
        {"kind": "text", "box": [0.0574, 0.1375, 0.3426, 0.026], "text": "獲得可能スキルカード"},
        {"kind": "text", "box": [0.4315, 0.1417, 0.1852, 0.025], "text": "開始時に獲得"},
        {"kind": "text", "box": [0.2722, 0.1698, 0.1574, 0.0323], "text": "手拍子+"},
        {"kind": "text", "box": [0.4074, 0.251, 0.5056, 0.024], "text": "好印象の235％分パラメータ上昇"},
        {"kind": "text", "box": [0.2815, 0.2792, 0.2259, 0.024], "text": "レッスン中1回"},
        {"kind": "text", "box": [0.4463, 0.4, 0.1074, 0.0302], "text": "1/2"},
        {"kind": "text", "box": [0.3556, 0.5427, 0.1222, 0.0208], "text": "05"},
        {"kind": "text", "box": [0.8574, 0.5792, 0.0963, 0.0219], "text": "編成中"},
        {"kind": "text", "box": [0.1148, 0.651, 0.0556, 0.0198], "text": "5"},
        {"kind": "text", "box": [0.3537, 0.6479, 0.1222, 0.024], "text": "05"},
        {"kind": "text", "box": [0.0611, 0.7271, 0.0333, 0.0167], "text": "国"},
        {"kind": "text", "box": [0.1148, 0.7219, 0.1463, 0.0281], "text": "編成詳細"},
        {"kind": "text", "box": [0.5333, 0.7292, 0.1704, 0.025], "text": "ī プロデュ"},
        {"kind": "text", "box": [0.737, 0.776, 0.1926, 0.024], "text": "本日残り3回"},
        {"kind": "tile", "box": [0.063, 0.175, 0.2, 0.1125], "text": "手拍子"},
    ],
}

_X11_MEMORY_PICKER_UME_PAGE2_20261225 = {
    "ts": 1798198058.5954974,
    "elements": [
        {"kind": "button", "box": [0.0241, 0.1354, 0.4704, 0.0781], "text": "【ロジック専用】1次オ- ディション開始時、50％ の確率でやる気+2", "state": "secondary"},
        {"kind": "button", "box": [0.5037, 0.1354, 0.4704, 0.0781], "text": "発動不可 【ロジック専用】2次オ- ディション開始時、50％ の確率で 好印象+3", "state": "secondary"},
        {"kind": "button", "box": [0.0241, 0.2177, 0.4704, 0.0792], "text": "ビジュアルパラメータボー ナス+2.1%", "state": "secondary"},
        {"kind": "text", "box": [0.2, 0.024, 0.1259, 0.0208], "text": "ボーカル"},
        {"kind": "text", "box": [0.4111, 0.025, 0.0907, 0.0187], "text": "ダンス"},
        {"kind": "text", "box": [0.4481, 0.4, 0.1037, 0.0302], "text": "2/2"},
        {"kind": "button", "box": [0.0741, 0.7792, 0.4333, 0.0583], "text": "所持メモリ", "state": "secondary"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3574, 0.0625], "text": "×キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "決定", "state": "primary"},
    ],
}


def test_run13_ume_memory_picker_header_page_predicates_timeout_and_parked_recovery():
    """Wave 44D: replay the live parked Run #13 Ume `所持メモリ` scene (header page `1/2`, `手拍子+`).
    Verifies header-page predicates (including OCR-dropped heading fallback), full 12 s timeout in
    `_identify_memory` on both page 2 and page 1 reads, and clean parked-picker recovery via `×キャンセル`."""
    raw_p1 = _X11_MEMORY_PICKER_UME_20261225
    raw_p2 = _X11_MEMORY_PICKER_UME_PAGE2_20261225

    assert z.memory_header(raw_p1) == {
        "card": "手拍子+",
        "upgraded": True,
        "phase": "ProduceStart",
        "plan": "ロジック",
    }
    assert z.is_header_page_1(raw_p1) is True
    assert z.is_header_page_2(raw_p1) is False
    assert z.is_header_page_1(raw_p2) is False
    assert z.is_header_page_2(raw_p2) is True

    # Even if OCR misses 「獲得可能スキルカード」, explicit `1/2` still satisfies `is_header_page_1`.
    p1_no_heading = {
        **raw_p1,
        "elements": [e for e in raw_p1["elements"] if "獲得可能" not in (e.get("text") or "")],
    }
    assert z.memory_header(p1_no_heading) is None
    assert z.is_header_page_1(p1_no_heading) is True

    # `_identify_memory` uses HEADER_PAGE_TIMEOUT_S (>= 12 s) for both page 2 and page 1 flips.
    assert z.HEADER_PAGE_TIMEOUT_S >= 12.0
    read_calls: list[tuple[str, float]] = []
    taps: list[str] = []

    class HeaderFlipRun:
        tapped_at = 0.0
        service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def tap(self, el, why, point=None):
            taps.append(el.text)

    w = z.Writer(HeaderFlipRun(), ProduceGuard(), "ロジック")
    responses = [raw_p2, raw_p1]

    async def fake_read(want=lambda s: True, what="the screen", allow_dialog=False, timeout=12.0):
        read_calls.append((what, timeout))
        sc = responses.pop(0)
        assert want(sc), f"predicate failed for {what}"
        return sc

    w.read = fake_read  # type: ignore[method-assign]
    inv_mems = [
        {
            "idx": 10, "plan": "ロジック", "phase": "ProduceStart",
            "cards": [{"name": "手拍子+", "upgraded": True, "produce": True}],
            "abilities": [{"text": "【ロジック専用】1次オーディション開始時、50%の確率でやる気+2"}],
        },
        {
            "idx": 11, "plan": "ロジック", "phase": "ProduceStart",
            "cards": [{"name": "手拍子+", "upgraded": True, "produce": True}],
            "abilities": [{"text": "ボーカルパラメータボーナス+2.1%"}],
        },
    ]
    matched = asyncio.run(w._identify_memory(raw_p1, inv_mems, lambda name: {"name": name}))
    assert matched == 10
    assert taps == ["›", "‹"]
    assert read_calls == [("header page 2", z.HEADER_PAGE_TIMEOUT_S), ("header page 1", z.HEADER_PAGE_TIMEOUT_S)]

    # Parked-picker recovery: `produce-play` resumes cleanly by cancelling the parked `所持メモリ` picker.
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="run13-ume-parked",
        scenario="初",
        difficulty="legend",
        idol="花海佑芽【The Rolling Riceball】",
        plan="ロジック",
        dry_run=False,
        target_preset=20,
    )
    fake_run = SimpleNamespace(service=SimpleNamespace(scene_raw=raw_p1))
    rep = asyncio.run(produce._scout_live_scene(fake_run, View.parse(raw_p1), st, 9, guard))
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "memory_picker"
    assert rep["recommendation"] == {"action": "cancel_setup_picker", "step": "memory_picker"}
    assert not rep.get("target_unreadable")
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == "×キャンセル"
    assert 0.20 < tap["point"][0] < 0.36 and 0.87 < tap["point"][1] < 0.94
    guard.check_tap(raw_p1, tap["label"], tap["reason"])


# ── 2026-12-26 Wave 52A regression: mixed button+text Challenge rows + icon title (Live Run #14) ──

# Exact perception payload from /tmp/run14_agitato_scene.json (seq=172885, 葛城リーリヤ【Agitato】).
_X11_CHALLENGE_PICKER_MIXED_20261226 = {
    "ts": 1798267530.2113793,
    "elements": [
        {"kind": "button", "box": [0.6741, 0.0406, 0.0944, 0.0531], "text": "▼", "score": 0.512, "state": "secondary"},
        {"kind": "button", "box": [0.0, 0.1292, 1.0, 0.0917], "text": "チャレンジ アアイテム ④30 0 ④30 30 合計④）+90 通常・SPレッスン上限", "score": 0.969, "state": "primary"},
        {"kind": "icon", "box": [0.3185, 0.1469, 0.337, 0.1115], "text": "ボイスレコーダー", "score": 0.989},
        {"kind": "button", "box": [0.7926, 0.4677, 0.1481, 0.0312], "text": "外す", "score": 0.962, "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.5625, 0.8889, 0.0833], "text": "ボーカル上昇 通常・SPレッス上限 0 ライバルのスコア +30", "score": 0.674, "state": "secondary"},
        {"kind": "text", "box": [0.2537, 0.6781, 0.1241, 0.0219], "text": "ダンス上昇", "score": 0.962},
        {"kind": "text", "box": [0.6944, 0.6729, 0.2389, 0.0198], "text": "通常・SPレッス上限", "score": 0.936},
        {"kind": "text", "box": [0.2519, 0.7094, 0.1907, 0.024], "text": "ライバルのスコア", "score": 0.986},
        {"kind": "text", "box": [0.8056, 0.7063, 0.0852, 0.0229], "text": "+30", "score": 0.993},
        {"kind": "text", "box": [0.2537, 0.7802, 0.1667, 0.0219], "text": "ピュアル上昇", "score": 0.829},
        {"kind": "text", "box": [0.6963, 0.7771, 0.237, 0.0177], "text": "通常・SPレッスン上限", "score": 0.957},
        {"kind": "text", "box": [0.2519, 0.8115, 0.1907, 0.024], "text": "ライバルのスコア", "score": 0.986},
        {"kind": "text", "box": [0.8037, 0.8083, 0.087, 0.0229], "text": "+30", "score": 0.994},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "キャンセル", "score": 1.0, "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.3519, 0.0583], "text": "決定", "score": 0.965, "state": "primary"},
        {"kind": "text", "box": [0.1407, 0.0208, 0.1185, 0.0281], "text": "Agitato", "score": 0.996},
        {"kind": "text", "box": [0.1426, 0.0406, 0.2944, 0.0354], "text": "葛城リーリヤ", "score": 0.946},
        {"kind": "text", "box": [0.3352, 0.2615, 0.1481, 0.0219], "text": "【高難易度】", "score": 0.998},
        {"kind": "text", "box": [0.3222, 0.2833, 0.563, 0.024], "text": "スキルカード獲得時、所持スキルカードが17", "score": 0.993},
        {"kind": "text", "box": [0.3204, 0.3042, 0.1889, 0.0271], "text": "枚以上の場合、", "score": 0.984},
        {"kind": "text", "box": [0.3426, 0.3271, 0.2648, 0.026], "text": "ボーカ上昇+15", "score": 0.841},
        {"kind": "text", "box": [0.3444, 0.3521, 0.3889, 0.024], "text": "ライバルのスコアが8％増加", "score": 0.984},
        {"kind": "text", "box": [0.3426, 0.374, 0.3185, 0.026], "text": "(プロデュース中5回)", "score": 0.95},
        {"kind": "text", "box": [0.3222, 0.4156, 0.3, 0.024], "text": "通常・SPレッスン上限", "score": 0.924},
        {"kind": "text", "box": [0.7815, 0.4135, 0.0981, 0.026], "text": "+30", "score": 0.987},
        {"kind": "text", "box": [0.0519, 0.4719, 0.3926, 0.024], "text": "チャレンジPアイテム選択", "score": 0.992},
        {"kind": "text", "box": [0.2611, 0.5125, 0.1667, 0.0135], "text": "ライハルのスコン", "score": 0.821},
        {"kind": "text", "box": [0.8222, 0.5094, 0.0685, 0.0156], "text": "ZU", "score": 0.608},
    ],
}


def test_challenge_picker_mixed_button_and_text_rows_and_icon_title_wave52a():
    import numpy as np

    cp = z.challenge_picker(_X11_CHALLENGE_PICKER_MIXED_20261226)
    assert cp is not None
    # Detail-panel title emitted as `kind="icon"` is recognised instead of falling through to description text.
    assert cp["selected"] == "ボイスレコーダー"
    assert cp["selected_text"] == "ボイスレコーダー"
    # All 3 visible rows are recovered: the highlighted `button` row + the 2 unselected `text` rows below it.
    assert len(cp["rows"]) == 3
    ys = [r.cy for r in cp["rows"]]
    assert 0.58 < ys[0] < 0.63
    assert 0.68 < ys[1] < 0.73
    assert 0.78 < ys[2] < 0.83
    assert "ボーカル" in cp["rows"][0].text
    assert "ダンス" in cp["rows"][1].text
    assert "ピュアル" in cp["rows"][2].text

    # `_select_challenge` taps row 2 (ダンス上昇) and verifies ポータブルスピーカー even when its title is `kind="icon"`.
    row_names = ["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"]

    def _with_icon_title(title: str, ts: float) -> dict:
        els = [
            ({**e, "text": title} if e.get("kind") == "icon" and e.get("text") == "ボイスレコーダー" else dict(e))
            for e in _X11_CHALLENGE_PICKER_MIXED_20261226["elements"]
        ]
        return {"ts": ts, "elements": els}

    class MixedPickerRun:
        def __init__(self):
            self.ts = 10.0
            self.tapped_at = 0.0
            self.selected = "ボイスレコーダー"
            self.taps: list[tuple[float, float]] = []
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))
            self.args = {}

        def _raw(self) -> dict:
            self.ts += 1.0
            sc = _with_icon_title(self.selected, self.ts)
            self.service.scene_raw = sc
            return sc

        async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
            return View.parse(self._raw())

        async def tap(self, el, why, point=None):
            self.taps.append(point)
            _, y = point
            idx = min(range(len(ys)), key=lambda i: abs(ys[i] - y))
            self.selected = row_names[idx]

        async def wheel(self, *a, **k):
            pass

        async def frame(self):
            return np.zeros((960, 540, 3), np.uint8)

    run = MixedPickerRun()
    w = z.Writer(run, ProduceGuard(), "センス")
    hit = asyncio.run(w._select_challenge(_X11_CHALLENGE_PICKER_MIXED_20261226, "ポータブルスピーカー"))
    hit_cp = z.challenge_picker(hit)
    assert hit_cp is not None
    assert hit_cp["selected"] == "ポータブルスピーカー"
    assert any(0.68 < y < 0.73 for _, y in run.taps)

    # Parked-modal recovery: fresh `produce` on this exact parked `チャレンジPアイテム選択` cancels cleanly.
    guard = ProduceGuard()
    st = produce.ProduceState(
        run_id="run14-agitato-parked",
        scenario="初",
        difficulty="legend",
        idol="葛城リーリヤ【Agitato】",
        plan="センス",
        dry_run=False,
        target_preset=20,
    )
    fake_run = SimpleNamespace(service=SimpleNamespace(scene_raw=_X11_CHALLENGE_PICKER_MIXED_20261226))
    rep = asyncio.run(
        produce._scout_live_scene(fake_run, View.parse(_X11_CHALLENGE_PICKER_MIXED_20261226), st, 1, guard)
    )
    assert rep["screen"] == "setup_wizard"
    assert rep["parsed"]["step"] == "challenge_item_picker"
    assert rep["recommendation"] == {"action": "cancel_setup_picker", "step": "challenge_item_picker"}
    assert not rep.get("target_unreadable")
    tap = rep["planned_tap"]
    assert tap is not None and tap["label"] == "キャンセル"
    assert 0.25 < tap["point"][0] < 0.36 and 0.88 < tap["point"][1] < 0.93
    guard.check_tap(_X11_CHALLENGE_PICKER_MIXED_20261226, tap["label"], tap["reason"])


# ── 2026-12-27 Wave 58D: zero-score-loss Setup speedup tests ──


def test_memory_thumbnail_reference_plus_fallback_wave58d(tmp_path):
    """Wave 58D: `memory_thumbnail.reference()` falls back to `name.rstrip('+＋')` when exact name is absent,
    while preserving exact matches first and returning None for unknown cards."""
    import numpy as np
    from gk.agent import memory_thumbnail as mt

    root = tmp_path / "zukan"
    icons = root / "icons" / "card"
    icons.mkdir(parents=True)
    (root / "zukan.json").write_text(json.dumps({
        "kinds": {
            "card": [
                {"id": 237, "name": "届いて！"},
                {"id": 700, "name": "届いて!+"},
                {"id": 100, "name": "存在感"},
                {"id": 101, "name": "存在感+"},
            ]
        }
    }))
    img_base = np.full((32, 32, 3), 23, dtype=np.uint8)
    img_exact_base = np.full((32, 32, 3), 10, dtype=np.uint8)
    img_exact_plus = np.full((32, 32, 3), 20, dtype=np.uint8)
    cv2.imwrite(str(icons / "0237.png"), img_base)
    cv2.imwrite(str(icons / "0100.png"), img_exact_base)
    cv2.imwrite(str(icons / "0101.png"), img_exact_plus)

    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)))

    # Upgraded fullwidth `届いて！+` (not exact in zukan.json) falls back to base `届いて！` (id=237).
    ref_plus = mt.reference(run, "届いて！+")
    assert ref_plus is not None and int(ref_plus[0, 0, 0]) == 23
    ref_fullwidth_plus = mt.reference(run, "届いて！＋")
    assert ref_fullwidth_plus is not None and int(ref_fullwidth_plus[0, 0, 0]) == 23

    # Exact match takes precedence over base-name fallback.
    ref_exact = mt.reference(run, "存在感+")
    assert ref_exact is not None and int(ref_exact[0, 0, 0]) == 20
    ref_unupgraded = mt.reference(run, "存在感")
    assert ref_unupgraded is not None and int(ref_unupgraded[0, 0, 0]) == 10

    # Unknown cards and bare `+` return None.
    assert mt.reference(run, "未知カード+") is None
    assert mt.reference(run, "未知カード") is None
    assert mt.reference(run, "+") is None
    assert mt.reference(run, "＋") is None


def test_identify_memory_early_exit_skips_page2_when_target_not_in_cands_wave58d():
    """Wave 58D: `_identify_memory(..., target_idx=...)` returns None with 0 page-2 flips when `target_idx`
    is not in `cands`, and still performs full page-2 ability verification when `target_idx` is in `cands`
    with `len(cands) > 1`."""
    raw_p1 = _X11_MEMORY_PICKER_UME_20261225
    raw_p2 = _X11_MEMORY_PICKER_UME_PAGE2_20261225
    inv_mems = [
        {
            "idx": 10, "plan": "ロジック", "phase": "ProduceStart",
            "cards": [{"name": "手拍子+", "upgraded": True, "produce": True}],
            "abilities": [{"text": "【ロジック専用】1次オーディション開始時、50%の確率でやる気+2"}],
        },
        {
            "idx": 11, "plan": "ロジック", "phase": "ProduceStart",
            "cards": [{"name": "手拍子+", "upgraded": True, "produce": True}],
            "abilities": [{"text": "ボーカルパラメータボーナス+2.1%"}],
        },
        {
            "idx": 99, "plan": "ロジック", "phase": "ProduceStart",
            "cards": [{"name": "届いて！+", "upgraded": True, "produce": True}],
            "abilities": [{"text": "ボーカルパラメータボーナス+3.0%"}],
        },
    ]

    def _make_writer():
        taps: list[str] = []
        reads: list[str] = []
        responses = [raw_p2, raw_p1]

        class FlipRun:
            tapped_at = 0.0
            service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

            async def tap(self, el, why, point=None):
                taps.append(el.text)

        w = z.Writer(FlipRun(), ProduceGuard(), "ロジック")

        async def fake_read(want=lambda s: True, what="the screen", allow_dialog=False, timeout=12.0):
            reads.append(what)
            sc = responses.pop(0)
            assert want(sc)
            return sc

        w.read = fake_read  # type: ignore[method-assign]
        return w, taps, reads

    # Target idx 99 is NOT in cands ([10, 11]): early-exit with 0 page-2 flips!
    w1, taps1, reads1 = _make_writer()
    assert asyncio.run(w1._identify_memory(raw_p1, inv_mems, lambda n: {"name": n}, target_idx=99)) is None
    assert taps1 == []
    assert reads1 == []

    # Target idx 10 IS in cands ([10, 11]) with len(cands) > 1: flips to page 2 and verifies abilities.
    w2, taps2, reads2 = _make_writer()
    assert asyncio.run(w2._identify_memory(raw_p1, inv_mems, lambda n: {"name": n}, target_idx=10)) == 10
    assert taps2 == ["›", "‹"]
    assert reads2 == ["header page 2", "header page 1"]

    # Target idx 11 IS in cands ([10, 11]): flips to page 2, identifies 10 (!= 11).
    w3, taps3, reads3 = _make_writer()
    assert asyncio.run(w3._identify_memory(raw_p1, inv_mems, lambda n: {"name": n}, target_idx=11)) == 10
    assert taps3 == ["›", "‹"]

    # Default target_idx=None preserves full identification behavior.
    w4, taps4, reads4 = _make_writer()
    assert asyncio.run(w4._identify_memory(raw_p1, inv_mems, lambda n: {"name": n})) == 10
    assert taps4 == ["›", "‹"]


def test_equip_challenge_fast_path_and_single_pass_stop_wave58d():
    """Wave 58D: `equip_challenge` cancels cleanly with 0 scrolls and 0 row taps when the top recommended
    item is already equipped (`決定` dim), and stops on a single pass when scanning finds the target."""
    import numpy as np
    rec = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    base_picker = _X11_CHALLENGE_PICKER_MIXED_20261226
    cp_base = z.challenge_picker(base_picker)
    assert cp_base is not None
    row_ys = [r.cy for r in cp_base["rows"]]

    def _picker_scene(title: str, confirm_state: str, ts: float) -> dict:
        els = []
        for e in base_picker["elements"]:
            ne = dict(e)
            if ne.get("kind") == "icon" and ne.get("text") == "ボイスレコーダー":
                ne["text"] = title
            elif ne.get("kind") == "button" and ne.get("text") == "決定":
                ne["state"] = confirm_state
            els.append(ne)
        return {"ts": ts, "elements": els}

    # Subcase A: all 3 slots already have their top recommended item equipped (`決定` dim) -> 0 scrolls, 0 row taps.
    class AlreadyEquippedRun:
        def __init__(self):
            self.ts = 10.0
            self.tapped_at = 0.0
            self.slot = -1
            self.in_picker = False
            self.taps: list[str] = []
            self.wheels = 0
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))
            self.args = {}

        def _raw(self) -> dict:
            self.ts += 1.0
            sc = _picker_scene(rec[self.slot], "dim", self.ts) if self.in_picker else scene("step2-support-20", self.ts)
            self.service.scene_raw = sc
            return sc

        async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
            return View.parse(self._raw())

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)
            if not self.in_picker:
                self.slot += 1
                self.in_picker = True
            elif "キャンセル" in el.text:
                self.in_picker = False
            else:
                raise AssertionError(f"unexpected tap during already-equipped fast-path: {el.text}")

        async def wheel(self, *a, **k):
            self.wheels += 1

        async def frame(self):
            return np.zeros((960, 540, 3), np.uint8)

    run_a = AlreadyEquippedRun()
    w_a = z.Writer(run_a, ProduceGuard(), "センス")
    got_a = asyncio.run(w_a.equip_challenge(scene("step2-support-20"), rec, ["vi", "da", "vo"]))
    assert got_a == rec
    assert run_a.wheels == 0
    assert "チャレンジPアイテム行" not in run_a.taps
    assert run_a.taps.count("キャンセル") == 3
    assert "決定" not in run_a.taps

    # Subcase B: slot 1 opens on a different item (`ボイスレコーダー`, `決定` dim) and finds `メイクアップミラー`
    # on row 3 in a single pass without rescanning; slot 2 is already equipped (`決定` dim); slot 3 already
    # highlights the target (`決定` primary) and equips directly.
    slot1_rows = ["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"]

    class MixedEquipRun:
        def __init__(self):
            self.ts = 10.0
            self.tapped_at = 0.0
            self.slot = -1
            self.in_picker = False
            self.selected = ""
            self.confirm_state = "dim"
            self.taps: list[str] = []
            self.row_taps = 0
            self.wheels = 0
            self.equipped_via_confirm: list[str] = []
            self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))
            self.args = {}

        def _raw(self) -> dict:
            self.ts += 1.0
            if self.in_picker:
                sc = _picker_scene(self.selected, self.confirm_state, self.ts)
            else:
                sc = scene("step2-support-20", self.ts)
            self.service.scene_raw = sc
            return sc

        async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
            return View.parse(self._raw())

        async def tap(self, el, why, point=None):
            self.taps.append(el.text)
            if not self.in_picker:
                self.slot += 1
                self.in_picker = True
                if self.slot == 0:
                    self.selected, self.confirm_state = "ボイスレコーダー", "dim"
                elif self.slot == 1:
                    self.selected, self.confirm_state = "はつぼし手鏡（紫）", "dim"
                else:
                    self.selected, self.confirm_state = "初星名刺ケース（橙）", "primary"
            elif "キャンセル" in el.text:
                self.in_picker = False
            elif el.text == "決定":
                assert self.confirm_state != "dim"
                self.equipped_via_confirm.append(self.selected)
                self.in_picker = False
            else:
                self.row_taps += 1
                _, y = point
                idx = min(range(len(row_ys)), key=lambda i: abs(row_ys[i] - y))
                self.selected = slot1_rows[idx]
                self.confirm_state = "dim" if self.selected == "ボイスレコーダー" else "primary"

        async def wheel(self, *a, **k):
            self.wheels += 1

        async def frame(self):
            return np.zeros((960, 540, 3), np.uint8)

    run_b = MixedEquipRun()
    w_b = z.Writer(run_b, ProduceGuard(), "センス")
    got_b = asyncio.run(w_b.equip_challenge(scene("step2-support-20"), rec, ["vi", "da", "vo"]))
    assert got_b == rec
    # Single-pass scan on slot 1 (3 row taps, 0 second-pass rescan); 0 row taps on slots 2 & 3.
    assert run_b.row_taps == 3
    assert run_b.wheels == 1  # only the initial scroll-to-top on slot 1; 0 scrolls on slots 2 & 3
    assert run_b.equipped_via_confirm == ["メイクアップミラー", "初星名刺ケース（橙）"]
    assert run_b.taps.count("キャンセル") == 1


# ── 2026-12-27 Wave 58F regression: Run #17 `4.開始確認` `④合計 +90` & icon-glyph Challenge total badge ──

# Exact perception elements from Live Run #17 `4.開始確認` (`/tmp/run17_agitato_scene.json`, seq=190344).
_X11_STEP4_CONFIRM_EQUIPPED_20261227 = {
    "ts": 1798332291.8166497,
    "size": [540, 960],
    "elements": [
        {"kind": "button", "box": [0.1648, 0.0208, 0.2667, 0.0333], "text": "4.開始確認", "score": 0.998, "state": "dim"},
        {"kind": "button", "box": [0.4704, 0.349, 0.1704, 0.0573], "text": "④合計 +90", "score": 0.854, "state": "primary"},
        {"kind": "button", "box": [0.0, 0.6896, 0.4593, 0.0563], "text": "イベントボーナス", "score": 0.987, "state": "secondary"},
        {"kind": "button", "box": [0.4593, 0.6896, 0.3296, 0.0563], "text": "+45.0%", "score": 0.996, "state": "secondary"},
        {"kind": "button", "box": [0.7889, 0.6896, 0.2111, 0.0563], "text": "+0.0%", "score": 0.995, "state": "secondary"},
        {"kind": "icon", "box": [0.7315, 0.7438, 0.0889, 0.0688], "text": "使う", "score": 0.926},
        {"kind": "icon", "box": [0.8537, 0.7427, 0.087, 0.0698], "text": "使う", "score": 0.946},
        {"kind": "button", "box": [0.3222, 0.8208, 0.3556, 0.0625], "text": "プロデュース開始 100→80", "score": 1.0, "state": "primary"},
        {"kind": "button", "box": [0.7074, 0.8292, 0.2556, 0.0437], "text": "国 編成詳細", "score": 0.987, "state": "secondary"},
        {"kind": "text", "box": [0.5463, 0.7292, 0.15, 0.0219], "text": "獲得量上昇", "score": 0.997},
        {"kind": "text", "box": [0.5463, 0.7479, 0.1222, 0.025], "text": "アイテム", "score": 0.964},
        {"kind": "tile", "box": [0.6648, 0.3542, 0.0815, 0.0469], "detected": 0.954, "class": "item"},
        {"kind": "tile", "box": [0.7685, 0.3542, 0.0833, 0.0469], "detected": 0.959, "class": "item"},
        {"kind": "tile", "box": [0.8722, 0.3542, 0.0815, 0.0469], "detected": 0.953, "class": "item"},
    ],
}


def _step4_variant(badge_text: str, *, state: str = "primary", box: list[float] | None = None,
                   n_tiles: int = 3, header: str | None = "4.開始確認",
                   extra_els: list[dict] | None = None) -> dict:
    els = []
    if header is not None:
        els.append({"kind": "button", "box": [0.1648, 0.0208, 0.2667, 0.0333], "text": header, "state": "dim"})
    els.append({
        "kind": "button",
        "box": box or [0.4704, 0.349, 0.1704, 0.0573],
        "text": badge_text,
        "state": state,
    })
    tile_xs = (0.6648, 0.7685, 0.8722)
    for x in tile_xs[:n_tiles]:
        els.append({"kind": "tile", "box": [x, 0.3542, 0.0815, 0.0469], "class": "item"})
    els.extend([
        {"kind": "text", "box": [0.5463, 0.7292, 0.15, 0.0219], "text": "獲得量上昇"},
        {"kind": "text", "box": [0.5463, 0.7479, 0.1222, 0.025], "text": "アイテム"},
        {"kind": "icon", "box": [0.7315, 0.7438, 0.0889, 0.0688], "text": "使う"},
        {"kind": "icon", "box": [0.8537, 0.7427, 0.087, 0.0698], "text": "使う"},
        {"kind": "button", "box": [0.3222, 0.8208, 0.3556, 0.0625], "text": "プロデュース開始 100→80", "state": "primary"},
    ])
    if extra_els:
        els.extend(extra_els)
    return {"ts": 10.0, "size": [540, 960], "elements": els}


@pytest.mark.parametrize(
    "badge_text,expected_total",
    [
        ("④合計 +90", 90),
        ("P合計 +90", 90),
        ("合計④）+90", 90),
        ("合計④+90", 90),
        ("合計(④）+90", 90),
        ("↑合計 +60", 60),
        ("合計 +90", 90),
    ],
)
def test_wave58f_step4_challenge_panel_and_start_produce_with_icon_glyphs(badge_text, expected_total):
    """Wave 58F: `4.開始確認` Challenge P-item badge with leading/inline icon glyphs (`④合計 +90`,
    `P合計 +90`, `合計④）+90`, etc.) verifies `+N`/3-slot `challenge_panel()` and allows `プロデュース開始`."""
    sc = _X11_STEP4_CONFIRM_EQUIPPED_20261227 if badge_text == "④合計 +90" else _step4_variant(badge_text)
    p = z.challenge_panel(sc)
    assert p is not None
    assert p.total == expected_total
    assert len(p.slots) == 3
    xs = [x for x, _ in p.slots]
    assert 0.69 < xs[0] < 0.72 and 0.79 < xs[1] < 0.82 and 0.90 < xs[2] < 0.93
    assert z.step4_empty_challenge_slots(sc) == 0

    guard = ProduceGuard()
    st = produce.ProduceState(run_id="wave58f-test", difficulty="legend", setup_challenge_equipped=["A", "B", "C"])
    rep = produce.scout_scene(View.parse(sc), st, deals=16, guard=guard)
    assert rep["recommendation"]["action"] == "start_produce"
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "プロデュース開始 100→80"
    assert produce._anchored_tap(View.parse(sc), rep["planned_tap"]) is True
    assert guard.check_tap(sc, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"


def test_wave58f_step2_inline_circled_glyph_total_and_frame_fallback():
    """Wave 58F: `合計④）+90` on `2.サポート選択` parses `total == 90`, and `4.開始確認` frame fallback
    accepts bright-framed equipped tiles while rejecting dark empty squares."""
    import numpy as np

    step2_glyph = {
        "ts": 11.0,
        "elements": [
            {"kind": "button", "box": [0.2593, 0.4552, 0.2741, 0.0844], "text": "通常・SPレッスン上限 合計④）+90", "state": "primary"},
            {"kind": "text", "box": [0.5815, 0.5094, 0.0759, 0.0219], "text": "④30"},
            {"kind": "icon", "box": [0.7037, 0.4708, 0.0889, 0.0604], "text": "④30"},
            {"kind": "text", "box": [0.8481, 0.5094, 0.0778, 0.0219], "text": "④30"},
        ],
    }
    p2 = z.challenge_panel(step2_glyph)
    assert p2 is not None and p2.total == 90 and len(p2.slots) == 3

    no_tiles = _step4_variant("④合計 +90", n_tiles=0)
    assert z.challenge_panel(no_tiles) is None

    # Bright-framed equipped tiles on a synthetic 540×960 frame resolve all 3 slots.
    bright_frame = np.full((960, 540, 3), 90, dtype=np.uint8)
    for x0_px in (359, 415, 471):
        bright_frame[340:385, x0_px:x0_px + 44] = 160
        bright_frame[340:345, x0_px:x0_px + 44] = 240
        bright_frame[380:385, x0_px:x0_px + 44] = 240
    pb = z.challenge_panel(no_tiles, bright_frame)
    assert pb is not None and pb.total == 90 and len(pb.slots) == 3

    # Dark empty squares on `4.開始確認` must NOT satisfy equipped-slot verification (`allow_empty=False`).
    dark_frame = np.full((960, 540, 3), 130, dtype=np.uint8)
    for x0_px in (359, 415, 471):
        dark_frame[340:385, x0_px:x0_px + 44] = 40
    assert z.challenge_panel(no_tiles, dark_frame) is None


def test_wave58f_challenge_panel_fail_closed_negatives():
    """Wave 58F: strict fail-closed rejection on `+0`/unequipped, `< 3` slots, `未設定`, missing/garbled
    badges, non-primary/out-of-band buttons, and wrong screens."""
    # Unequipped `+0` (even if 3 tiles were somehow present) must reject.
    sc_zero = _step4_variant("④合計 +0", n_tiles=3)
    assert z.challenge_panel(sc_zero) is None
    assert z.step4_empty_challenge_slots(sc_zero) == 3

    # `< 3` slots (0, 1, 2) must reject.
    for k in (0, 1, 2):
        assert z.challenge_panel(_step4_variant("④合計 +90", n_tiles=k)) is None

    # Any `未設定` slot next to the badge must reject.
    sc_unset = _step4_variant(
        "④合計 +60",
        n_tiles=3,
        extra_els=[{"kind": "button", "box": [0.8722, 0.3542, 0.0815, 0.0469], "text": "未股定", "state": "dim"}],
    )
    assert z.challenge_panel(sc_unset) is None
    assert z.step4_empty_challenge_slots(sc_unset) == 1

    # Missing `合計`, real ASCII digits between `合計` and `+`, or percentage must reject.
    for bad_text in ("+90", "④+90", "合計4+90", "合計12+90", "合計 +45.0%", "合計あと2回", "イベントボーナス +90"):
        sc_bad = _step4_variant(bad_text, n_tiles=3)
        assert z.challenge_panel(sc_bad) is None, bad_text
        assert z.step4_empty_challenge_slots(sc_bad) is None, bad_text

    # Non-primary state or out-of-band vertical position must reject.
    assert z.challenge_panel(_step4_variant("④合計 +90", state="secondary")) is None
    assert z.challenge_panel(_step4_variant("④合計 +90", state="dim")) is None
    assert z.challenge_panel(_step4_variant("④合計 +90", box=[0.4704, 0.18, 0.1704, 0.0573])) is None
    assert z.challenge_panel(_step4_variant("④合計 +90", box=[0.4704, 0.65, 0.1704, 0.0573])) is None

    # Wrong screens (non-setup top-left header or Challenge picker heading) must reject.
    for wrong_header in ("相談", "特別指導", "営業", "Vo.レッスン"):
        assert z.challenge_panel(_step4_variant("④合計 +90", header=wrong_header)) is None
    sc_picker = _step4_variant(
        "④合計 +90",
        header=None,
        extra_els=[{"kind": "text", "box": [0.05, 0.47, 0.39, 0.024], "text": "チャレンジPアイテム選択"}],
    )
    assert z.challenge_panel(sc_picker) is None


def _step4_unsettled_scene(ts: float = 10.0) -> dict:
    """`4.開始確認` transition frame before the Challenge P-item panel (`④合計 +90`) has rendered."""
    return {
        "ts": ts,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.1648, 0.0208, 0.2667, 0.0333], "text": "4.開始確認", "state": "dim"},
            {"kind": "text", "box": [0.5463, 0.7292, 0.15, 0.0219], "text": "獲得量上昇"},
            {"kind": "text", "box": [0.5463, 0.7479, 0.1222, 0.025], "text": "アイテム"},
            {"kind": "icon", "box": [0.7315, 0.7438, 0.0889, 0.0688], "text": "使う"},
            {"kind": "icon", "box": [0.8537, 0.7427, 0.087, 0.0698], "text": "使う"},
            {"kind": "button", "box": [0.3222, 0.8208, 0.3556, 0.0625], "text": "プロデュース開始 100→80", "state": "primary"},
        ],
    }


def test_wave58n_step4_transient_missing_challenge_panel_waits_then_starts():
    """Wave 58N: transient `step4_empty_challenge_slots == None` on `4.開始確認` emits bounded
    `wait_step4_challenge_panel` (`planned_tap=None`) and proceeds to `プロデュース開始` once settled."""
    sc_unsettled = _step4_unsettled_scene(ts=10.0)
    assert z.step4_empty_challenge_slots(sc_unsettled) is None

    guard = ProduceGuard()
    st = produce.ProduceState(run_id="wave58n-pos", difficulty="legend", setup_challenge_equipped=["A", "B", "C"])

    # Up to STEP4_CHALLENGE_PANEL_MAX_WAITS transient missing-panel frames wait without tapping.
    for i in range(1, produce.STEP4_CHALLENGE_PANEL_MAX_WAITS + 1):
        rep = produce.scout_scene(View.parse(_step4_unsettled_scene(ts=10.0 + i * 0.5)), st, deals=16, guard=guard)
        assert rep["screen"] == "setup_wizard"
        assert rep["recommendation"]["action"] == "wait_step4_challenge_panel"
        assert rep["recommendation"]["wait_count"] == i
        assert rep["recommendation"]["wait_limit"] == produce.STEP4_CHALLENGE_PANEL_MAX_WAITS
        assert rep["planned_tap"] is None

    # Next frame settles with `④合計 +90` (`empty_challenge == 0`): counter resets and starts Produce.
    rep_ok = produce.scout_scene(View.parse(_X11_STEP4_CONFIRM_EQUIPPED_20261227), st, deals=16, guard=guard)
    assert rep_ok["recommendation"]["action"] == "start_produce"
    assert rep_ok["planned_tap"] is not None
    assert rep_ok["planned_tap"]["label"] == "プロデュース開始 100→80"
    assert produce._anchored_tap(View.parse(_X11_STEP4_CONFIRM_EQUIPPED_20261227), rep_ok["planned_tap"]) is True
    assert st._step4_challenge_panel_waits == 0
    assert guard.check_tap(
        _X11_STEP4_CONFIRM_EQUIPPED_20261227,
        rep_ok["planned_tap"]["label"],
        rep_ok["planned_tap"]["reason"],
    )["decision"] == "allow"


def test_wave58n_step4_persistent_missing_or_empty_challenge_panel_fails_closed():
    """Wave 58N: persistent `None` fails closed with `stop_challenge_items_missing` after bounded
    retries, while explicitly observed `empty > 0` stops immediately on frame 1."""
    guard = ProduceGuard()

    # 1. Persistent `None` waits STEP4_CHALLENGE_PANEL_MAX_WAITS times, then stops on the next frame.
    st_persist = produce.ProduceState(run_id="wave58n-persist", difficulty="legend", setup_challenge_equipped=["A", "B", "C"])
    for i in range(1, produce.STEP4_CHALLENGE_PANEL_MAX_WAITS + 1):
        rep = produce.scout_scene(View.parse(_step4_unsettled_scene(ts=20.0 + i * 0.5)), st_persist, deals=16, guard=guard)
        assert rep["recommendation"]["action"] == "wait_step4_challenge_panel"
        assert rep["planned_tap"] is None
    rep_stop = produce.scout_scene(View.parse(_step4_unsettled_scene(ts=25.0)), st_persist, deals=16, guard=guard)
    assert rep_stop["recommendation"]["action"] == "stop_challenge_items_missing"
    assert rep_stop["recommendation"]["challenge_empty_slots"] is None
    assert rep_stop["planned_tap"] is None

    # 2. Explicitly observed `empty > 0` (`未設定` or `+0`) fails closed immediately with 0 waits.
    for sc_empty, expected_empty in (
        (_step4_variant("④合計 +0", n_tiles=3), 3),
        (
            _step4_variant(
                "④合計 +60",
                n_tiles=3,
                extra_els=[{"kind": "button", "box": [0.8722, 0.3542, 0.0815, 0.0469], "text": "未股定", "state": "dim"}],
            ),
            1,
        ),
    ):
        st_empty = produce.ProduceState(run_id="wave58n-empty", difficulty="legend")
        rep_empty = produce.scout_scene(View.parse(sc_empty), st_empty, deals=16, guard=guard)
        assert rep_empty["recommendation"]["action"] == "stop_challenge_items_missing"
        assert rep_empty["recommendation"]["challenge_empty_slots"] == expected_empty
        assert rep_empty["planned_tap"] is None
        assert st_empty._step4_challenge_panel_waits == 0

    # 3. Leaving `step4_confirm` resets the wait counter.
    st_reset = produce.ProduceState(run_id="wave58n-reset", difficulty="legend")
    produce.scout_scene(View.parse(_step4_unsettled_scene(ts=30.0)), st_reset, deals=16, guard=guard)
    assert st_reset._step4_challenge_panel_waits == 1
    produce.scout_scene(View.parse({"ts": 31.0, "size": [540, 960], "elements": []}), st_reset, deals=16, guard=guard)
    assert st_reset._step4_challenge_panel_waits == 0


# ── Wave 67E: Challenge P-item slot-badge currency OCR misread (`$30` -> `↑30`) ──

# Exact Live Run #26 Step 10 scene (`20261229-071343-初-legend-氷渡香名江_メタモルフォーゼ_`):
# OCR misread the circled-up-arrow `↑30` badge on slot 2 as `$30`, tripping Rust `price_jpy` (`real_money`).
_X11_CHALLENGE_PICKER_DOLLAR30_20261229 = {
    "ts": 1798528495.9015808,
    "size": [540, 960],
    "elements": [
        {"kind": "text", "box": [0.7296, 0.1469, 0.2389, 0.0177], "text": "通常・SPレッスン上限"},
        {"kind": "text", "box": [0.3204, 0.1885, 0.0852, 0.0229], "text": "④30"},
        {"kind": "text", "box": [0.4574, 0.1875, 0.0926, 0.026], "text": "$30"},
        {"kind": "text", "box": [0.5963, 0.1885, 0.0944, 0.026], "text": "30"},
        {"kind": "text", "box": [0.7222, 0.1802, 0.2352, 0.0323], "text": "合計④）+90"},
        {"kind": "button", "box": [0.7926, 0.4677, 0.1481, 0.0312], "text": "外す", "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.5146, 0.5685, 0.0521], "text": "@ ライバルのスコア", "state": "secondary"},
        {"kind": "button", "box": [0.6241, 0.5146, 0.3204, 0.0521], "text": "+20", "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.5854, 0.8889, 0.0833], "text": "圓 ボーカル上昇 通常・SPレッス上限 0 ライバルのスコア ④ +30", "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.6875, 0.8889, 0.0833], "text": "ダンス上昇 通常·SPレス上限 @ ライバルのスコア ④ +30", "state": "secondary"},
        {"kind": "text", "box": [0.2537, 0.8031, 0.1667, 0.0219], "text": "ピアル上昇"},
        {"kind": "text", "box": [0.6926, 0.7958, 0.2444, 0.0229], "text": "通常·SPス上限"},
        {"kind": "text", "box": [0.25, 0.8344, 0.1907, 0.024], "text": "ライバルのスコア"},
        {"kind": "text", "box": [0.8037, 0.8292, 0.0889, 0.026], "text": "+30"},
        {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "Y キャンセル", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.3519, 0.0583], "text": "決定", "state": "primary"},
        {"kind": "text", "box": [0.1407, 0.0406, 0.2537, 0.0344], "text": "氷渡香名江"},
        {"kind": "text", "box": [0.1463, 0.0219, 0.2333, 0.024], "text": "メタモルフォーゼ"},
        {"kind": "text", "box": [0.3222, 0.2281, 0.3741, 0.0281], "text": "メイクアップミラー"},
        {"kind": "text", "box": [0.3333, 0.2615, 0.15, 0.0219], "text": "【高難易度】"},
        {"kind": "text", "box": [0.3241, 0.4156, 0.2981, 0.024], "text": "通常・SPレッスン上限"},
        {"kind": "text", "box": [0.7796, 0.4135, 0.1, 0.026], "text": "+30"},
        {"kind": "text", "box": [0.0519, 0.4719, 0.3926, 0.024], "text": "チャレンジPアイテム選択"},
    ],
}


def test_wave67e_slot20_writer_reads_and_taps_challenge_picker_with_dollar30_badge():
    """Wave 67E: Live Run #26 Step 10 replay — `$30` OCR misread of the slot 2 `↑30` Challenge P-item
    badge is sanitized to `↑30` so `slot20.Writer.read` and `Writer.tap` proceed without false
    `real_money` / `unexpected screen during the inventory scrape` stops."""
    raw = _X11_CHALLENGE_PICKER_DOLLAR30_20261229
    sanitized = z.sanitize_challenge_badge_scene(raw)
    assert sanitized is not raw
    assert any(e["text"] == "$30" for e in raw["elements"])  # input not mutated
    assert not any(e["text"] == "$30" for e in sanitized["elements"])
    assert any(e["text"] == "↑30" for e in sanitized["elements"])

    tapped: list[tuple[str, tuple[float, float]]] = []

    class PickerRun:
        def __init__(self, sc):
            self.service = SimpleNamespace(scene_raw=sc)
            self.tapped_at = 0.0

        async def scene(self, want, what, timeout=12.0):
            return View.parse(self.service.scene_raw)

        async def tap(self, el, why, point=None):
            tapped.append((el.text, point))

    guard = ProduceGuard()
    w = z.Writer(PickerRun(raw), guard, "センス")
    got = asyncio.run(w.read(lambda s: z.challenge_picker(s) is not None, "the Challenge P-item picker"))
    cp = z.challenge_picker(got)
    assert cp is not None and cp["selected"] == "メイクアップミラー" and cp["confirm"] is not None
    asyncio.run(w.tap_el(got, cp["confirm"], "equip メイクアップミラー"))
    assert len(tapped) == 1 and tapped[0][0] == "決定"
    assert guard.blocked_count == 0
    assert guard.audit_log[-1]["decision"] == "allow"


def test_wave67e_produce_startup_dismisses_parked_challenge_picker_with_dollar30_badge():
    """Wave 67E: re-enqueuing `produce-play` while parked on `チャレンジPアイテム選択` with a `$30`
    slot-badge OCR misread classifies as `setup_wizard` (`challenge_item_picker`), plans
    `cancel_setup_picker` (`Y キャンセル`), and passes `produce.guarded_tap` cleanly."""
    v = View.parse(_X11_CHALLENGE_PICKER_DOLLAR30_20261229)
    guard = ProduceGuard()

    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "setup_wizard"
    assert info.setup_step == "challenge_item_picker"
    assert not info.danger.dangerous

    st = produce.ProduceState(run_id="wave67e-parked", difficulty="legend")
    rep = produce.scout_scene(v, st, deals=16, guard=guard)
    assert rep["screen"] == "setup_wizard"
    assert rep["recommendation"] == {"action": "cancel_setup_picker", "step": "challenge_item_picker"}
    assert rep["planned_tap"] is not None
    assert "キャンセル" in rep["planned_tap"]["label"]

    taps: list[tuple[str, tuple[float, float]]] = []

    class FakeRun:
        async def step(self, msg, level="info"):
            pass

        async def tap(self, el, reason, point=None):
            taps.append((el.text, point or el.centre))

    cancel_el = z.picker_footer_buttons(_X11_CHALLENGE_PICKER_DOLLAR30_20261229)[0]
    assert cancel_el is not None
    audit = asyncio.run(
        produce.guarded_tap(
            FakeRun(),
            guard,
            v,
            cancel_el,
            rep["planned_tap"]["reason"],
            point=tuple(rep["planned_tap"]["point"]),
            state=st,
        )
    )
    assert audit["decision"] == "allow"
    assert len(taps) == 1 and "キャンセル" in taps[0][0]


def test_wave67e_challenge_badge_sanitizer_strictly_fail_closed():
    """Wave 67E: real billing dialogs, shop/jewel cues, non-bonus prices, button elements, and
    out-of-band `$30` labels are NEVER sanitized and remain blocked by `ProduceGuard`."""
    guard = ProduceGuard()

    # 1. Dialog open on screen -> never sanitized.
    sc_dialog = {
        **_X11_CHALLENGE_PICKER_DOLLAR30_20261229,
        "elements": [*_X11_CHALLENGE_PICKER_DOLLAR30_20261229["elements"],
                     {"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.4], "text": "確認"}],
    }
    assert z.sanitize_challenge_badge_scene(sc_dialog) is sc_dialog
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_dialog)).dangerous

    # 2. Billing / shop / jewel cue on screen -> never sanitized.
    for cue in ("購入", "ショップ", "ジュエル", "ガシャ", "300円"):
        sc_cue = {
            **_X11_CHALLENGE_PICKER_DOLLAR30_20261229,
            "elements": [*_X11_CHALLENGE_PICKER_DOLLAR30_20261229["elements"],
                         {"kind": "text", "box": [0.1, 0.1, 0.2, 0.03], "text": cue}],
        }
        assert z.sanitize_challenge_badge_scene(sc_cue) is sc_cue
        assert guard.classify(z.sanitize_challenge_badge_scene(sc_cue)).dangerous

    # 3. Non-bonus prices ($9.99, ¥160, $100) even inside the banner band -> never sanitized.
    for price in ("$9.99", "¥160", "$100", "¥1,000"):
        sc_price = {
            **_X11_CHALLENGE_PICKER_DOLLAR30_20261229,
            "elements": [
                {**e, "text": price} if e["text"] == "$30" else e
                for e in _X11_CHALLENGE_PICKER_DOLLAR30_20261229["elements"]
            ],
        }
        assert z.sanitize_challenge_badge_scene(sc_price) is sc_price
        assert guard.classify(z.sanitize_challenge_badge_scene(sc_price)).dangerous

    # 4. `$30` outside the banner band or as a button or on an unrelated screen -> never sanitized.
    sc_out_of_band = {
        **_X11_CHALLENGE_PICKER_DOLLAR30_20261229,
        "elements": [
            {**e, "box": [0.4574, 0.62, 0.0926, 0.026]} if e["text"] == "$30" else e
            for e in _X11_CHALLENGE_PICKER_DOLLAR30_20261229["elements"]
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_out_of_band) is sc_out_of_band
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_out_of_band)).dangerous

    sc_button = {
        **_X11_CHALLENGE_PICKER_DOLLAR30_20261229,
        "elements": [
            {**e, "kind": "button"} if e["text"] == "$30" else e
            for e in _X11_CHALLENGE_PICKER_DOLLAR30_20261229["elements"]
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_button) is sc_button
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_button)).dangerous

    sc_unrelated = {
        "ts": 100.0,
        "size": [540, 960],
        "elements": [
            {"kind": "text", "box": [0.45, 0.18, 0.09, 0.026], "text": "$30"},
            {"kind": "button", "box": [0.3, 0.85, 0.4, 0.06], "text": "決定", "state": "primary"},
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_unrelated) is sc_unrelated
    assert produce.inspect_produce_screen(View.parse(sc_unrelated), guard=guard).kind == "danger"


# ── Wave 70A: Live Run #28 Step 13 support-picker cancel settle & fail-closed step 2/3 return ──

_RUN28_MID_FADE_NOW_LOADING_20261230 = {
    "ts": 1798567064.4137487,
    "size": [540, 960],
    "elements": [
        {"kind": "text", "box": [0.0556, 0.0208, 0.15, 0.03], "text": "3 ) 4"},
        {"kind": "text", "box": [0.6667, 0.051, 0.2981, 0.024], "text": "[メタモルフォーゼ]"},
        {"kind": "text", "box": [0.6019, 0.074, 0.3685, 0.0479], "text": "氷渡香名江"},
        {"kind": "text", "box": [0.1204, 0.8396, 0.137, 0.025], "text": "育成情報"},
        {"kind": "text", "box": [0.76, 0.94, 0.2, 0.025], "text": "NOW LOADING."},
    ],
}

_RUN28_SETTLED_STEP2_20261230 = {
    "ts": 1798567085.5357008,
    "size": [540, 960],
    "elements": [
        {"kind": "button", "box": [0.0556, 0.0208, 0.2667, 0.0333], "text": "2.サポート選択", "state": "dim"},
        {"kind": "button", "box": [0.0333, 0.5083, 0.1759, 0.0292], "text": "三 20/20", "state": "dim"},
        {"kind": "button", "box": [0.6667, 0.6583, 0.2963, 0.0948], "text": "レンタルのみ", "state": "dim"},
        {"kind": "button", "box": [0.5519, 0.7604, 0.163, 0.0312], "text": "リセット", "state": "secondary"},
        {"kind": "button", "box": [0.7444, 0.7604, 0.2148, 0.0312], "text": "おまかせ", "state": "secondary"},
        {"kind": "button", "box": [0.7074, 0.8292, 0.2556, 0.0437], "text": "国 編成詳細", "state": "secondary"},
        {"kind": "text", "box": [0.0352, 0.7667, 0.2981, 0.0208], "text": "サポートカード編成20"},
        {"kind": "text", "box": [0.1204, 0.8396, 0.137, 0.025], "text": "育成情報"},
    ],
}


def test_wave70a_step2_support_return_recognizer_and_fail_closed_negatives():
    """Wave 70A: `is_setup_step_screen` accepts settled step 2 (including with dimmed/absent 次へ or
    dropped top header) and step 3, while staying strictly fail-closed on mid-fade NOW LOADING,
    1.アイドル選択, 3.メモリー選択 (for step 2), 4.開始確認, pickers, and confirm dialogs."""
    # Positive: Run #28 settled 2.サポート選択 (次へ dimmed/omitted because rental slot 6 is empty).
    assert z.is_setup_step_screen(_RUN28_SETTLED_STEP2_20261230, memory=False)
    assert not z.is_setup_step_screen(_RUN28_SETTLED_STEP2_20261230, memory=True)

    # Positive: settled 2.サポート選択 when OCR drops the top-bar `2.サポート選択` pill but retains
    # `三 20/20`, `リセット`, `おまかせ`, and `サポートカード編成20`.
    dropped_header = {
        **_RUN28_SETTLED_STEP2_20261230,
        "elements": [
            {"kind": "text", "box": [0.0556, 0.0208, 0.15, 0.03], "text": "3 ) 4"}
            if e["text"] == "2.サポート選択"
            else e
            for e in _RUN28_SETTLED_STEP2_20261230["elements"]
        ],
    }
    assert z.is_setup_step_screen(dropped_header, memory=False)
    assert not z.is_setup_step_screen(dropped_header, memory=True)

    # Positive: standard step 2 and step 3 fixtures match only their own step.
    step2 = scene("step2-support-20")
    step3 = scene("step3-memory-20-empty")
    assert z.is_setup_step_screen(step2, memory=False)
    assert not z.is_setup_step_screen(step2, memory=True)
    assert z.is_setup_step_screen(step3, memory=True)
    assert not z.is_setup_step_screen(step3, memory=False)

    # Replay saved Run #28 live scene JSON directly when present on this host.
    live_paused = Path("/tmp/run28_meta_paused1_scene.json")
    if live_paused.exists():
        raw_live = json.loads(live_paused.read_text())["payload"]
        assert z.is_setup_step_screen(raw_live, memory=False)
        assert not z.is_setup_step_screen(raw_live, memory=True)
        pc = z.preset_counter(raw_live)
        assert pc is not None and pc[1] == 20
        assert produce.inspect_produce_screen(View.parse(raw_live)).setup_step == "step2_support"

    # Negative 1: Run #28 mid-fade `NOW LOADING.` frame (`「3 ) 4」`) must never match.
    assert View.parse(_RUN28_MID_FADE_NOW_LOADING_20261230).name == "「3 ) 4」"
    assert not z.is_setup_step_screen(_RUN28_MID_FADE_NOW_LOADING_20261230, memory=False)
    assert not z.is_setup_step_screen(_RUN28_MID_FADE_NOW_LOADING_20261230, memory=True)

    # Negative 2: 1.アイドル選択 and 4.開始確認 must never match, even with synthetic grid anchors.
    for wrong_header in ("1.アイドル選択", "4.開始確認"):
        wrong_step = {
            **_RUN28_SETTLED_STEP2_20261230,
            "elements": [
                {**e, "text": wrong_header} if e["text"] == "2.サポート選択" else e
                for e in _RUN28_SETTLED_STEP2_20261230["elements"]
            ],
        }
        assert not z.is_setup_step_screen(wrong_step, memory=False)
        assert not z.is_setup_step_screen(wrong_step, memory=True)

    # Negative 3: support picker and memory picker (even with left-half `1/2` page indicator) must never match.
    assert not z.is_setup_step_screen(scene("support-picker"), memory=False)
    assert not z.is_setup_step_screen(scene("support-picker"), memory=True)
    assert not z.is_setup_step_screen(_X11_MEMORY_PICKER_20261218, memory=False)
    assert not z.is_setup_step_screen(_X11_MEMORY_PICKER_20261218, memory=True)

    # Negative 4: confirm dialog (`キャンセル確認` or `kind="dialog"`) overlaid on step 2 must never match.
    for extra in (
        {"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.4], "text": "確認"},
        {"kind": "text", "box": [0.25, 0.35, 0.5, 0.04], "text": "キャンセル確認"},
    ):
        with_modal = {
            **_RUN28_SETTLED_STEP2_20261230,
            "elements": [*_RUN28_SETTLED_STEP2_20261230["elements"], extra],
        }
        assert not z.is_setup_step_screen(with_modal, memory=False)
        assert not z.is_setup_step_screen(with_modal, memory=True)


def test_wave70a_cancel_picker_settle_budget_and_run28_replay():
    """Wave 70A: `_cancel_picker` / `_settle_read` uses the full 12s settle budget (not 4s) so a
    mid-fade `NOW LOADING.` (`「3 ) 4」`) frame after leaving the support picker retries with >=10s
    read timeout and settles onto `2.サポート選択`, without firing dead-budget reads after sleep."""
    assert z.PRESET_SETTLE_TIMEOUT_S >= 12.0

    queue = [_RUN28_MID_FADE_NOW_LOADING_20261230, _RUN28_SETTLED_STEP2_20261230]
    seen_timeouts: list[float] = []

    class ReplayRun:
        tapped_at = 0.0
        service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def tap(self, el, why, point=None):
            pass

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            seen_timeouts.append(timeout)
            s = queue.pop(0) if queue else _RUN28_SETTLED_STEP2_20261230
            s = {**s, "ts": float(len(seen_timeouts) + 10)}
            self.service.scene_raw = s
            return View.parse(s)

    w = z.Writer(ReplayRun(), ProduceGuard(), "センス")
    settled = asyncio.run(
        w._cancel_picker(
            scene("support-picker"),
            "support picker",
            returned=lambda sc: z.is_setup_step_screen(sc, memory=False),
        )
    )
    assert z.is_setup_step_screen(settled, memory=False)
    assert len(seen_timeouts) == 2
    # The retry inside `_settle_read` must get a full settle budget (> 10 s), not the old 4 s cliff.
    assert seen_timeouts[1] > 10.0

    # Dead-budget check: when `timeout <= poll_s`, `_settle_read` sleeps to deadline and returns `s`
    # without launching an extra post-deadline `read()`.
    reads = 0

    class NoReadRun:
        tapped_at = 0.0
        service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))

        async def scene(self, want=lambda v: True, what="", timeout=12.0):
            nonlocal reads
            reads += 1
            return View.parse(_RUN28_MID_FADE_NOW_LOADING_20261230)

    w2 = z.Writer(NoReadRun(), ProduceGuard(), "センス")
    out = asyncio.run(
        w2._settle_read(
            _RUN28_MID_FADE_NOW_LOADING_20261230,
            lambda sc: z.is_setup_step_screen(sc, memory=False),
            "the screen after leaving the support picker",
            timeout=0.01,
            poll_s=0.02,
        )
    )
    assert out is _RUN28_MID_FADE_NOW_LOADING_20261230
    assert reads == 0


# ── Wave 71F: equip_challenge waits for preset 20/20 settle before tapping next slot (Run #30) ──

def _step2_without_preset_counter(base: dict, *, total: int = 30) -> dict:
    """Return a transient `2.サポート選択` settle frame where `通常・SPレッスン上限 合計+N` is visible
    but the `20/20` preset counter badge has not yet settled / was dropped by OCR (Run #30 pause)."""
    out_els = []
    for e in base["elements"]:
        txt = str(e.get("text") or "")
        if z.PRESET_RE.search(z._n(txt)) and e.get("box") and e["box"][0] + e["box"][2] / 2 < 0.5:
            continue
        if "上限" in txt and "合計" in txt:
            out_els.append({**e, "text": f"通常・SPレッスン上限 合計+{total}"})
        else:
            out_els.append(e)
    return {**base, "elements": out_els}


def _step2_with_preset(base: dict, cur: int, total: int = 20) -> dict:
    out_els = []
    for e in base["elements"]:
        txt = str(e.get("text") or "")
        if z.PRESET_RE.search(z._n(txt)) and e.get("box") and e["box"][0] + e["box"][2] / 2 < 0.5:
            out_els.append({**e, "text": f"三{cur}/{total}"})
        else:
            out_els.append(e)
    return {**base, "elements": out_els}


def test_wave71f_equip_challenge_waits_for_preset_counter_settle_after_slot1(monkeypatch):
    """Wave 71F (Live Run #30): right after tapping 決定 to equip Challenge slot 1 on `2.サポート選択`,
    a transient settle frame can show `通常・SPレッスン上限 合計+30` and `2.サポート選択` without `20/20`.
    `ProduceGuard` must still hard-block that transient frame, while `equip_challenge` waits for `20/20`
    to settle before tapping `チャレンジPアイテム2`."""
    from gk.agent.produce_guard import GuardBlocked

    monkeypatch.setattr(z, "PRESET_SETTLE_TIMEOUT_S", 1.0)
    monkeypatch.setattr(z, "PRESET_SETTLE_POLL_S", 0.0)

    base = scene("step2-support-20")
    transient = _step2_without_preset_counter(base, total=30)
    assert z.challenge_anchor(transient) is not None
    assert z.preset_counter(transient) is None

    # Guard must remain strictly fail-closed on the transient frame.
    with pytest.raises(GuardBlocked) as exc_info:
        ProduceGuard().check_tap(transient, "チャレンジPアイテム2", "open Challenge P-item slot 2")
    assert exc_info.value.category == "setup_preset_protected"

    # Saved Live Run #30 paused frame check (when present on this host).
    live_paused3 = Path("/tmp/run30_kotone_paused3_scene.json")
    if live_paused3.exists():
        raw_live = json.loads(live_paused3.read_text())["payload"]
        pc = z.preset_counter(raw_live)
        assert pc is not None and (pc[1], pc[2]) == (20, 20)
        panel = z.challenge_panel(raw_live)
        assert panel is not None and panel.total == 30 and len(panel.slots) == 3
        st = produce.ProduceState(run_id="t", idol="藤田ことね【ガラクタロード】", plan="センス", difficulty="legend", dry_run=False)
        rep = produce.scout_scene(raw_live, state=st, guard=ProduceGuard())
        assert rep["screen"] == "setup_wizard"
        assert rep["parsed"]["step"] == "step2_support"
        assert rep["recommendation"]["action"] == "write_slot20"

    class TransientAfterSlot1Game(FakeGame):
        def __init__(self):
            super().__init__(["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"])
            self.pending_reads: list[dict] = []

        def raw(self) -> dict:
            self.ts += 1
            if self.pending_reads:
                s = {**self.pending_reads.pop(0), "ts": self.ts}
                self.service.scene_raw = s
                return s
            return super().raw()

        async def tap(self, el, why, point=None):
            await super().tap(el, why, point=point)
            if el.text == "決定" and len(self.equipped) == 1:
                # Emit two transient frames without 20/20 before the settled step 2 frame.
                self.pending_reads.extend([transient, transient])

    g = TransientAfterSlot1Game()
    w = z.Writer(g, ProduceGuard(), "センス")
    got = asyncio.run(
        w.equip_challenge(
            base,
            ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"],
            ["vi", "da", "vo"],
        )
    )
    assert got == ["メイクアップミラー", "ポータブルスピーカー", "ボイスレコーダー"]
    assert g.equipped == got
    assert g.pending_reads == []


def test_wave71f_equip_challenge_fails_closed_on_wrong_preset_and_missing_counter(monkeypatch):
    """Wave 71F fail-closed negatives: `equip_challenge` must refuse wrong preset (19/20) immediately
    with zero retries and zero taps, refuse persistent missing preset counter after timeout with zero
    taps, and keep `ProduceGuard` strictly blocking 19/20."""
    from gk.agent.produce_guard import GuardBlocked

    monkeypatch.setattr(z, "PRESET_SETTLE_TIMEOUT_S", 0.03)
    monkeypatch.setattr(z, "PRESET_SETTLE_POLL_S", 0.005)

    base = scene("step2-support-20")
    step2_19 = _step2_with_preset(base, 19, 20)
    transient = _step2_without_preset_counter(base, total=30)

    # Guard must remain strictly fail-closed on preset 19/20.
    with pytest.raises(GuardBlocked) as exc_info:
        ProduceGuard().check_tap(step2_19, "チャレンジPアイテム2", "open Challenge P-item slot 2")
    assert exc_info.value.category == "setup_preset_protected"

    class CountingStepGame(FakeGame):
        def __init__(self, forced_reads: list[dict]):
            super().__init__(["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"])
            self.forced_reads = list(forced_reads)
            self.reads = 0

        def raw(self) -> dict:
            self.reads += 1
            self.ts += 1
            s = {**(self.forced_reads.pop(0) if self.forced_reads else transient), "ts": self.ts}
            self.service.scene_raw = s
            return s

    # Negative 1: wrong preset (19/20) at entry fails immediately with 0 reads and 0 taps.
    g_wrong = CountingStepGame([base])
    w_wrong = z.Writer(g_wrong, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20/20 \(read 19/20\): slot 20 only"):
        asyncio.run(w_wrong.equip_challenge(step2_19, ["メイクアップミラー"], ["vi", "da", "vo"]))
    assert g_wrong.reads == 0 and g_wrong.taps == []

    # Negative 2: persistent missing preset counter times out with 0 taps.
    g_missing = CountingStepGame([])
    w_missing = z.Writer(g_missing, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20/20 \(read nothing\): slot 20 only"):
        asyncio.run(w_missing.equip_challenge(transient, ["メイクアップミラー"], ["vi", "da", "vo"]))
    assert g_missing.reads >= 1 and g_missing.taps == []

    # Negative 3: wrong preset (19/20) appearing after slot 1 refuses slot 2 before tapping it.
    class WrongPresetAfterSlot1Game(FakeGame):
        def __init__(self):
            super().__init__(["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"])
            self.after_slot1 = False

        def raw(self) -> dict:
            if self.after_slot1 and self.current.startswith("step"):
                self.ts += 1
                s = {**step2_19, "ts": self.ts}
                self.service.scene_raw = s
                return s
            return super().raw()

        async def tap(self, el, why, point=None):
            await super().tap(el, why, point=point)
            if el.text == "決定" and len(self.equipped) == 1:
                self.after_slot1 = True

    g_late = WrongPresetAfterSlot1Game()
    w_late = z.Writer(g_late, ProduceGuard(), "センス")
    with pytest.raises(z.Stop, match=r"not on preset 20/20 \(read 19/20\): slot 20 only"):
        asyncio.run(w_late.equip_challenge(base, ["メイクアップミラー", "ポータブルスピーカー"], ["vi", "da", "vo"]))
    assert "チャレンジPアイテム1" in g_late.taps
    assert "チャレンジPアイテム2" not in g_late.taps


# ── Wave 72S: Challenge slot 2 dim-button `$20` OCR misread backed by `tile(class="item")` ──

_X11_CHALLENGE_PICKER_DIM_BUTTON_DOLLAR20_20261230 = {
    "ts": 1798648130.0645416,
    "size": [540, 960],
    "elements": [
        {"kind": "text", "box": [0.3185, 0.1875, 0.0889, 0.026], "text": "④30"},
        {"kind": "text", "box": [0.3352, 0.1688, 0.0519, 0.0198], "text": "0"},
        {"kind": "text", "box": [0.7222, 0.1802, 0.2352, 0.0323], "text": "合計④）+50"},
        {"kind": "text", "box": [0.7278, 0.1469, 0.2407, 0.0177], "text": "通常・SPレッスン上限"},
        {"kind": "button", "box": [0.5815, 0.1458, 0.1185, 0.0667], "text": "3 」", "state": "dim"},
        {"kind": "button", "box": [0.4315, 0.1406, 0.1389, 0.0781], "text": "$20", "state": "dim"},
        {"kind": "button", "box": [0.7926, 0.4677, 0.1481, 0.0312], "text": "外す", "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.525, 0.8889, 0.1187], "text": "通常·SPレッスン上限 好印象 ④ +20 ライバルのスコア", "state": "secondary"},
        {"kind": "button", "box": [0.0556, 0.6562, 0.8889, 0.1156], "text": "好印象 ④ +20 ライバルのスコア", "state": "secondary"},
        {"kind": "button", "box": [0.5222, 0.8771, 0.35, 0.0583], "text": "決定", "state": "primary"},
        {"kind": "text", "box": [0.1389, 0.0187, 0.0815, 0.0312], "text": "光景"},
        {"kind": "text", "box": [0.1426, 0.0406, 0.1648, 0.0365], "text": "篠澤広"},
        {"kind": "text", "box": [0.3204, 0.226, 0.3481, 0.0312], "text": "リップグロス(黄)"},
        {"kind": "text", "box": [0.3259, 0.4167, 0.2944, 0.0208], "text": "通常・SPレッスン上限"},
        {"kind": "text", "box": [0.737, 0.4104, 0.1463, 0.0323], "text": "④+20"},
        {"kind": "text", "box": [0.0519, 0.4719, 0.3907, 0.024], "text": "チャレンジPアイテム選択"},
        {"kind": "text", "box": [0.1426, 0.8885, 0.3, 0.0354], "text": "×キャンセル"},
        {"kind": "tile", "box": [0.3, 0.1458, 0.1185, 0.0667], "class": "item"},
        {"kind": "tile", "box": [0.437, 0.1458, 0.1222, 0.0667], "class": "item"},
    ],
}


def test_wave72s_dim_button_item_tile_dollar20_replay_raw_view_and_writer_fallback():
    """Wave 72S: Idol #3 (`篠澤広【光景】`, `/tmp/speedrun_paused17_scene.json`) replay — equipped
    Challenge slot 2 emitted as `button(state="dim", text="$20")` overlapping `tile(class="item")`
    is sanitized to `↑20` in both raw scenes and `View` (including `inv.Scraper.read` when
    `scene_raw.ts != view.ts`), allowing `slot20.Writer` and `produce.inspect_produce_screen`."""
    raw = _X11_CHALLENGE_PICKER_DIM_BUTTON_DOLLAR20_20261230
    sanitized = z.sanitize_challenge_badge_scene(raw)
    assert sanitized is not raw
    assert any(e.get("text") == "$20" for e in raw["elements"])  # input not mutated
    assert not any(e.get("text") == "$20" for e in sanitized["elements"])
    assert any(e.get("kind") == "button" and e.get("text") == "↑20" for e in sanitized["elements"])

    tapped: list[tuple[str, tuple[float, float]]] = []

    class PickerRun:
        def __init__(self, sc, *, stale_raw: bool = False):
            self.service = SimpleNamespace(scene_raw=({**sc, "ts": sc["ts"] - 1.0} if stale_raw else sc))
            self._view_sc = sc
            self.tapped_at = 0.0

        async def scene(self, want, what, timeout=12.0):
            return View.parse(self._view_sc)

        async def tap(self, el, why, point=None):
            tapped.append((el.text, point))

    # 1. `slot20.Writer.read` + `tap_el` pass cleanly both on live raw and on View-fallback path.
    for stale_raw in (False, True):
        tapped.clear()
        guard = ProduceGuard()
        w = z.Writer(PickerRun(raw, stale_raw=stale_raw), guard, "ロジック")
        got = asyncio.run(w.read(lambda s: z.challenge_picker(s) is not None, "the Challenge P-item picker"))
        cp = z.challenge_picker(got)
        assert cp is not None and cp["confirm"] is not None
        asyncio.run(w.tap_el(got, cp["confirm"], "equip リップグロス(黄) in Challenge slot 2"))
        assert len(tapped) == 1 and tapped[0][0] == "決定"
        assert guard.blocked_count == 0
        assert guard.audit_log[-1]["decision"] == "allow"

    # 2. `produce.inspect_produce_screen` + `scout_scene` classify cleanly on `View`.
    v = View.parse(raw)
    guard = ProduceGuard()
    info = produce.inspect_produce_screen(v, guard=guard)
    assert info.kind == "setup_wizard"
    assert info.setup_step == "challenge_item_picker"
    assert not info.danger.dangerous

    # 3. Replay saved `/tmp/speedrun_paused17_scene.json` directly when present on disk.
    saved = Path("/tmp/speedrun_paused17_scene.json")
    if saved.is_file():
        payload = json.loads(saved.read_text(encoding="utf-8"))["payload"]
        san_saved = z.sanitize_challenge_badge_scene(z.inv.mask_chrome(payload))
        assert not guard.classify(san_saved).dangerous
        info_saved = produce.inspect_produce_screen(View.parse(payload), guard=guard)
        assert info_saved.kind == "setup_wizard" and not info_saved.danger.dangerous


def test_wave72s_dim_button_challenge_badge_sanitizer_strictly_fail_closed():
    """Wave 72S fail-closed negatives: `button("$20")` is NEVER sanitized unless `state == "dim"`
    AND backed by an overlapping `tile(class="item")` (IoU >= 0.5) on a dialog-free, disqualifier-free
    Challenge picker/panel with a valid bonus amount (`10..50`)."""
    guard = ProduceGuard()
    base = _X11_CHALLENGE_PICKER_DIM_BUTTON_DOLLAR20_20261230

    # 1. Non-dim buttons (`primary`, `secondary`, `""`) even overlapping `tile(class="item")` -> blocked.
    for state in ("primary", "secondary", ""):
        sc = {
            **base,
            "elements": [
                {**e, "state": state} if e.get("text") == "$20" else e
                for e in base["elements"]
            ],
        }
        assert z.sanitize_challenge_badge_scene(sc) is sc
        assert guard.classify(z.sanitize_challenge_badge_scene(sc)).dangerous

    # 2. `state == "dim"` without overlapping `tile(class="item")` -> blocked.
    sc_no_tile = {
        **base,
        "elements": [
            e for e in base["elements"]
            if not (e.get("kind") == "tile" and abs(e["box"][0] - 0.437) < 0.01)
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_no_tile) is sc_no_tile
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_no_tile)).dangerous

    # 3. `state == "dim"` overlapping `tile(class="card")` (not `"item"`) -> blocked.
    sc_card_tile = {
        **base,
        "elements": [
            ({**e, "class": "card"} if (e.get("kind") == "tile" and abs(e["box"][0] - 0.437) < 0.01) else e)
            for e in base["elements"]
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_card_tile) is sc_card_tile
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_card_tile)).dangerous

    # 4. `state == "dim"` with low-IoU non-overlapping `tile(class="item")` -> blocked.
    sc_shifted_tile = {
        **base,
        "elements": [
            ({**e, "box": [0.55, 0.1458, 0.1222, 0.0667]}
             if (e.get("kind") == "tile" and abs(e["box"][0] - 0.437) < 0.01) else e)
            for e in base["elements"]
        ],
    }
    assert z.sanitize_challenge_badge_scene(sc_shifted_tile) is sc_shifted_tile
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_shifted_tile)).dangerous

    # 5. Dialog or billing cue present -> blocked.
    sc_dialog = {
        **base,
        "elements": [*base["elements"], {"kind": "dialog", "box": [0.1, 0.3, 0.8, 0.4], "text": "確認"}],
    }
    assert z.sanitize_challenge_badge_scene(sc_dialog) is sc_dialog
    assert guard.classify(z.sanitize_challenge_badge_scene(sc_dialog)).dangerous

    for cue in ("購入", "ショップ", "ジュエル", "300円"):
        sc_cue = {
            **base,
            "elements": [*base["elements"], {"kind": "text", "box": [0.1, 0.1, 0.2, 0.03], "text": cue}],
        }
        assert z.sanitize_challenge_badge_scene(sc_cue) is sc_cue
        assert guard.classify(z.sanitize_challenge_badge_scene(sc_cue)).dangerous

    # 6. Non-bonus prices (`$9.99`, `¥160`, `$100`) on `dim` button overlapping item tile -> blocked.
    for price in ("$9.99", "¥160", "$100"):
        sc_price = {
            **base,
            "elements": [
                {**e, "text": price} if e.get("text") == "$20" else e
                for e in base["elements"]
            ],
        }
        assert z.sanitize_challenge_badge_scene(sc_price) is sc_price
        assert guard.classify(z.sanitize_challenge_badge_scene(sc_price)).dangerous


# ── 2027-01-02 Wave 78G: Slot-20 memory picker traversal speedup & fail-closed guards ──


class _SyntheticMemoryGrid150:
    """Hermetic 150-memory (50 rows x 3 cols) scrollable picker using real `grid_tiles`, `list_shift`,
    `memory_thumbnail.shortlist_any`, `memory_thumbnail.selected`, and `ProduceGuard`."""

    COLS = ((24, 184), (190, 350), (356, 516))
    TILE_H = 90
    ROW_PITCH = 103
    BAND_Y0 = 414
    BAND_Y1 = 660
    W, H = 540, 960

    def __init__(
        self,
        tmp_path: Path,
        *,
        n_memories: int = 150,
        wheel_px_per_notch: float | None = 40.0,
        write_icons_for: set[int] | None = None,
        duplicate_card_rows: dict[int, tuple[str, str]] | None = None,
        inject_danger_at_scroll: int | None = None,
        danger_textured: bool = False,
        inject_danger_on_fast_forward: bool = False,
        reorder_after_first_pick: tuple[int, int] | None = None,
        override_plan_header: dict[int, str] | None = None,
        initial_slots: list[int | None] | None = None,
    ):
        import numpy as np

        self.n_memories = n_memories
        self.wheel_px_per_notch = wheel_px_per_notch
        self.inject_danger_at_scroll = inject_danger_at_scroll
        self.danger_textured = danger_textured
        self.inject_danger_on_fast_forward = inject_danger_on_fast_forward
        self.danger_triggered = False
        self.danger_trigger_wheel_calls: int | None = None
        self.wheel_notches_log: list[int] = []
        self.reorder_after_first_pick = reorder_after_first_pick
        self.override_plan_header = override_plan_header or {}
        self.ts = 1.0
        self.tapped_at = 0.0
        self.in_picker = False
        self.active_slot: int | None = None
        self.scroll_y = 0
        self.selected_idx = 0
        self.slots: list[int | None] = list(initial_slots) if initial_slots is not None else [None, None, None, None]
        self.order: list[int] = list(range(n_memories))
        self.picks_done = 0

        # Telemetry
        self.wheel_calls = 0
        self.drag_calls = 0
        self.tile_taps = 0
        self.ocr_reads = 0
        self.header_flips = 0
        self.cancel_taps = 0
        self.confirm_taps = 0
        self.header_page = 1

        # Build deterministic distinct icons + inventory records
        rng = np.random.default_rng(7807)
        self.icons: dict[int, np.ndarray] = {}
        self.inventory: list[dict] = []
        zukan_cards: list[dict] = []
        icons_dir = tmp_path / "zukan" / "icons" / "card"
        icons_dir.mkdir(parents=True, exist_ok=True)
        dup_map = duplicate_card_rows or {}
        shared_icon_by_name: dict[str, np.ndarray] = {}
        for idx in range(n_memories):
            if idx in dup_map:
                cname, ability = dup_map[idx]
            else:
                cname = f"カード{idx:03d}+"
                ability = f"アビリティ効果{idx:03d}パラメータ+3.0%"
            if cname in shared_icon_by_name:
                icon = shared_icon_by_name[cname]
            else:
                # High-contrast unique 64x64 patch per distinct card so list_shift & template match are exact.
                icon = rng.integers(30, 225, (16, 16, 3), dtype=np.uint8)
                icon = cv2.resize(icon, (64, 64), interpolation=cv2.INTER_NEAREST)
                shared_icon_by_name[cname] = icon
            self.icons[idx] = icon
            self.inventory.append({
                "idx": idx,
                "plan": "ロジック",
                "phase": "ProduceStart",
                "cards": [{"name": cname, "upgraded": cname.endswith("+"), "produce": True}],
                "abilities": [{"id": f"ab-{idx:03d}", "text": ability}],
            })
            if write_icons_for is None or idx in write_icons_for:
                if not any(c["name"] == cname for c in zukan_cards):
                    cid = 1000 + idx
                    zukan_cards.append({"id": cid, "name": cname})
                    cv2.imwrite(str(icons_dir / f"{cid:04d}.png"), icon)
        (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"card": zukan_cards}}))

        # Pre-render the full scrollable canvas so rendering any scroll_y is an O(1) slice.
        n_rows = (n_memories + 2) // 3
        self.canvas_h = 25 + n_rows * self.ROW_PITCH + 200
        self.max_scroll = max(0, 25 + n_rows * self.ROW_PITCH - (self.BAND_Y1 - self.BAND_Y0) + 12)
        self._canvas = self._render_canvas()
        self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=tmp_path))
        self._step3_base = scene("step3-memory-20-empty")
        self._step3_grid = z.setup_slot_grid(self._step3_base, memory=True)
        assert self._step3_grid is not None
        if wheel_px_per_notch is not None:
            self.wheel = self._wheel_impl  # expose wheel only on DMM/x11 mode

    def _render_canvas(self) -> "np.ndarray":
        import numpy as np

        canvas = np.full((self.canvas_h, self.W, 3), 245, dtype=np.uint8)
        rng = np.random.default_rng(12345)
        for pos, mem_idx in enumerate(self.order):
            row, col = divmod(pos, 3)
            x0, x1 = self.COLS[col]
            y0 = 25 + row * self.ROW_PITCH
            y1 = y0 + self.TILE_H
            # Tile background (non-white card body with unique texture for strip matching)
            tile = np.full((self.TILE_H, x1 - x0, 3), 60, dtype=np.uint8)
            tile[:, :, 0] = 55 + (mem_idx * 17) % 120
            tile[:, :, 1] = 55 + (mem_idx * 31) % 120
            tile[:, :, 2] = 55 + (mem_idx * 47) % 120
            noise = rng.integers(0, 45, (self.TILE_H // 6, (x1 - x0) // 6, 3), dtype=np.uint8)
            tile = np.clip(tile.astype(np.int16) + cv2.resize(noise, (x1 - x0, self.TILE_H), interpolation=cv2.INTER_NEAREST), 0, 210).astype(np.uint8)
            # Embed 62x62 card icon inside lower-left area matching memory_thumbnail.shortlist crop
            sz = 62
            icon_rs = cv2.resize(self.icons[mem_idx], (sz, sz), interpolation=cv2.INTER_AREA)
            iy0 = self.TILE_H - sz - 3
            ix0 = 6
            tile[iy0:iy0 + sz, ix0:ix0 + sz] = icon_rs
            canvas[y0:y1, x0:x1] = tile
        return canvas

    def _current_step3_scene(self) -> dict:
        els = [e for e in self._step3_base["elements"]]
        for i, val in enumerate(self.slots):
            if val is not None:
                x0, y0, x1, y1 = self._step3_grid.cells[i]
                # Remove centered empty `+` marker and put a populated label
                els = [
                    e for e in els
                    if not (
                        x0 <= e["box"][0] + e["box"][2] / 2 <= x1
                        and y0 <= e["box"][1] + e["box"][3] / 2 <= y1
                    )
                ]
                els.append({
                    "kind": "text",
                    "box": [x0 + 0.02, y0 + 0.02, 0.20, 0.03],
                    "text": f"MEM{val}",
                })
        return {"ts": self.ts, "elements": els}

    def _is_danger_active(self) -> bool:
        if self.danger_triggered:
            return True
        return self.inject_danger_at_scroll is not None and (self.wheel_calls + self.drag_calls) >= self.inject_danger_at_scroll

    def _current_picker_scene(self) -> dict:
        if self._is_danger_active():
            return {
                "ts": self.ts,
                "elements": [
                    {"kind": "dialog", "box": [0.08, 0.28, 0.84, 0.44], "text": "ジュエル購入確認"},
                    {"kind": "text", "box": [0.15, 0.40, 0.70, 0.05], "text": "有償ジュエル300円を購入しますか？"},
                    {"kind": "button", "box": [0.52, 0.62, 0.30, 0.06], "text": "購入する", "state": "primary"},
                ],
            }
        rec = self.inventory[self.selected_idx]
        cname = z.memory_card(rec)["name"]
        plan_hdr = self.override_plan_header.get(self.selected_idx, "ロジックのみ")
        els: list[dict] = [
            {"kind": "text", "box": [0.08, 0.16, 0.30, 0.025], "text": "獲得可能スキルカード"},
            {"kind": "text", "box": [0.42, 0.16, 0.28, 0.025], "text": "開始時に獲得"},
            {"kind": "text", "box": [0.08, 0.20, 0.36, 0.028], "text": cname},
            {"kind": "text", "box": [0.08, 0.24, 0.24, 0.024], "text": plan_hdr},
            {"kind": "text", "box": [0.448, 0.400, 0.104, 0.031], "text": f"{self.header_page}/2"},
            {"kind": "text", "box": [0.796, 0.688, 0.154, 0.021], "text": "プラン適正"},
            {"kind": "button", "box": [0.074, 0.779, 0.852, 0.059], "text": "所持メモリー レンタル", "state": "secondary"},
            {"kind": "button", "box": [0.126, 0.875, 0.356, 0.063], "text": "×キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.518, 0.875, 0.356, 0.063], "text": "決定", "state": "primary"},
        ]
        if self.header_page == 2:
            # Replace page-1 card header with page-2 ability lines
            els = [e for e in els if e["text"] not in ("獲得可能スキルカード", "開始時に獲得", cname)]
            for k, ab in enumerate(rec.get("abilities") or []):
                els.append({"kind": "text", "box": [0.08, 0.18 + k * 0.04, 0.75, 0.03], "text": ab["text"]})
        # Emit 編成中 badges on tiles currently equipped in any slot
        equipped_set = {v for v in self.slots if v is not None}
        for pos, mem_idx in enumerate(self.order):
            if mem_idx not in equipped_set:
                continue
            row, col = divmod(pos, 3)
            x0, x1 = self.COLS[col]
            y0 = self.BAND_Y0 + 25 + row * self.ROW_PITCH - self.scroll_y
            y1 = y0 + self.TILE_H
            if y0 >= self.BAND_Y0 and y1 <= self.BAND_Y1:
                els.append({
                    "kind": "text",
                    "box": [x0 / self.W + 0.02, y0 / self.H + 0.01, 0.10, 0.025],
                    "text": "編成中",
                })
        return {"ts": self.ts, "elements": els}

    async def frame(self, part=None):
        import numpy as np

        img = np.full((self.H, self.W, 3), 245, dtype=np.uint8)
        if not self.in_picker:
            return img
        if self._is_danger_active():
            if self.danger_textured:
                # High-contrast textured modal dialog (strip.std() >= 8) covering the list band with no tile grid.
                band_h = self.BAND_Y1 - self.BAND_Y0
                yy, xx = np.indices((band_h, self.W))
                modal = np.full((band_h, self.W, 3), 45, dtype=np.uint8)
                modal[(xx // 12 + yy // 12) % 2 == 0] = (140, 95, 70)
                modal[30:band_h - 30, 50:self.W - 50] = (230, 225, 220)
                modal[55:75, 90:self.W - 90] = (30, 30, 180)
                modal[110:155, 110:self.W - 110] = (40, 140, 240)
                img[self.BAND_Y0:self.BAND_Y1, :] = modal
            else:
                # Dialog covers the list band completely (dark overlay)
                img[self.BAND_Y0:self.BAND_Y1, :] = 35
            return img
        band_h = self.BAND_Y1 - self.BAND_Y0
        img[self.BAND_Y0:self.BAND_Y1, :] = self._canvas[self.scroll_y:self.scroll_y + band_h, :]
        # Draw orange selection ring around `self.selected_idx` if currently visible
        pos = self.order.index(self.selected_idx)
        row, col = divmod(pos, 3)
        x0, x1 = self.COLS[col]
        y0 = self.BAND_Y0 + 25 + row * self.ROW_PITCH - self.scroll_y
        y1 = y0 + self.TILE_H
        if y0 >= self.BAND_Y0 + 2 and y1 <= self.BAND_Y1 - 2:
            # BGR orange border along the tile perimeter (leaving the white column gutters intact)
            cv2.rectangle(img, (x0 + 1, y0 + 1), (x1 - 1, y1 - 1), (0, 128, 255), 3)
        return img

    async def scene(self, want=lambda v: True, what="", timeout=12.0) -> View:
        self.ts += 1.0
        self.ocr_reads += 1
        s = self._current_picker_scene() if self.in_picker else self._current_step3_scene()
        self.service.scene_raw = s
        return View.parse(s)

    async def step(self, text, kind="info"):
        pass

    async def still(self, region, hold=0.12, timeout=3.0, moved_from=None):
        return await self.frame()

    async def _wheel_impl(self, x: float, y: float, notches: int) -> None:
        self.wheel_calls += 1
        self.wheel_notches_log.append(notches)
        if self.inject_danger_on_fast_forward and notches >= 4 and not self.danger_triggered:
            self.danger_triggered = True
            self.danger_trigger_wheel_calls = self.wheel_calls
        dy = round(notches * (self.wheel_px_per_notch or 0.0))
        self.scroll_y = max(0, min(self.max_scroll, self.scroll_y + dy))
        self.tapped_at = self.ts

    async def drag(self, start, end, why="", **kw) -> None:
        self.drag_calls += 1
        dy_px = round((start[1] - end[1]) * self.H)
        # Match real Unity drag touch slop (~8 px)
        if dy_px > 0:
            dy_px = max(0, dy_px - 8)
        elif dy_px < 0:
            dy_px = min(0, dy_px + 8)
        self.scroll_y = max(0, min(self.max_scroll, self.scroll_y + dy_px))
        self.tapped_at = self.ts

    async def tap(self, el, why, point=None) -> None:
        x, y = point or el.centre
        self.tapped_at = self.ts
        if not self.in_picker:
            for i, (x0, y0, x1, y1) in enumerate(self._step3_grid.cells):
                if x0 <= x <= x1 and y0 <= y <= y1:
                    self.in_picker = True
                    self.active_slot = i
                    self.scroll_y = 0  # real game resets scroll to top on every open
                    self.header_page = 1
                    cur = self.slots[i]
                    self.selected_idx = cur if cur is not None else self.order[0]
                    return
            raise AssertionError(f"tap outside step3 grid: {el.text} ({x},{y})")
        if "キャンセル" in el.text:
            self.cancel_taps += 1
            self.in_picker = False
            self.active_slot = None
            return
        if "決定" in el.text:
            self.confirm_taps += 1
            assert self.active_slot is not None
            self.slots[self.active_slot] = self.selected_idx
            self.in_picker = False
            self.active_slot = None
            self.picks_done += 1
            if self.picks_done == 1 and self.reorder_after_first_pick is not None:
                a_idx, new_pos = self.reorder_after_first_pick
                self.order.remove(a_idx)
                self.order.insert(new_pos, a_idx)
                self._canvas = self._render_canvas()
            return
        if el.text == "›":
            self.header_flips += 1
            self.header_page = 2
            return
        if el.text == "‹":
            self.header_flips += 1
            self.header_page = 1
            return
        if "タイル" in el.text:
            self.tile_taps += 1
            px, py = x * self.W, y * self.H
            for pos, mem_idx in enumerate(self.order):
                row, col = divmod(pos, 3)
                x0, x1 = self.COLS[col]
                y0 = self.BAND_Y0 + 25 + row * self.ROW_PITCH - self.scroll_y
                y1 = y0 + self.TILE_H
                if x0 <= px <= x1 and y0 <= py <= y1:
                    self.selected_idx = mem_idx
                    self.header_page = 1
                    return
            raise AssertionError(f"tile tap missed all tiles: ({px},{py}) scroll_y={self.scroll_y}")


def test_wave78g_memory_picker_150_grid_speedup_wheel_and_drag(tmp_path, monkeypatch):
    """Wave 78G: On a realistic 150-memory (50-row) grid with 4 targets including deep row 48 (#145, beyond
    the old `range(40)` cap) and two targets sharing the same row, verify:
    1) DMM/x11 wheel + multi-target + cleared_offset + no per-scroll OCR selects all 4 targets cleanly with
       dramatically fewer scrolls, tile taps, and OCR reads than the old 4-pass 118 px/scroll baseline;
    2) Drag-only (no wheel, no thumbnails) multi-target + cleared_offset cuts tile checks by ~2x vs naive
       per-target full scans (49 rows inspected instead of 3+15+30+48 = 96 rows)."""
    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(z.asyncio, "sleep", _fast_sleep)

    # Targets at rows 3 (#10), 15 (#46), 30 (#90 & #92 sharing row 30!), and 48 (#145, past old 40-scroll cap!)
    # Wait: 4 targets across rows 3, 15, 30, 48 -> put #145 first to verify multi-target picks closest first!
    target_idxs = [145, 92, 10, 46]

    # Case 1: DMM/x11 wheel + thumbnails
    d1 = tmp_path / "dmm"
    d1.mkdir()
    g_dmm = _SyntheticMemoryGrid150(d1, n_memories=150, wheel_px_per_notch=40.0)
    w_dmm = z.Writer(g_dmm, ProduceGuard(), "ロジック")
    targets = [g_dmm.inventory[i] for i in target_idxs]
    asyncio.run(w_dmm.write_memories(g_dmm._current_step3_scene(), targets, g_dmm.inventory, lambda n: {"name": n}))

    assert sorted(g_dmm.slots) == sorted(target_idxs)
    # Old baseline on this exact 150-memory layout: ~115+ scrolls (range(40) cap + Pass 2), ~70+ tile taps, ~120+ OCR reads.
    # New Wave 78G: single pass with calibrated wheel jumps -> <= 58 wheel calls (~11 s), 4 tile taps, <= 20 OCR reads!
    assert g_dmm.tile_taps == 4
    assert g_dmm.wheel_calls <= 58
    assert g_dmm.drag_calls == 0
    assert g_dmm.ocr_reads <= 20

    # Case 2: Same-row pair (#90 col 0 and #92 col 2 on row 30) + deep #145 (row 48) + #10 (row 3)
    d_same = tmp_path / "same_row"
    d_same.mkdir()
    same_targets_idx = [145, 90, 92, 10]
    g_same = _SyntheticMemoryGrid150(d_same, n_memories=150, wheel_px_per_notch=40.0)
    w_same = z.Writer(g_same, ProduceGuard(), "ロジック")
    asyncio.run(w_same.write_memories(
        g_same._current_step3_scene(),
        [g_same.inventory[i] for i in same_targets_idx],
        g_same.inventory,
        lambda n: {"name": n},
    ))
    assert sorted(g_same.slots) == sorted(same_targets_idx)
    assert g_same.tile_taps == 4

    # Case 3: Drag-only (ADB) WITHOUT thumbnails — verifies ~2x reduction in tile checks from multi-target + cleared_offset!
    # Naive per-target full scan for rows 3, 15, 30, 48 would check (4+16+31+49)*3 = 300 tiles!
    d2 = tmp_path / "adb_nothumb"
    d2.mkdir()
    g_adb = _SyntheticMemoryGrid150(d2, n_memories=150, wheel_px_per_notch=None, write_icons_for=set())
    w_adb = z.Writer(g_adb, ProduceGuard(), "ロジック")
    targets_adb = [g_adb.inventory[i] for i in target_idxs]
    asyncio.run(w_adb.write_memories(g_adb._current_step3_scene(), targets_adb, g_adb.inventory, lambda n: {"name": n}))

    assert sorted(g_adb.slots) == sorted(target_idxs)
    # Single-pass monotonic traversal checks each row ~once (+1 overlap row per pick): <= 170 tile taps (vs ~300 naive).
    assert g_adb.tile_taps <= 170


def test_wave78g_initial_slot_scan_skips_non_target_page2_and_extra_read(tmp_path, monkeypatch):
    """Wave 78G: Initial 4-slot scan passes `target_idxs` so non-target ambiguous slots do 0 header page-2
    flips, and reuses the settled page-1 scene instead of doing an extra `self.read()` before cancel."""
    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(z.asyncio, "sleep", _fast_sleep)

    # Slots 0 & 1 hold ambiguous non-target memories (#2 & #3 share card name); target is #4 & #5 (also sharing a card name).
    dups = {
        2: ("重複非ターゲット+", "【ロジック専用】レッスン開始時、元気+4"),
        3: ("重複非ターゲット+", "ボーカルパラメータボーナス+3.5%"),
        4: ("重複ターゲット+", "【ロジック専用】1次オーディション開始時、50%の確率でやる気+2"),
        5: ("重複ターゲット+", "ビジュアルレッスンボーナス+6.0%"),
    }
    g = _SyntheticMemoryGrid150(
        tmp_path,
        n_memories=18,
        wheel_px_per_notch=40.0,
        duplicate_card_rows=dups,
        initial_slots=[2, 4, None, None],
    )
    w = z.Writer(g, ProduceGuard(), "ロジック")
    targets = [g.inventory[4], g.inventory[5]]
    asyncio.run(w.write_memories(g._current_step3_scene(), targets, g.inventory, lambda n: {"name": n}))

    # Slot 1 (#4) was kept (1 page-2 flip pair = 2 taps: › and ‹); slot 0 (#2) did 0 page-2 flips!
    # Then slot 0 wrote #5 (1 more page-2 flip pair = 2 taps: › and ‹) -> total 4 flip taps.
    assert g.slots[1] == 4
    assert 5 in g.slots
    assert g.header_flips == 4


def test_wave78g_fail_closed_safety_invariants(tmp_path, monkeypatch):
    """Wave 78G: Strictly verify all fail-closed safety invariants:
    1) Wheel overshoot (> max_safe_shift) undoes, disables wheel, falls back to drag with zero skipped rows;
    2) Wheel no-op (0 px/notch) probes with drag, disables wheel, completes cleanly;
    3) Re-ordered list invalidating `cleared_offset` falls back to top and still finds all targets;
    4) Duplicate target memory refuses immediately with Stop (0 taps);
    5) Missing memory exhausts fallback, cancels picker cleanly, raises Stop;
    6) Wrong-plan memory header refuses before 決定 (plan guard intact);
    7) Danger/billing dialog appearing mid-scroll stops immediately via ProduceGuard (0 taps on dialog)."""
    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(z.asyncio, "sleep", _fast_sleep)

    # 1a. High-sensitivity wheel (120 px/notch <= max_safe_shift 148 px) -> 1-notch probe auto-calibrates safely!
    d1a = tmp_path / "high_sens_wheel"
    d1a.mkdir()
    g1a = _SyntheticMemoryGrid150(d1a, n_memories=30, wheel_px_per_notch=120.0)
    w1a = z.Writer(g1a, ProduceGuard(), "ロジック")
    asyncio.run(w1a.write_memories(g1a._current_step3_scene(), [g1a.inventory[25]], g1a.inventory, lambda n: {"name": n}))
    assert w1a._wheel_disabled is False
    assert w1a._wheel_px_per_notch is not None and 115.0 <= w1a._wheel_px_per_notch <= 125.0
    assert 25 in g1a.slots

    # 1b. Wheel overshoot (180 px/notch > max_safe_shift 148 px) -> 1-notch probe detects overshoot, undoes, falls back to drag!
    d1 = tmp_path / "overshoot"
    d1.mkdir()
    g1 = _SyntheticMemoryGrid150(d1, n_memories=30, wheel_px_per_notch=180.0)
    w1 = z.Writer(g1, ProduceGuard(), "ロジック")
    asyncio.run(w1.write_memories(g1._current_step3_scene(), [g1.inventory[25]], g1.inventory, lambda n: {"name": n}))
    assert w1._wheel_disabled is True
    assert g1.drag_calls > 0
    assert 25 in g1.slots

    # 2. Wheel no-op (0 px/notch) -> first-scroll probe detects no movement and switches to drag
    d2 = tmp_path / "noop_wheel"
    d2.mkdir()
    g2 = _SyntheticMemoryGrid150(d2, n_memories=30, wheel_px_per_notch=0.0)
    w2 = z.Writer(g2, ProduceGuard(), "ロジック")
    asyncio.run(w2.write_memories(g2._current_step3_scene(), [g2.inventory[22]], g2.inventory, lambda n: {"name": n}))
    assert w2._wheel_disabled is True
    assert g2.drag_calls > 0
    assert 22 in g2.slots

    # 3. List re-orders between opens so remaining target moves ABOVE cleared_offset -> retry from top finds it!
    d3 = tmp_path / "reorder"
    d3.mkdir()
    # Pick #1 finds #24 (row 8 -> cleared_offset ~row 8); after pick #1, #27 moves to row 0 (above cleared_offset!)
    g3 = _SyntheticMemoryGrid150(d3, n_memories=36, wheel_px_per_notch=40.0, reorder_after_first_pick=(27, 1))
    w3 = z.Writer(g3, ProduceGuard(), "ロジック")
    asyncio.run(w3.write_memories(
        g3._current_step3_scene(),
        [g3.inventory[24], g3.inventory[27]],
        g3.inventory,
        lambda n: {"name": n},
    ))
    assert sorted(v for v in g3.slots if v is not None) == [24, 27]

    # 4. Duplicate target memory -> fails closed immediately with 0 taps
    d4 = tmp_path / "dupe"
    d4.mkdir()
    g4 = _SyntheticMemoryGrid150(d4, n_memories=12, wheel_px_per_notch=40.0)
    w4 = z.Writer(g4, ProduceGuard(), "ロジック")
    with pytest.raises(z.Stop, match="duplicate"):
        asyncio.run(w4.write_memories(
            g4._current_step3_scene(),
            [g4.inventory[3], g4.inventory[3]],
            g4.inventory,
            lambda n: {"name": n},
        ))
    assert w4.taps == 0

    # 5. Missing memory -> exhausts fallback, cancels picker cleanly, raises Stop
    d5 = tmp_path / "missing"
    d5.mkdir()
    g5 = _SyntheticMemoryGrid150(d5, n_memories=15, wheel_px_per_notch=40.0)
    w5 = z.Writer(g5, ProduceGuard(), "ロジック")
    ghost = {
        "idx": 999,
        "plan": "ロジック",
        "phase": "ProduceStart",
        "cards": [{"name": "存在しないカード+", "upgraded": True, "produce": True}],
        "abilities": [],
    }
    with pytest.raises(z.Stop, match="not found"):
        asyncio.run(w5.write_memories(
            g5._current_step3_scene(), [ghost], [*g5.inventory, ghost], lambda n: {"name": n}
        ))
    assert g5.cancel_taps >= 1
    assert g5.confirm_taps == 0

    # 6a. Header/inventory plan mismatch -> `_identify_memory` refuses match (0 confirms)
    d6a = tmp_path / "plan_mismatch_hdr"
    d6a.mkdir()
    g6a = _SyntheticMemoryGrid150(d6a, n_memories=12, wheel_px_per_notch=40.0, override_plan_header={8: "センスのみ"})
    w6a = z.Writer(g6a, ProduceGuard(), "ロジック")
    with pytest.raises(z.Stop, match="not found"):
        asyncio.run(w6a.write_memories(g6a._current_step3_scene(), [g6a.inventory[8]], g6a.inventory, lambda n: {"name": n}))
    assert g6a.confirm_taps == 0

    # 6b. Wrong-plan memory (センス memory for ロジック idol) -> post-match plan guard refuses before 決定!
    d6 = tmp_path / "wrong_plan"
    d6.mkdir()
    g6 = _SyntheticMemoryGrid150(d6, n_memories=12, wheel_px_per_notch=40.0, override_plan_header={8: "センスのみ"})
    g6.inventory[8]["plan"] = "センス"
    w6 = z.Writer(g6, ProduceGuard(), "ロジック")
    with pytest.raises(z.Stop, match="plan guard"):
        asyncio.run(w6.write_memories(g6._current_step3_scene(), [g6.inventory[8]], g6.inventory, lambda n: {"name": n}))
    assert g6.confirm_taps == 0

    # 7a. Danger / billing modal (solid overlay) appearing mid-scroll -> stops immediately with ZERO undo/drag!
    d7 = tmp_path / "danger_mid_scroll"
    d7.mkdir()
    g7 = _SyntheticMemoryGrid150(d7, n_memories=45, wheel_px_per_notch=40.0, inject_danger_at_scroll=3)
    w7 = z.Writer(g7, ProduceGuard(), "ロジック")
    with pytest.raises(z.Stop, match="unexpected screen"):
        asyncio.run(w7.write_memories(g7._current_step3_scene(), [g7.inventory[40]], g7.inventory, lambda n: {"name": n}))
    assert g7.wheel_calls == 3
    assert g7.drag_calls == 0
    assert g7.confirm_taps == 0

    # 7b. Textured danger modal (strip.std() >= 8) appearing mid-scroll -> stops immediately with ZERO undo/drag!
    d7b = tmp_path / "danger_textured_mid_scroll"
    d7b.mkdir()
    g7b = _SyntheticMemoryGrid150(
        d7b, n_memories=45, wheel_px_per_notch=40.0, inject_danger_at_scroll=3, danger_textured=True
    )
    w7b = z.Writer(g7b, ProduceGuard(), "ロジック")
    with pytest.raises(z.Stop, match="unexpected screen"):
        asyncio.run(w7b.write_memories(g7b._current_step3_scene(), [g7b.inventory[40]], g7b.inventory, lambda n: {"name": n}))
    assert g7b.wheel_calls == 3
    assert g7b.drag_calls == 0
    assert g7b.confirm_taps == 0

    # 7c. Danger modal appearing during `_fast_forward_grid` coarse burst -> ZERO extra wheels, ZERO drags!
    d7c = tmp_path / "danger_fast_forward"
    d7c.mkdir()
    g7c = _SyntheticMemoryGrid150(
        d7c,
        n_memories=75,
        wheel_px_per_notch=40.0,
        danger_textured=True,
        inject_danger_on_fast_forward=True,
    )
    w7c = z.Writer(g7c, ProduceGuard(), "ロジック")
    # Pick #1 equips #30 (row 10, calibrating wheel & advancing cleared_offset); Pick #2 fast-forwards (notches >= 4)
    # which triggers the modal -> must stop immediately on `_search_grid`'s guarded `self.read()` with 0 extra inputs!
    with pytest.raises(z.Stop, match="unexpected screen"):
        asyncio.run(w7c.write_memories(
            g7c._current_step3_scene(),
            [g7c.inventory[30], g7c.inventory[65]],
            g7c.inventory,
            lambda n: {"name": n},
        ))
    assert g7c.danger_triggered is True
    assert g7c.danger_trigger_wheel_calls is not None
    assert g7c.wheel_calls == g7c.danger_trigger_wheel_calls
    assert g7c.drag_calls == 0
    assert g7c.confirm_taps == 1


def test_wave78g_wheel_calibration_ignores_bottom_clamped_scroll(tmp_path, monkeypatch):
    """Wave 78G: A bottom-clamped multi-notch scroll (moving fewer px than `notches * px_per_notch`)
    must never lower `_wheel_px_per_notch` or cause subsequent scrolls to overshoot."""
    async def _fast_sleep(_):
        return None

    monkeypatch.setattr(z.asyncio, "sleep", _fast_sleep)

    g = _SyntheticMemoryGrid150(tmp_path, n_memories=30, wheel_px_per_notch=40.0)
    g.in_picker = True
    band = (g.BAND_Y0 / g.H, g.BAND_Y1 / g.H)
    w = z.Writer(g, ProduceGuard(), "ロジック")

    # 1. Calibrate on normal 1-notch probe -> 40.0 px/notch.
    shift1 = asyncio.run(w._scroll_grid(band, down=True, target_shift=130, max_safe_shift=148))
    assert shift1 == 40
    assert w._wheel_px_per_notch == 40.0

    # 2. Park 70 px above `max_scroll` so a 3-notch scroll (nominal 120 px) clamps to 70 px (23.3 px/notch).
    g.scroll_y = g.max_scroll - 70
    shift2 = asyncio.run(w._scroll_grid(band, down=True, target_shift=130, max_safe_shift=148))
    assert shift2 == 70
    assert g.wheel_notches_log[-1] == 3
    # Calibration must NOT drop to 70 / 3 = 23.3 px/notch!
    assert w._wheel_px_per_notch == 40.0

    # 3. Back at top, the next scroll must still request 3 notches (120 px), never 5 notches (200 px)!
    g.scroll_y = 0
    shift3 = asyncio.run(w._scroll_grid(band, down=True, target_shift=130, max_safe_shift=148))
    assert g.wheel_notches_log[-1] == 3
    assert shift3 == 120
    assert w._wheel_disabled is False


def test_wave78g_memory_thumbnail_normalized_and_ocr_zukan_lookup(tmp_path):
    """Wave 78G: `memory_thumbnail.reference()` resolves fullwidth/OCR-variant zukan names (`輝くキミへ+` →
    `輝くキ三へ+`, `届いて！+` → `届いて!+`, `200%スマイル+` → `200％スマイル+`) when their icon files exist,
    while still falling back to base icons if the upgraded icon file is absent."""
    import numpy as np
    from gk.agent import memory_thumbnail as mt

    root = tmp_path / "zukan"
    icons = root / "icons" / "card"
    icons.mkdir(parents=True)
    (root / "zukan.json").write_text(json.dumps({
        "kinds": {
            "card": [
                {"id": 237, "name": "届いて！"},
                {"id": 700, "name": "届いて!+"},
                {"id": 701, "name": "輝くキ三へ+"},
                {"id": 698, "name": "200％スマイル+"},
            ]
        }
    }))
    for cid, val in ((237, 23), (700, 70), (701, 71), (698, 68)):
        cv2.imwrite(str(icons / f"{cid:04d}.png"), np.full((32, 32, 3), val, dtype=np.uint8))

    run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)))
    ref_todoite = mt.reference(run, "届いて！+")
    assert ref_todoite is not None and int(ref_todoite[0, 0, 0]) == 70
    ref_kagayaku = mt.reference(run, "輝くキミへ+")
    assert ref_kagayaku is not None and int(ref_kagayaku[0, 0, 0]) == 71
    ref_smile = mt.reference(run, "200%スマイル+")
    assert ref_smile is not None and int(ref_smile[0, 0, 0]) == 68
    assert mt.reference(run, "完全未知カード+") is None


