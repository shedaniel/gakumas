"""Card customisations: the effect model, detection from battle text, master picks, catalogue records.
Every card and option here is made up."""
import json

from gk.exam import customs
from gk.exam.compiler import compile_custom, compile_stage

DB = {"テストカード+": {"plan": "ロジック", "type": "active", "rarity": "SR", "upgraded": True, "cost": {"stamina": 5},
                       "flags": ["once"], "source_text": ["好印象+5", "好印象の80％分パラメータ上昇"]}}

MASTER = {  # a made-up master entry in the shape of masterdata.card_customs
    "id": "p_card-x", "upgrade": 1, "max": 2, "lines": ["好印象+5", "好印象の80%分パラメータ上昇"], "flags": ["once"],
    "stamina": 5, "force_stamina": 0, "cost": None,
    "options": [{"id": "a", "label": "好印象分パラメータ+", "points": [40, 70], "grow": []},
                {"id": "b", "label": "コスト値-", "points": [20], "grow": []},
                {"id": "c", "label": "持続効果+", "points": [100], "grow": []}],
    "variants": [
        {"picks": [2, 0, 0], "lines": ["好印象+5", "好印象の195%分パラメータ上昇"], "flags": ["once"], "stamina": 5},
        {"picks": [1, 1, 0], "lines": ["好印象+5", "好印象の115%分パラメータ上昇"], "flags": ["once"], "stamina": 3},
        {"picks": [1, 0, 0], "lines": ["好印象+5", "好印象の115%分パラメータ上昇"], "flags": ["once"], "stamina": 5},
        {"picks": [0, 0, 1], "lines": ["好印象+5", "好印象の80%分パラメータ上昇", "好印象+2"], "flags": [], "stamina": 5},
    ]}


def test_diff_and_apply_round_trip():
    base = ["やる気消費3", "好印象+5", "好印象が10以上の場合、好印象+2"]
    new = ["やる気消費2", "好印象+5", "好印象が10以上の場合、好印象+2・好印象+1", "パラメータ+6"]
    eff = customs.diff(base, new)
    assert [e["kind"] for e in eff] == ["value", "change", "add"]
    assert customs.apply(base, eff) == (new, [])


def test_apply_finds_lines_in_ocr_wording():
    eff = [{"kind": "value", "line": "好印象の80%分パラメータ上昇", "to": "好印象の195%分パラメータ上昇"}]
    lines, missing = customs.apply(["好印象+5", "好印象の80％分 パラメータ上昇"], eff)
    assert lines == ["好印象+5", "好印象の195%分パラメータ上昇"] and missing == []
    assert customs.apply(["元気+2"], eff)[1] == ["value: 好印象の80%分パラメータ上昇"]


def test_detect_takes_the_master_pick():
    rec = customs.detect("テストカード+", DB["テストカード+"]["source_text"], "好印象+5好印象の195%分スコア上昇試験・ステージ中1回",
                         MASTER)
    assert rec["source"] == "master" and rec["picks"] == ["好印象分パラメータ+ Lv2"]
    assert rec["effects"] == [{"kind": "value", "line": "好印象の80%分パラメータ上昇", "to": "好印象の195%分パラメータ上昇"}]


def test_detect_leaves_what_the_text_cannot_show_unresolved():
    rec = customs.detect("テストカード+", DB["テストカード+"]["source_text"], "好印象+5好印象の115%分スコア上昇", MASTER)
    assert len(rec["picks"]) == 2 and rec["unresolved"]
    assert all(e["kind"] == "value" for e in rec["effects"])   # no 体力 cost guessed


def test_detect_added_clause_and_flag_from_master():
    rec = customs.detect("テストカード+", DB["テストカード+"]["source_text"], "好印象+5好印象の80%分スコア上昇好印象+2", MASTER)
    assert {"kind": "add", "to": "好印象+2", "after": "好印象の80%分パラメータ上昇"} in rec["effects"]
    assert {"kind": "flag", "drop": "once"} in rec["effects"]


def test_detect_plain_and_unknown_reads():
    base = DB["テストカード+"]["source_text"]
    assert customs.detect("テストカード+", base, "好印象+5好印象の80%分スコア上昇試験・ステージ中1回", MASTER) is None
    rec = customs.detect("テストカード+", base, "好印象+5好印象の90%分スコア上昇", MASTER)
    assert rec["source"] == "read" and rec["unresolved"]
    assert customs.detect("テストカード+", base, "まったく別の文", None) is None


def test_compile_custom_applies_effects_and_cost():
    rec = customs.master_variant(MASTER, MASTER["variants"][1])
    d = compile_custom("テストカード+", rec, DB)
    assert d["status"] == "ok" and d["cost"]["stamina"] == 3
    assert any(r.get("pct") == 115 for r in d["rules"])
    once = compile_custom("テストカード+", customs.master_variant(MASTER, MASTER["variants"][3]), DB)
    assert "once" not in (once.get("flags") or [])
    legacy = compile_custom("テストカード+", ["好印象+5", "好印象の195％分パラメータ上昇"], DB)
    assert any(r.get("pct") == 195 for r in legacy["rules"])


def test_compile_stage_reports_an_effect_without_its_line():
    cfg = compile_stage({"custom": {"テストカード+": {"effects": [{"kind": "value", "line": "元気+9", "to": "元気+12"}]}}}, DB)
    assert any("(custom)" in p for p in cfg["rules"]["partial"])


def test_record_in_catalogue_per_memory():
    cat = {"memories": [{"key": "A#0", "cards": [{"name": "テストカード+"}, {"name": "共通+"}]},
                        {"key": "A#1", "cards": [{"name": "共通+"}]},
                        {"key": "B#0", "cards": [{"name": "テストカード+"}]}]}
    rec = {"effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+6"}], "source": "read"}
    notes = customs.record_in_catalogue(cat, ["A#0", "A#1"], {"テストカード+": rec, "共通+": rec}, 1.0)
    assert cat["memories"][0]["cards"][0]["custom"]["source"] == "read"
    assert "custom" not in cat["memories"][2]["cards"][0]       # not in the set
    assert "custom" not in cat["memories"][1]["cards"][0]       # two members hold it
    assert any("2 memories" in n for n in notes)


def test_master_customs_reads_the_extract(tmp_path):
    (tmp_path / "master").mkdir()
    (tmp_path / "master" / "customs.json").write_text(json.dumps({"テストキミへ+": MASTER}, ensure_ascii=False))
    got = customs.master_customs(tmp_path)
    assert customs.fold("テストキ三へ+") in got
    assert customs.master_customs(tmp_path / "none") == {}


def _run(data, idol="テスト", memset=None):
    from types import SimpleNamespace
    steps = []

    async def step(msg, level="info"):
        steps.append((level, msg))
    return SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=data)), args={"idol": idol},
                           road_memset=memset, step=step, steps=steps)


def test_live_read_drops_a_text_no_master_pick_renders(tmp_path):
    import asyncio
    from gk.agent import road
    (tmp_path / "master").mkdir()
    (tmp_path / "master" / "customs.json").write_text(json.dumps({"テストカード+": MASTER}, ensure_ascii=False))
    zukan = {"kinds": {"card": [{"name": "テストカード+", "effects": DB["テストカード+"]["source_text"]}]}}
    r = _run(tmp_path)
    piles = {"texts": {"テストカード+": "好印象+5好印象の90%分スコア上昇"}}   # 90%: no pick renders it
    assert asyncio.run(road.read_customs(r, piles, ["テストカード+"], zukan)) == {}
    assert any("not used" in m for _l, m in r.steps)
    piles = {"texts": {"テストカード+": "好印象+5好印象の195%分スコア上昇"}}
    assert asyncio.run(road.read_customs(r, piles, ["テストカード+"], zukan))["テストカード+"]["source"] == "master"


def test_live_record_keeps_only_master_records(tmp_path):
    from gk.agent import road
    (tmp_path / "road" / "memories").mkdir(parents=True)
    cat = {"memories": [{"key": "A#0", "cards": [{"name": "テストカード+"}, {"name": "別+"}]}]}
    path = tmp_path / "road" / "memories" / "テスト.json"
    path.write_text(json.dumps(cat, ensure_ascii=False))
    edit = [{"kind": "value", "line": "好印象+5", "to": "好印象+6"}]
    found = {"テストカード+": {"effects": edit, "source": "master", "picks": ["x"]},
             "別+": {"effects": edit, "source": "read"}}
    notes = road.record_customs(_run(tmp_path, memset={"key": "A#0"}), found, [])
    got = json.loads(path.read_text())["memories"][0]["cards"]
    assert notes == ["テストカード+: recorded on A#0"]
    assert got[0]["custom"]["source"] == "master" and "custom" not in got[1]


def test_compile_stage_takes_the_record_behind_console_lines():
    rec = customs.master_variant(MASTER, MASTER["variants"][1])   # 115% and 体力 3
    lines, records = customs.as_lines({"テストカード+": rec}, DB)
    cfg = compile_stage({"custom": lines, "custom_effects": records}, DB)
    assert cfg["rules"]["custom"]["テストカード+"]["cost"]["stamina"] == 3
    edited = compile_stage({"custom": {"テストカード+": ["好印象+5", "好印象の80％分パラメータ上昇"]},
                            "custom_effects": records}, DB)
    assert edited["rules"]["custom"]["テストカード+"]["cost"]["stamina"] == 5   # lines edited: the record no longer applies


HANAMOYU_MASTER = {
    "id": "p_card-hanamoyu",
    "upgrade": 1,
    "max": 1,
    "lines": [
        "ランダムな強化済みスキルカードを、手札に生成",
        "スキルカード使用数追加+1",
        "次のターン、スキルカードを引く",
    ],
    "flags": ["once", "unique"],
    "stamina": 0,
    "force_stamina": 0,
    "cost": None,
    "options": [
        {"id": "opt_genki", "label": "元気追加", "points": [70], "grow": []},
        {"id": "opt_score", "label": "パラメータ追加", "points": [70], "grow": []},
    ],
    "variants": [
        {
            "picks": [0, 1],
            "lines": [
                "ランダムな強化済みスキルカードを、手札に生成",
                "スキルカード使用数追加+1",
                "次のターン、スキルカードを引く",
                "パラメータ+6",
            ],
            "flags": ["once", "unique"],
            "stamina": 0,
        },
        {
            "picks": [1, 0],
            "lines": [
                "ランダムな強化済みスキルカードを、手札に生成",
                "スキルカード使用数追加+1",
                "次のターン、スキルカードを引く",
                "元気+4",
            ],
            "flags": ["once", "unique"],
            "stamina": 0,
        },
    ],
}


def test_hanamoyu_live_ocr_slip_and_fuzzy_master_match():
    base = HANAMOYU_MASTER["lines"]

    # 1. Exact Run #3 live battle OCR slip on uncustomised 花萌ゆ季節+ (leading+trailing レッスン中1回 + `手札にû生成`):
    #    must be recognised as plain (None), never returning a bogus `read` customisation.
    live_plain = (
        "レッスン中1回ランダムな強化済みスキルカードを、手札にû生成"
        "スキルカード使用数追加+1次のターン、スキルカードを引くレッスン中1回"
    )
    assert customs.detect("花萌ゆ季節+", base, live_plain, HANAMOYU_MASTER) is None

    # 2. Same OCR slip (`手札にû生成` + extra Japanese OCR noise) on customised 花萌ゆ季節+ (`パラメータ追加`):
    #    bounded fuzzy fallback matches the real master pick (`source="master"`).
    live_custom_slip = (
        "レッスン中1回ランダムな強化済スキルカードを、手札にûあ生成"
        "スキルカード使用数追加+1次のターン、スキルカードを引くパラメータ+6レッスン中1回"
    )
    rec = customs.detect("花萌ゆ季節+", base, live_custom_slip, HANAMOYU_MASTER)
    assert rec is not None
    assert rec["source"] == "master"
    assert rec["picks"] == ["パラメータ追加"]
    assert any(e["kind"] == "add" and e["to"] == "パラメータ+6" for e in rec["effects"])

    # 3. Uncustomised card with a 1-char Japanese OCR slip must NOT be falsely customised.
    uncustomised_slip = (
        "ランダムな強化済みスキルカードを、手札にあ生成"
        "スキルカード使用数追加+1次のターン、スキルカードを引く"
    )
    assert customs.detect("花萌ゆ季節+", base, uncustomised_slip, HANAMOYU_MASTER) is None

    # 4. Numeric mismatch (`パラメータ+7` vs master `パラメータ+6`) must NOT falsely match master.
    wrong_num = (
        "ランダムな強化済みスキルカードを、手札に生成"
        "スキルカード使用数追加+1次のターン、スキルカードを引くパラメータ+7"
    )
    rec_wrong = customs.detect("花萌ゆ季節+", base, wrong_num, HANAMOYU_MASTER)
    assert rec_wrong is None or rec_wrong["source"] != "master"


def test_live_read_resolves_master_name_missing_from_zukan(tmp_path):
    """Run #11 regression: canonical master card names (e.g. 輝くキミへ+) whose P図鑑 entry
    was OCR'd under a look-alike spelling (輝くキ三へ+) or absent from zukan.json must still
    be matched by read_customs() against master/customs.json and compiled cleanly."""
    import asyncio
    from gk.agent import road

    kagakimi_master = {
        "id": "p_card-02-act-3_050",
        "upgrade": 1,
        "max": 1,
        "lines": [
            "やる気消費4",
            "スキルカード使用数追加+1",
            "以降、スキルカード使用時、好印象の50%分パラメータ上昇",
        ],
        "flags": ["once", "unique"],
        "stamina": 0,
        "force_stamina": 0,
        "options": [
            {"id": "opt_keep", "label": "持続効果+", "points": [100]},
            {"id": "opt_cost", "label": "やる気コスト値-", "points": [40]},
        ],
        "variants": [
            {
                "picks": [0, 1],
                "lines": [
                    "やる気消費3",
                    "スキルカード使用数追加+1",
                    "以降、スキルカード使用時、好印象の50%分パラメータ上昇",
                ],
                "flags": ["once", "unique"],
                "stamina": 0,
                "force_stamina": 0,
            },
            {
                "picks": [1, 0],
                "lines": [
                    "やる気消費4",
                    "スキルカード使用数追加+1",
                    "以降、スキルカード使用時、好印象の50%分パラメータ上昇・好印象+1",
                ],
                "flags": ["once", "unique"],
                "stamina": 0,
                "force_stamina": 0,
            },
        ],
    }
    (tmp_path / "master").mkdir()
    (tmp_path / "master" / "customs.json").write_text(
        json.dumps({"輝くキミへ+": kagakimi_master}, ensure_ascii=False)
    )

    live_text = (
        "やる気消費4スキルカード使用数追加+1"
        "以降、スキルカード使用時、好印象の50%分スコア上昇・好印象+1重複不可試験・ステージ中1回"
    )
    piles = {"texts": {"輝くキミへ+": live_text}}

    # Case 1: zukan has the OCR look-alike spelling (輝くキ三へ+) instead of canonical 輝くキミへ+.
    zukan_typo = {"kinds": {"card": [{"name": "輝くキ三へ+", "effects": kagakimi_master["lines"]}]}}
    got = asyncio.run(road.read_customs(_run(tmp_path), piles, ["輝くキミへ+"], zukan_typo))
    assert "輝くキミへ+" in got
    rec = got["輝くキミへ+"]
    assert rec["source"] == "master"
    assert rec["picks"] == ["持続効果+"]
    assert rec["effects"] == [{
        "kind": "change",
        "line": "以降、スキルカード使用時、好印象の50%分パラメータ上昇",
        "to": "以降、スキルカード使用時、好印象の50%分パラメータ上昇・好印象+1",
    }]

    # Case 2: card completely absent from zukan.json.
    zukan_empty = {"kinds": {"card": []}}
    got_empty = asyncio.run(road.read_customs(_run(tmp_path), piles, ["輝くキミへ+"], zukan_empty))
    assert got_empty["輝くキミへ+"] == rec

    # Case 3: unupgraded card text misread under + name must still be rejected as plain (not customised).
    unupgraded_text = "やる気消費4スキルカード使用数追加+1以降、スキルカード使用時、好印象の30%分スコア上昇"
    got_plain = asyncio.run(
        road.read_customs(_run(tmp_path), {"texts": {"輝くキミへ+": unupgraded_text}}, ["輝くキミへ+"], zukan_empty)
    )
    assert got_plain == {}

    # Case 4: compiled custom rule adds gain impression +1 to the use trigger.
    local_db = {
        "輝くキミへ+": {
            "type": "active",
            "cost": {"stamina": 0, "resources": {"motivation": 4}},
            "flags": ["once", "unique"],
            "source_text": kagakimi_master["lines"],
        }
    }
    compiled = compile_stage({"custom": {"輝くキミへ+": rec}}, local_db)
    assert compiled["rules"]["partial"] == []
    rule = compiled["rules"]["custom"]["輝くキミへ+"]
    assert rule["status"] == "ok"
    triggers = [r for r in rule["rules"] if r.get("do") == "trigger" and r.get("event") == "use"]
    assert len(triggers) == 1
    assert {"do": "gain", "res": "impression", "amount": 1} in triggers[0]["then"]
