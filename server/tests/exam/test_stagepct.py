"""gk.exam.stagepct on made-up exam configs (fixtures/stagepct-fake.json). The real configs are master data and stay
out of git; tools/exam/stagepct_check.py checks them against the game's reads in the data dir."""
import json
from pathlib import Path

import pytest

from gk.exam import stagepct as P

FIX = json.loads((Path(__file__).parent / "fixtures" / "stagepct-fake.json").read_text())
ROAD = FIX["road"]
CFGS = P.configs(ROAD)
CAPS = {(k.split("@")[0], int(k.split("@")[1])): v for k, v in FIX["captures"].items()}
HAND = "1000_2000_1500-1100_2200_1700"
A24, A25 = "700_2100_1900-800_2300_2100", "720_2160_1950-820_2360_2160"
B24, B25 = "1500_2500_1000-1600_2700_1100", "1540_2560_1030-1640_2760_1130"
C24, C25 = "1500_1000_2500-1600_1100_2700", "1540_1030_2560-1640_1130_2760"
STATS = [(900, 2500, 1500), (1200, 800, 2700), (1600, 1100, 1800), (400, 3000, 2600), (2500, 2500, 2500)]


def reads(key: str) -> list:
    return [(s, CFGS[key].pct(s)) for s in STATS]


def test_hand_computed_values():
    c = CFGS[HAND]
    # Vo 900 < 1000: floor(250 − 150·0.9) = 115, so factor 885.
    assert c.factor((900, 2500, 1500)) == 885
    assert c.pct((900, 2500, 1500)) == (419, 1605, 831)
    assert c.factor((900, 2500, 1499)) == 1000 - 115 - 100          # floor(250 − 149.9) = 100
    assert c.base(0, 0) == 1 and c.base(1, 99999) == 20000           # flat outside the curve
    assert c.pct((5000, 5000, 5000)) == (1100, 2100, 1600)


def test_sub_share():
    assert [P.sub_share(x) for x in (945, 2600, 1265, 4)] == [189, 520, 253, 0]


def test_identify_picks_the_one_config():
    keys, misses = P.identify(CFGS, reads(C25))
    assert keys == [C25] and misses[C25] == []


def test_identify_tolerates_a_slip_in_ten_and_lists_it():
    smp = reads(C25) * 2
    smp[0] = (smp[0][0], (smp[0][1][0] + 1,) + smp[0][1][1:])
    keys, misses = P.identify(CFGS, smp)
    assert keys == [C25] and misses[C25] == [smp[0]]


def test_capture_then_identified():
    t, warn = P.resolve(ROAD, "テスト甲", 24, {}, CAPS)
    assert (t.config.key, t.how, warn) == (A24, "capture", [])
    t, _ = P.resolve(ROAD, "テスト甲", 25, {25: reads(A25)}, CAPS)
    assert (t.config.key, t.how) == (A25, "identified")
    assert t.describe()["how"] == "identified"


def test_derived_from_the_idols_reads_and_a_ladder_mate():
    t, warn = P.resolve(ROAD, "テスト丙", 24, {25: reads(C25)}, CAPS)
    assert (t.config.key, t.how, warn) == (C24, "derived", [])
    assert "bbbb" in t.basis and "25" in t.basis
    assert P.reorder(B24, C25) == C24


def test_no_config_is_a_warning_not_a_guess():
    t, warn = P.resolve(ROAD, "テスト丙", 24, {}, CAPS)
    assert t is None and warn
    t, warn = P.resolve({"towers": {}}, "テスト甲", 24, {}, CAPS)
    assert t is None and "masterdata" in warn[0]


def test_reads_that_contradict_the_capture_win():
    t, warn = P.resolve(ROAD, "テスト甲", 24, {24: reads(B24)}, CAPS)
    assert (t.config.key, t.how) == (B24, "identified")
    assert any("capture" in w for w in warn)


def test_reads_that_fit_no_config_are_listed_under_the_capture():
    bad = [(s, (p[0] + 7, p[1], p[2])) for s, p in reads(A24)]
    t, warn = P.resolve(ROAD, "テスト甲", 24, {24: bad}, CAPS)
    assert (t.config.key, t.how) == (A24, "capture")
    assert any("no exam config reproduces" in w for w in warn)
    assert len(t.notes) == len(bad) and all("but computed" in n for n in t.notes)
