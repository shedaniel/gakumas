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


OWNED = ["ボーカルの教科書", "ダンスの教科書", "ビジュアルの教科書", "ボイスレコーダー", "ポータブルスピーカー",
         "メイクアップミラー"]  # the live account, 2026-12-12: all six are slot-1 items


def test_choose_challenge_items_from_what_the_player_owns():
    idol = "葛城リーリヤ【Agitato】"
    # Each slot takes only its master group: the six owned items all go in slot 1, so slots 2 and 3 stay empty.
    assert z.choose_challenge_items(idol, OWNED) == ["メイクアップミラー", None, None]
    assert z.choose_challenge_items(idol, None) == ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    assert z.choose_challenge_items(idol, OWNED + ["はつぼし手鏡（紫）"]) == [
        "メイクアップミラー", "はつぼし手鏡（紫）", None]
    # +30 before +20, then the idol's stat order (Agitato: Vi first)
    assert z.choose_challenge_items(idol, ["ダンスの教科書", "ポータブルスピーカー"])[0] == "ポータブルスピーカー"
    assert z.choose_challenge_items(idol, ["ダンスの教科書", "ビジュアルの教科書"])[0] == "ビジュアルの教科書"
    assert z.choose_challenge_items(idol, []) == [None, None, None]


def test_challenge_loadout_lesson_limit_from_the_items():
    from gk.exam import produce_master
    one = produce_master.challenge_loadout("葛城リーリヤ【Agitato】", ["メイクアップミラー"])
    assert one["lesson_limit_up"] == 30 and abs(one["rival_score_mult"] - 1.40) < 1e-9
    assert one["rival_mult_final"] < 1.4
    book = produce_master.challenge_loadout("葛城リーリヤ【Agitato】", ["ビジュアルの教科書"])
    assert book["lesson_limit_up"] == 20 and abs(book["rival_score_mult"] - 1.15) < 1e-9
    three = produce_master.challenge_loadout(
        "葛城リーリヤ【Agitato】", ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"])
    assert three["lesson_limit_up"] == 90 and abs(three["rival_mult_final"] - 2.01) < 1e-9


def test_status_lesson_limit_up_from_the_equipped_items():
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    st.difficulty = "legend"
    st.setup_challenge_equipped = ["メイクアップミラー"]
    status = produce.WeekStatus(week=5, stats={"vo": 400, "da": 400, "vi": 500}).to_status_dict(st)
    assert status["lesson_limit_up"] == 30.0 and status["rival_mult_final"] < 1.4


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


def test_load_winner_and_plan_guard(tmp_path):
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



def without_rows(sc: dict) -> dict:
    """A Challenge picker whose list is empty (a slot whose group the account owns nothing of)."""
    rows = {(r.x0, r.y0) for r in z.challenge_picker(sc)["rows"]}
    out = [e for e in sc["elements"] if not (e.get("kind") == "button" and (e["box"][0], e["box"][1]) in rows)]
    sc = {**sc, "elements": out}
    assert z.challenge_picker(sc) is not None and not z.challenge_picker(sc)["rows"]
    return sc


class FakeGame:
    """Plays the setup from fixtures: a step screen whose slots open the picker; rows select items. `slot_rows`
    lists each slot's items (slot 1 holds the six common items; the live account owns nothing for 2 and 3)."""

    def __init__(self, slot_rows: dict[int, list[str]]):
        self.slot_rows = slot_rows
        self.pickers = {"メイクアップミラー": "challenge-picker-mirror", "ポータブルスピーカー": "challenge-picker-speaker",
                        "ボイスレコーダー": "challenge-picker-recorder"}
        self.current = "step2-support-20"
        self.slot = 0
        self.ts = 1.0
        self.taps: list[str] = []
        self.equipped: dict[int, str] = {}
        self.selected: str | None = None
        self.tapped_at = 0.0
        self.service = SimpleNamespace(scene_raw=None, cfg=SimpleNamespace(data=Path("/tmp")))
        self.args = {}

    def raw(self) -> dict:
        self.ts += 1
        s = scene(self.current, self.ts)
        if self.current.startswith("challenge") and not self.slot_rows.get(self.slot):
            s = without_rows(s)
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
            self.slot = 1 + min(range(3), key=lambda k: abs(x - (0.61, 0.74, 0.87)[k]))
            self.current = "challenge-picker-empty"
            self.selected = None
        elif el.text == "決定":
            self.equipped[self.slot] = self.selected
            self.current = "step2-support-20"
        elif "キャンセル" in el.text:
            self.current = "step2-support-20"
        else:
            rows = z.challenge_picker(scene(self.current))["rows"]
            i = min(range(len(rows)), key=lambda k: abs(rows[k].cy - y))
            self.selected = self.slot_rows[self.slot][i]
            self.current = self.pickers[self.selected]

    async def drag(self, *a, **k):
        pass


def test_equip_challenge_flow():
    g = FakeGame({1: ["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"]})
    w = z.Writer(g, ProduceGuard(), "センス")
    got = asyncio.run(w.equip_challenge(scene("step2-support-20"), "葛城リーリヤ【Agitato】"))
    assert got == ["メイクアップミラー", None, None]
    assert g.equipped == {1: "メイクアップミラー"}
    assert w.owned_challenge == ["ボイスレコーダー", "ポータブルスピーカー", "メイクアップミラー"]
    assert not any(z.forbidden_label(t) for t in g.taps)


def test_step4_accepts_only_the_unfillable_empty_slots():
    st = produce.ProduceState(run_id="t", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False)
    st.difficulty = "legend"
    st.setup_challenge_slots = ["メイクアップミラー", None, None]
    rep = produce.scout_scene(scene("step4-confirm"), state=st, guard=ProduceGuard())
    assert rep["recommendation"]["action"] == "stop_challenge_items_missing"  # the fixture reads 未設定 ×3
    st.setup_challenge_slots = [None, None, None]
    rep = produce.scout_scene(scene("step4-confirm"), state=st, guard=ProduceGuard())
    assert rep["recommendation"]["action"] != "stop_challenge_items_missing"


def test_save_owned_challenge(tmp_path):
    p = tmp_path / "inventory" / "challenge_items.json"
    z.save_owned_challenge(p, OWNED)
    assert json.loads(p.read_text())["items"] == OWNED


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
