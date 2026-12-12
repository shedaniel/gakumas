"""Offline-only replay checks for the parked shop, including independent mismatches."""
import importlib.util
import json
from pathlib import Path

import pytest

from gk.config import CONFIG

module_path = Path(__file__).resolve().parents[3] / "tools/agent/w5_checkpoint.py"
spec = importlib.util.spec_from_file_location("w5_checkpoint", module_path)
checkpoint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checkpoint)

reviews = CONFIG.data / "produce/reviews"
pytestmark = pytest.mark.skipif(not (reviews / checkpoint.SHOP).exists(), reason="local captured shop required")


def test_archived_shop_keeps_the_matching_session_and_uses_the_actual_price_labels():
    st, shop, evidence = checkpoint.recover(CONFIG.data, reviews / "20261212-110428-held.json")
    assert (st.week, st.stamina, st.max_stamina, st.p_points) == (5, 23, 36, 330)
    assert st.stats == {"vo": 533, "da": 260, "vi": 589}
    assert st.lesson_limit_up() == 90
    assert st.school_weeks == [1, 2]
    assert st.challenge_triggers == {"cards_acquired": 6, "every3": 2, "slot1": 0, "school_end": 2}
    assert len(st.deck) == 16 and st.deck.count("眠気") == 3
    assert len(evidence["sources"]) == 6
    assert shop["cards"] == [("軽い足取り+", 70), ("ひと呼吸+", 100), ("トークタイム+", 100), ("情熱ターン", 50)]
    assert [price for _, price in shop["drinks"]] == [35, 50, 75, 75]


@pytest.mark.parametrize("old,new", [("23/36", "23/45"), ("330", "329"), ("P 10070", "80"),
                                      ("トークタイム", "軽い足取り")])
def test_saved_scene_comparison_fails_closed(tmp_path, old, new):
    source = checkpoint.read(reviews / checkpoint.SHOP)
    next(e for e in source["payload"]["elements"] if e.get("text") == old)["text"] = new
    scene = tmp_path / "different.json"
    scene.write_text(json.dumps(source))
    with pytest.raises(ValueError):
        checkpoint.recover(CONFIG.data, scene)
