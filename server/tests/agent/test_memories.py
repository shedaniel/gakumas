import numpy as np

from gk.agent import memories as M


def test_parse_stat():
    assert M.parse_stat("△1262-152") == (1262, -152)
    assert M.parse_stat("985+40") == (985, 40)
    assert M.parse_stat("○2680 +80") == (2680, 80)
    assert M.parse_stat("2957一1044") == (2957, -1044)
    assert M.parse_stat("793") == (793, None)
    assert M.parse_stat("") == (None, None)
    assert M.parse_pct("1528%") == 1528


def test_parse_marks():
    got = {"s0": [{"text": "重複"}], "s1": [{"text": "贴制限"}], "s2": [{"text": "②"}], "s4": [{"text": "3"}],
           "vo": [{"text": "重複"}]}
    assert M.parse_marks(got, "s") == {0: "重複", 1: "制限"}
    assert set(M.mark_regions("m", [53, 121], 268)) == {"m0", "m1"}


def test_header_read_and_canonical():
    y = 478.5
    got = {"t478": [{"text": "学圆生活"}], "pl478": [{"text": "好印象"}]}
    h = M.read_header(got, y)
    assert h == {"y": y, "title": "学圆生活", "plan": "好印象"}
    assert M.canonical("学圆生活", ["世界一可愛い私", "学園生活"]) == "学園生活"
    assert M.canonical("全然違う", ["世界一可愛い私"]) == "全然違う"


def test_assign_keys():
    headers = [{"y": 478, "title": "世界一可愛い私", "plan": "好印象"},
               {"y": 900, "title": "学圆生活", "plan": "好印象"}]
    tiles = [{"cx": 271, "top": 523}, {"cx": 103, "top": 523}, {"cx": 103, "top": 623}, {"cx": 103, "top": 946}]
    out = M.assign_keys(headers, tiles, ["世界一可愛い私", "学園生活"])
    assert [t["key"] for t in out] == ["世界一可愛い私#0", "世界一可愛い私#1", "世界一可愛い私#2", "学園生活#0"]
    assert out[0]["cx"] == 103


def test_merge():
    seen = [{"cx": 103, "top": 523.0}]
    assert M.merge(seen, [{"cx": 103, "top": 530.0}, {"cx": 271, "top": 523.0}]) == [{"cx": 271, "top": 523.0}]


def picker_frame() -> np.ndarray:
    """A dark list with one tile (power bar at y 604.5 in the left column) and one group header pill."""
    f = np.full((960, 540, 3), (58, 60, 61), np.uint8)
    f[523:613, 23:183] = (90, 70, 60)
    f[601:603, 23:183] = (10, 5, 5)
    f[603:607, 37:90] = (132, 53, 242)
    f[603:607, 90:150] = (237, 133, 28)
    f[603:607, 150:169] = (46, 177, 247)
    f[607:608, 23:183] = (10, 5, 5)
    f[463:494, 462:518] = (130, 130, 130)
    f[481:484, 488:492] = (255, 255, 255)
    return f


def test_find_bars_and_headers():
    f = picker_frame()
    assert M.find_bars(f) == [(103, 604.5)]
    assert M.tile_box(103, 604.5)[1] == 522
    hs = M.find_headers(f)
    assert len(hs) == 1 and abs(hs[0] - 478.5) < 2


def test_list_shift():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 255, (960, 540, 3), dtype=np.uint8)
    b = np.roll(a, -120, axis=0)
    assert M.list_shift(a, b, 170)[0] == 120
    assert M.list_shift(a, a, 170)[0] == 0


def test_fix_powers():
    tiles = [{"key": "g#0", "group": "g", "power": 6000}, {"key": "g#1", "group": "g", "power": 15604},
             {"key": "g#2", "group": "g", "power": 5181}, {"key": "h#0", "group": "h", "power": 9000},
             {"key": "h#1", "group": "h", "power": 9500}]
    notes = M.fix_powers(tiles)
    assert [t["power"] for t in tiles] == [6000, 5604, 5181, 9000, None]
    assert len(notes) == 2
