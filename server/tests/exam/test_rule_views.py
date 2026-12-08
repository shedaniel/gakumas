"""What the console's rule views read: the rule DB route, card entries on hand cards, and stage P items with
their P図鑑 name and uses left."""
import pytest

from gk.exam import stage
from gk.exam.compiler import compile_catalogue, ensure_compiled, write_json


def card(i, name, lines, cost=2):
    return {"id": i, "name": name, "effects": lines, "tags": [], "type": "センス", "upgraded": False,
            "icon": f"icons/card/{i:04d}.png",
            "card": {"card_type": "active", "cost": {"kind": "stamina", "value": cost}, "rarity": "R"}}


def item(i, name, lines):
    return {"id": i, "name": name, "effects": lines, "tags": [], "type": "センス", "upgraded": False,
            "icon": f"icons/item/{i:04d}.png", "rarity": "SR"}


ZUKAN = {"kinds": {
    "card": [card(0, "hit", ["パラメータ+10"]), card(1, "imp", ["好印象+4"], cost=1)],
    "item": [item(0, "ライト", ["ターン開始時、", "元気+3", "(レッスン内2回)"])],
}}

CONFIG = {
    "stamina": 30, "turns": [{"type": "vi", "mult": 1.0}] * 4, "events": {},
    "items": ["ターン開始時、元気+3(レッスン内2回)", "ビジュアルターンなら、ターン開始時、固定元気+2"],
    "deck": ["hit", "imp", "hit", "imp", "hit", "imp"], "custom": {},
}


@pytest.fixture(autouse=True)
def rules(tmp_path, monkeypatch):
    cards, items = compile_catalogue(ZUKAN)
    write_json(tmp_path / "rules" / "cards.json", cards)
    write_json(tmp_path / "rules" / "items.json", items)
    monkeypatch.setenv("GK_RULES", str(tmp_path / "rules"))


def test_rule_db_has_cards_and_items():
    db = stage.rule_db()
    assert db["cards"]["hit"]["rules"] == [{"do": "score", "value": 10}]
    assert db["items"]["ライト"]["rules"][0]["do"] == "trigger"


def test_hand_cards_carry_their_rule_entry():
    v = stage.Session(ensure_compiled(dict(CONFIG)), seed=1).view()
    rule = v["hand"][0]["rule"]
    assert {"type", "cost", "flags", "rules", "source_text"} <= rule.keys()
    assert rule["cost"]["stamina"] in (1, 2)


def test_stage_items_name_and_uses_left():
    s = stage.Session(ensure_compiled(dict(CONFIG)), seed=1)
    items = s.view()["items"]
    assert [i["name"] for i in items] == ["ライト", None]  # the second text is no P図鑑 item here
    assert items[0]["icon"] == "/zukan/icons/item/0000.png"
    assert items[0]["uses_left"] == [1]  # fired at turn 1's start
    assert items[1]["uses_left"] == []   # no limit
    while s.state.turn < 3:
        s.play("skip")
    assert s.view()["items"][0]["uses_left"] == [0]
