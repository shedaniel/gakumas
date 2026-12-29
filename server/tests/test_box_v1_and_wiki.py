"""Unit tests for `tools/box_v1.py` wire codec and `tools/build_computed_wiki.py`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

import box_v1  # noqa: E402
import build_computed_wiki as wiki  # noqa: E402


SAMPLE_BOX = {
    "schema": "box_v1",
    "exported_at": "2026-12-29T16:00:00Z",
    "master_rev": "2026-12-27",
    "idols": [["i_card-kllj-3-004", 2, 6]],
    "supports": [
        ["s_card-3-0017", 50, 2],
        ["s_card-3-0110", 45, 4],
    ],
    "memories": [
        {
            "i": "i_card-kllj-1-001",
            "p": "S",
            "s": [1123, 2209, 2137],
            "a": ["ability-test-01"],
            "c": [
                ["p_card-01-men-2_011", 1, 0, 1],
                ["p_card-01-act-2_001", 1, [0, 1]],
            ],
            "t": ["pitem_01-3-346-0"],
        }
    ],
    "friend_rentals": [["s_card-3-0069", 60, 4]],
}


def test_box_v1_fragment_roundtrip() -> None:
    frag = box_v1.encode_box_v1_fragment(SAMPLE_BOX)
    assert frag.startswith("#box=v1.")
    assert "=" not in frag[len("#box=v1.") :]

    decoded = box_v1.decode_box_v1_fragment(frag)
    assert decoded == SAMPLE_BOX

    # Also accepts full URL and bare `v1.<payload>` share string
    assert box_v1.decode_box_v1_fragment(f"https://example.com/opt{frag}") == SAMPLE_BOX
    share = box_v1.encode_box_v1_fragment(SAMPLE_BOX, prefix="v1.")
    assert share.startswith("v1.")
    assert box_v1.decode_box_v1_fragment(share) == SAMPLE_BOX


def test_box_v1_fail_closed_validation() -> None:
    with pytest.raises(ValueError):
        box_v1.decode_box_v1_fragment("#box=v2.AAAA")
    with pytest.raises(ValueError):
        box_v1.decode_box_v1_fragment("#box=v1.not-valid-deflate")
    for bad in (
        {"v": 2, "supports": [], "memories": []},
        {"schema": "box_v2", "supports": [], "memories": []},
        {"supports": [], "memories": []},
        {"schema": "box_v1", "supports": [["s_card-3-0017", 0, 0]], "memories": []},
        {"schema": "box_v1", "supports": [["s_card-3-0017", 61, 4]], "memories": []},
        {"schema": "box_v1", "supports": [["s_card-3-0017", 50, 5]], "memories": []},
        {"schema": "box_v1", "supports": [["bad_id", 50, 2]], "memories": []},
        {"schema": "box_v1", "supports": [], "memories": [{"p": "UNKNOWN"}]},
    ):
        with pytest.raises(ValueError):
            box_v1.validate_box_v1_dict(bad)


def test_box_v1_inventory_export_dedupes() -> None:
    supports_data = {
        "scraped_at": "2026-12-27T20:05:47+0900",
        "supports": [
            {"id": "s_card-3-0017", "level": 40, "limit_break": 1},
            {"id": "s_card-3-0017", "level": 50, "limit_break": 2},
        ],
    }
    memories_data = {
        "scraped_at": "2026-12-29T13:51:09+0900",
        "memories": [
            {
                "idx": 0,
                "idol_card_id": "i_card-kllj-1-001",
                "plan": "センス",
                "stats": {"vo": 1000, "da": 1100, "vi": 1200},
                "abilities": [{"id": "ability-1"}],
                "cards": [{"id": "p_card-01-men-2_011", "upgraded": True, "produce": True}],
                "items": [{"id": "pitem_01-3-346-0"}],
                "phase": "EndAuditionMid",
            }
        ],
    }
    exported = box_v1.inventory_to_box_v1(supports_data, memories_data, master_rev="2026-12-27")
    assert exported["supports"] == [["s_card-3-0017", 50, 2]]
    assert exported["memories"][0]["p"] == "S"
    assert exported["memories"][0]["ph"] == "mid"
    assert exported["memories"][0]["c"] == [["p_card-01-men-2_011", 1, 0, 1]]
    assert box_v1.decode_box_v1_fragment(box_v1.encode_box_v1_fragment(exported)) == exported


def test_wiki_paired_delta_stats_and_datasets() -> None:
    base = [
        {"seed": 42, "eval_score": 16000, "final_score": 50000, "failed_week": None},
        {"seed": 43, "eval_score": 16200, "final_score": 52000, "failed_week": None},
        {"seed": 44, "eval_score": 15800, "final_score": 48000, "failed_week": 18},
    ]
    cand = [
        {"seed": 42, "eval_score": 16500, "final_score": 55000, "failed_week": None},
        {"seed": 43, "eval_score": 16400, "final_score": 54000, "failed_week": None},
        {"seed": 44, "eval_score": 16200, "final_score": 51000, "failed_week": None},
    ]
    stats = wiki.paired_delta_stats(cand, base)
    assert stats["paired_n"] == 3
    assert stats["delta_eval"] == pytest.approx(366.7, abs=0.1)
    assert stats["delta_se"] > 0.0
    assert stats["wlt"] == [3, 0, 0]
    assert stats["pass_rate"] == 1.0

    # Verify cards & drinks aggregation
    runs_by_plan = {
        "センス": [
            {
                "seed": 42,
                "eval_score": 17000,
                "offers": [{"week": 2, "cards": ["シュプレヒコール"]}],
                "acquisitions": [{"week": 2, "card": "シュプレヒコール"}],
                "final_deck": ["シュプレヒコール+"],
                "final_drinks": ["初星水"],
                "trace": [{"week": 2, "drinks": ["初星水"]}],
            }
        ]
    }
    baselines = {"センス": {"mean_eval": 16000.0}}
    cards_doc = wiki.build_cards_dataset(
        [{"id": "p_card-01-act-2_001", "name": "シュプレヒコール", "upgrade": 0, "plan": "センス", "type": "active", "rarity": "SR"}],
        {"シュプレヒコール+": {"max": 1, "options": [{"id": "opt1", "label": "集中コスト値-", "points": [40]}]}},
        runs_by_plan,
        baselines,
    )
    assert cards_doc["count"] == 1
    c0 = cards_doc["cards"][0]
    assert c0["customizable"] is True
    assert c0["sim"]["sense"]["pick_rate"] == 1.0
    assert c0["sim"]["sense"]["delta_vs_plan_mean"] == 1000.0

    drinks_doc = wiki.build_drinks_dataset(
        [{"id": "pdrink_00-1-001", "name": "初星水", "plan": "フリー", "rarity": "R", "lines": ["パラメータ+10"]}],
        runs_by_plan,
        baselines,
    )
    assert drinks_doc["count"] == 1
    assert drinks_doc["drinks"][0]["sim"]["sense"]["observation_rate"] == 1.0


def test_real_inventory_box_v1_roundtrip_if_available() -> None:
    inv_dir = Path("/media/gakumas/data/inventory")
    if not (inv_dir / "supports.json").is_file():
        pytest.skip("real inventory unavailable")
    exported = box_v1._load_inventory_dir(inv_dir)
    frag = box_v1.encode_box_v1_fragment(exported)
    assert len(exported["supports"]) > 0
    assert len(exported["memories"]) > 0
    assert box_v1.decode_box_v1_fragment(frag) == exported
