"""Master search tags are independent from the duplicate prohibition."""
from gk.exam import compiler, rulelang


def test_signature_survives_aliases_roundtrip_and_training():
    db = rulelang.card_db()
    for n in ("無自覚チャーム", "無自覚チャーム+"):
        row = db[n]
        c = rulelang.card_from_rule(n, row)
        assert c.unique and "idol-unique" in c.tags
        assert rulelang.card_to_rule(c)["search_tag"] == "idol-unique"
        assert compiler.compile_custom(n, row["source_text"])["search_tag"] == "idol-unique"
        assert compiler.compile_custom(n, {"variant": {"lines": row["source_text"]}})["search_tag"] == "idol-unique"
    generic = rulelang.card_from_rule("天下無双", db["天下無双"])
    assert generic.unique and "idol-unique" not in generic.tags
    assert "search_tag" not in rulelang.card_to_rule(generic)
    for entry in db.values():
        if entry.get("alias_of"):
            assert entry.get("search_tag") == db[entry["alias_of"]].get("search_tag")


def test_master_search_tag_controls_signature_detection():
    row = dict(id="card_test", plan="センス", type="mental", upgrade=1, stamina=2, flags=["unique"],
               lines=["好調4ターン"], rarity="R")
    inputs = [dict(row, name="any+", search_tag="idol-unique"), dict(row, name="ordinary+")]
    cards, _ = compiler.compile_master(inputs, [])
    assert cards["any+"]["search_tag"] == "idol-unique"
    assert "search_tag" not in cards["ordinary+"]
