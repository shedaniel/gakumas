"""Unit tests for the unified OCR normalization and bounded canonical matcher."""
import pytest

from gk.agent import ocr_norm
from gk.agent.scene import El


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("? 元気追加", "元気追加"),
        ("？ 元気追加", "元気追加"),
        ("P 集中+ 40", "集中+40"),
        ("スキルカード強化 P 追加 70", "スキルカード強化追加70"),
        ("削除 ©100", "削除100"),
        ("℗ パラメータ+ 40", "パラメータ+40"),
        ("® 集中+", "集中+"),
        ("☃ 強化 100", "強化100"),
        ("○元気+9", "元気+9"),
        ("●集中+5", "集中+5"),
        ("◎集中+5", "集中+5"),
        ("$100", "100"),
        ("¥200", "200"),
        ("￥200", "200"),
        ("😂 好調4ターン", "好調4ターン"),
        ("Ⓟ 70", "70"),
        ("PERFECT", "PERFECT"),
        ("SPレッスン", "SPレッスン"),
        ("UP!", "UP!"),
        ("小悪魔になっちゃえ♪", "小悪魔になっちゃえ♪"),
        ("♡ハートの合図", "♡ハートの合図"),
        ("好調+1", "好調+1"),
        ("コスト値-", "コスト値-"),
        ("", ""),
    ],
)
def test_strip_icon_glyphs(raw, expected):
    assert ocr_norm.strip_icon_glyphs(raw) == expected


def test_strip_icon_glyphs_preserve_p_option():
    assert ocr_norm.strip_icon_glyphs("Pドリンク", strip_p=False) == "Pドリンク"
    assert ocr_norm.strip_icon_glyphs("© Pドリンク", strip_p=False) == "Pドリンク"
    assert ocr_norm.strip_icon_glyphs("P28.9%", strip_p=False) == "P28.9%"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("アドリプ+", "アドリブ+"),
        ("アドリプ++", "アドリブ+"),
        ("エキサイト++", "エキサイト+"),
        ("スタンドプレ一", "スタンドプレー"),
        ("「メ二ュー>設定」からいつでも変更できます。", "「メニュー>設定」からいつでも変更できます。"),
        ("スキル力ード", "スキルカード"),
        ("プ口デューサー", "プロデューサー"),
        ("ス夕ミナ", "スタミナ"),
        ("審查基准", "審査基準"),
        ("特别指導", "特別指導"),
        ("１ターン", "1ターン"),
        ("（SSR）", "(SSR)"),
        ("ｱﾄﾞﾘﾌﾞ+", "アドリブ+"),
        ("ゃる気+4", "やる気+4"),
        ("ャル気+4", "ヤル気+4"),
        ("レッスン開始時", "レツスン開始時"),
    ],
)
def test_fold_jp_ocr_equivalences(a, b):
    assert ocr_norm.fold_jp_ocr(a) == ocr_norm.fold_jp_ocr(b)


def test_fold_jp_ocr_preserves_triple_plus_and_plus_distinction():
    assert ocr_norm.fold_jp_ocr("アドリブ++") == ocr_norm.fold_jp_ocr("アドリブ+")
    assert ocr_norm.fold_jp_ocr("アドリブ+++") != ocr_norm.fold_jp_ocr("アドリブ+")
    assert ocr_norm.fold_jp_ocr("アドリブ") != ocr_norm.fold_jp_ocr("アドリブ+")
    assert ocr_norm.collapse_double_plus("アドリブ++") == "アドリブ+"
    assert ocr_norm.collapse_double_plus("アドリブ+++") == "アドリブ+++"


def test_match_canonical_resolves_confusables_and_drops():
    assert ocr_norm.match_canonical("アドリプ++", ["アドリブ", "アドリブ+", "静かな意志+"]) == "アドリブ+"
    assert ocr_norm.match_canonical("好調消費1タン", ["好調消費1ターン", "好調消費0ターン", "集中+5"]) == "好調消費1ターン"
    assert ocr_norm.match_canonical("アイスコー", ["アイスコーヒー", "初星水", "初星湯", "リカバリドリンク"]) == "アイスコーヒー"
    assert ocr_norm.match_canonical("近リカバリドリンク", ["アイスコーヒー", "ビタミンドリンク", "リカバリドリンク"]) == "リカバリドリンク"
    assert ocr_norm.match_canonical(
        "「メ二ュー>設定」からいつでも変更できます。",
        ["「メニュー>設定」からいつでも変更できます。"],
    ) == "「メニュー>設定」からいつでも変更できます。"
    assert ocr_norm.match_canonical(
        "「メニュ>設定」からいつでも変更できます。",
        ["「メニュー>設定」からいつでも変更できます。"],
    ) == "「メニュー>設定」からいつでも変更できます。"


def test_match_canonical_enforces_exact_digits_and_signs():
    assert ocr_norm.match_canonical("好調消費1タン", ["好調消費0ターン"]) is None
    assert ocr_norm.match_canonical("好調消費0ターン", ["好調消費1ターン"]) is None
    assert ocr_norm.match_canonical("70", ["40"]) is None
    assert ocr_norm.match_canonical("71", ["70", "40"]) is None
    assert ocr_norm.match_canonical("集中+4", ["集中+3", "集中+5"]) is None
    assert ocr_norm.match_canonical("パラメータ-10", ["パラメータ+10"]) is None
    assert ocr_norm.match_canonical("元気の180%", ["元気の180"]) is None
    assert ocr_norm.match_canonical("コスト値-", ["コスト値", "コスト値+"]) is None
    # Explicit opt-out allows digit fuzzing when requested.
    assert ocr_norm.match_canonical("好調消費1ターン", ["好調消費0ターン"], exact_digits=False) == "好調消費0ターン"


def test_match_canonical_preserves_plus_suffix_by_default():
    assert ocr_norm.match_canonical("アドリブ", ["アドリブ+"]) is None
    assert ocr_norm.match_canonical("アドリブ+", ["アドリブ"]) is None
    assert ocr_norm.match_canonical("アドリプ+++", ["アドリブ+"]) is None
    assert ocr_norm.match_canonical("アドリブ", ["アドリブ+"], preserve_plus=False) == "アドリブ+"


def test_match_canonical_rejects_ambiguity_and_low_similarity():
    # Equal runner-up (margin 0.0 < 0.08)
    assert ocr_norm.match_canonical("初星", ["初星水", "初星湯"]) is None
    assert ocr_norm.match_canonical("ハグ", ["バグ", "パグ"]) is None
    # Exact raw match still resolves unambiguously even with a close folded sibling.
    assert ocr_norm.match_canonical("バグ", ["バグ", "パグ"]) == "バグ"
    # Narrow non-exact margin (< 0.08) returns None.
    assert ocr_norm.match_canonical("あいうえお", ["あいうえか", "あいうえき"]) is None
    # Below similarity threshold returns None.
    assert ocr_norm.match_canonical("プロテイン", ["初星ホエイプロテイン"]) is None
    assert ocr_norm.match_canonical("", ["初星水"]) is None
    assert ocr_norm.match_canonical("初星水", []) is None


def test_is_aligned_icon_glyph():
    jp_row = El("text", (0.413, 0.485, 0.133, 0.026), "元気+9")
    focus_row = El("text", (0.420, 0.456, 0.128, 0.026), "集中+5")
    good_row = El("text", (0.389, 0.176, 0.204, 0.025), "好調4ターン")

    for glyph, peer, box in (
        ("C", jp_row, (0.376, 0.488, 0.054, 0.020)),
        ("O", jp_row, (0.376, 0.488, 0.054, 0.020)),
        ("M", focus_row, (0.363, 0.451, 0.067, 0.037)),
        ("😂", good_row, (0.343, 0.176, 0.059, 0.024)),
        ("○", good_row, (0.343, 0.176, 0.059, 0.024)),
    ):
        el = El("text", box, glyph)
        assert ocr_norm.is_aligned_icon_glyph(el, [el, peer])

    # Currency 'P', digits, signs, Japanese, multi-letter ASCII, buttons, and unaligned glyphs are rejected.
    for bad in (
        El("text", (0.343, 0.176, 0.059, 0.024), "P"),
        El("text", (0.343, 0.176, 0.059, 0.024), "5"),
        El("text", (0.343, 0.176, 0.059, 0.024), "+"),
        El("text", (0.343, 0.176, 0.059, 0.024), "−"),
        El("text", (0.343, 0.176, 0.059, 0.024), "好"),
        El("text", (0.343, 0.176, 0.059, 0.024), "SR"),
        El("button", (0.343, 0.176, 0.059, 0.024), "C", "secondary"),
        El("text", (0.200, 0.176, 0.059, 0.024), "😂"),  # too far left
        El("text", (0.343, 0.250, 0.059, 0.024), "😂"),  # wrong row
    ):
        assert not ocr_norm.is_aligned_icon_glyph(bad, [bad, good_row])

    # Trailing icon immediately right of Japanese text requires allow_after=True.
    after_m = El("text", (0.450, 0.712, 0.050, 0.027), "M")
    left_jp = El("text", (0.115, 0.712, 0.324, 0.027), "以降、ターン終了時、")
    assert not ocr_norm.is_aligned_icon_glyph(after_m, [left_jp, after_m])
    assert ocr_norm.is_aligned_icon_glyph(after_m, [left_jp, after_m], allow_after=True)


def test_parse_pct_with_icon():
    assert ocr_norm.parse_pct_with_icon("20.1%") == 20.1
    assert ocr_norm.parse_pct_with_icon("公28.9%") == 28.9
    assert ocr_norm.parse_pct_with_icon("A20.1%") == 20.1
    assert ocr_norm.parse_pct_with_icon("六20.1%") == 20.1
    assert ocr_norm.parse_pct_with_icon("▲28.9%") == 28.9
    assert ocr_norm.parse_pct_with_icon("☃28.9%") == 28.9
    assert ocr_norm.parse_pct_with_icon("AB28.9%") is None
    assert ocr_norm.parse_pct_with_icon("128.9%") is None
    assert ocr_norm.parse_pct_with_icon("28.9") is None


def test_rust_and_python_ocr_norm_equivalence(monkeypatch):
    """Rust `gk_py` bindings and pure-Python fallbacks must agree across every helper."""
    from gk.exam import _rust

    mod = _rust.load()
    for sym in (
        "rust_strip_icon_glyphs",
        "rust_fold_dakuten",
        "rust_collapse_double_plus",
        "rust_fold_jp_ocr",
        "rust_match_canonical",
        "rust_is_aligned_icon_glyph",
        "rust_parse_pct_with_icon",
        "rust_tokubetsu_option_label",
        "rust_tokubetsu_card_title",
        "rust_tokubetsu_match_card_title",
        "rust_group_preview_rows",
        "rust_extract_training_success_lines",
    ):
        assert hasattr(mod, sym), f"missing PyO3 symbol {sym}"

    strip_inputs = [
        "? 元気追加",
        "？ 元気追加",
        "P 集中+ 40",
        "スキルカード強化 P 追加 70",
        "削除 ©100",
        "℗ パラメータ+ 40",
        "® 集中+",
        "☃ 強化 100",
        "○元気+9",
        "●集中+5",
        "◎集中+5",
        "$100",
        "¥200",
        "￥200",
        "😂 好調4ターン",
        "Ⓟ 70",
        "PERFECT",
        "SPレッスン",
        "UP!",
        "小悪魔になっちゃえ♪",
        "♡ハートの合図",
        "Pドリンク",
        "© Pドリンク",
        "P28.9%",
        "",
    ]
    for raw in strip_inputs:
        for strip_p in (True, False):
            assert mod.rust_strip_icon_glyphs(raw, strip_p) == ocr_norm._py_strip_icon_glyphs(raw, strip_p=strip_p)
            assert ocr_norm.strip_icon_glyphs(raw, strip_p=strip_p) == ocr_norm._py_strip_icon_glyphs(raw, strip_p=strip_p)

    # Full kana block U+3040..U+30FF equivalence for fold_dakuten.
    all_kana = "".join(chr(cp) for cp in range(0x3040, 0x3100))
    assert mod.rust_fold_dakuten(all_kana) == ocr_norm._py_fold_dakuten(all_kana)

    fold_inputs = [
        "アドリプ+",
        "アドリプ++",
        "アドリプ+++",
        "スタンドプレ一",
        "スタンドプレ―",
        "スタンドプレ—",
        "「メ二ュー>設定」からいつでも変更できます。",
        "スキル力ード",
        "プ口デューサー",
        "ス夕ミナ",
        "審查基准",
        "特别指導",
        "１ターン",
        "（SSR）",
        "ｱﾄﾞﾘﾌﾞ+",
        "++",
        "+++",
        "",
    ]
    for raw in fold_inputs:
        assert mod.rust_collapse_double_plus(raw) == ocr_norm._py_collapse_double_plus(raw)
        assert mod.rust_fold_jp_ocr(raw) == ocr_norm._py_fold_jp_ocr(raw)

    match_cases = [
        ("アドリプ++", ["アドリブ", "アドリブ+", "静かな意志+"], {}),
        ("好調消費1タン", ["好調消費1ターン", "好調消費0ターン", "集中+5"], {}),
        ("好調消費1タン", ["好調消費0ターン"], {}),
        ("好調消費1ターン", ["好調消費0ターン"], {"exact_digits": False}),
        ("アドリブ", ["アドリブ+"], {}),
        ("アドリブ", ["アドリブ+"], {"preserve_plus": False}),
        ("ハグ", ["バグ", "パグ"], {}),
        ("バグ", ["バグ", "パグ"], {}),
        ("パラメータ-10", ["パラメータ+10"], {}),
        ("元気の180%", ["元気の180"], {}),
        ("コスト値-", ["コスト値", "コスト値+"], {}),
        ("", ["初星水"], {}),
        ("初星水", [], {}),
    ]
    for obs, cands, kw in match_cases:
        assert mod.rust_match_canonical(obs, cands, **kw) == ocr_norm._py_match_canonical(obs, cands, **kw)

    pct_inputs = ["20.1%", "公28.9%", "A20.1%", "六20.1%", "▲28.9%", "☃28.9%", "P28.9%", "AB28.9%", "128.9%", "28.9", ""]
    for raw in pct_inputs:
        assert mod.rust_parse_pct_with_icon(raw) == ocr_norm._py_parse_pct_with_icon(raw)

    # Verify Python fallback path when Rust extension is unavailable.
    monkeypatch.setattr(ocr_norm, "_rust_fn", lambda _name: None)
    assert ocr_norm.strip_icon_glyphs("削除 ©100") == "削除100"
    assert ocr_norm.fold_dakuten("バパハ") == "ハハハ"
    assert ocr_norm.collapse_double_plus("アドリブ++") == "アドリブ+"
    assert ocr_norm.fold_jp_ocr("特别指導") == ocr_norm.fold_jp_ocr("特別指導")
    assert ocr_norm.match_canonical("アドリプ++", ["アドリブ", "アドリブ+"]) == "アドリブ+"
    assert ocr_norm.parse_pct_with_icon("公28.9%") == 28.9
    jp_row = El("text", (0.413, 0.485, 0.133, 0.026), "元気+9")
    shield = El("text", (0.376, 0.488, 0.054, 0.020), "C")
    assert ocr_norm.is_aligned_icon_glyph(shield, [shield, jp_row])


def test_rust_tokubetsu_box_parsers_match_python_and_dec16_golden():
    """Pure Rust `特別指導` parsers match `training.py` and `training_debit.py` on Dec 16 fixtures."""
    from gk.agent import training, training_debit
    from gk.agent.scene import View
    from gk.exam import _rust

    mod = _rust.load()

    # 1. Option labels with P-coin / icon prefixes and prices.
    for raw, expected in (
        ("削除 ©100", "削除"),
        ("? 元気追加 70", "元気追加"),
        ("スキルカード強化 P 追加 70", "スキルカード強化追加"),
        ("☃ 集中+ 40", "集中+"),
        ("℗ パラメータ+ 40", "パラメータ+"),
        ("パラメータ上昇回数+ 70", "パラメータ上昇回数+"),
        ("パラメータ+ ポイント40", "パラメータ+"),
    ):
        assert mod.rust_tokubetsu_option_label(raw) == expected
        assert mod.rust_tokubetsu_option_label(raw) == training.option_label(raw)

    # 2. Card title normalization & catalog matching (dash/arrow/double-plus/small-kana variants).
    assert mod.rust_tokubetsu_card_title("-呼吸+") == "一呼吸+"
    assert mod.rust_tokubetsu_card_title("アドリブ++") == "アドリブ+"
    for noise in ("", "-70", "-70P", "270", "→", "↓", "M", "P"):
        assert mod.rust_tokubetsu_card_title(noise) is None
    catalog = ["アドリブ+", "スタンドプレー+", "一呼吸+", "ショット+", "楽観的+"]
    assert mod.rust_tokubetsu_match_card_title("アドリプ++", catalog) == "アドリブ+"
    assert mod.rust_tokubetsu_match_card_title("スタンドプレ一+", catalog) == "スタンドプレー+"
    assert mod.rust_tokubetsu_match_card_title("スタンドプレ―+", catalog) == "スタンドプレー+"
    assert mod.rust_tokubetsu_match_card_title("-呼吸+", catalog) == "一呼吸+"
    assert mod.rust_tokubetsu_match_card_title("シヨット+", catalog) == "ショット+"
    assert mod.rust_tokubetsu_match_card_title("→", catalog) is None
    # Duplicate candidates (e.g. two copies in deck) must still resolve uniquely.
    dup_deck = ["アドリブ+", "アドリブ+", "楽観的+"]
    assert mod.rust_tokubetsu_match_card_title("アドリブ+", dup_deck) == "アドリブ+"
    assert mod.rust_tokubetsu_match_card_title("アドリプ++", dup_deck) == "アドリブ+"

    # 3. Preview row grouping (wrapped 2-line preview text + tall box attachment).
    wrapped_els = [
        El("text", (0.35, 0.455, 0.20, 0.025), "上昇回数+"),
        El("text", (0.35, 0.425, 0.22, 0.025), "パラメータ"),
        El("text", (0.58, 0.426, 0.06, 0.024), "+6"),
        El("text", (0.35, 0.488, 0.25, 0.025), "好調4ターン"),
    ]
    rust_rows = [[wrapped_els[i].text for i in row] for row in mod.rust_group_preview_rows(wrapped_els)]
    py_rows = [[e.text for e in row] for row in training.group_preview_rows(wrapped_els)]
    assert rust_rows == py_rows == [["パラメータ", "+6"], ["上昇回数+"], ["好調4ターン"]]

    tall_els = [
        El("text", (0.32, 0.420, 0.20, 0.024), "パラメータ"),
        El("text", (0.53, 0.408, 0.09, 0.048), "+12"),
        El("text", (0.32, 0.465, 0.26, 0.024), "好調4ターン"),
        El("text", (0.32, 0.505, 0.16, 0.024), "集中+3"),
    ]
    assert [[tall_els[i].text for i in row] for row in mod.rust_group_preview_rows(tall_els)] == [
        [e.text for e in row] for row in training.group_preview_rows(tall_els)
    ]

    # 4. Single-line and two-line completion messages (13C suffix-anchored geometry).
    completion_cases = [
        [
            El("text", (0.15, 0.72, 0.70, 0.03), "楽観的+をカスタマイズしました"),
            El("text", (0.50, 0.08, 0.10, 0.03), "270"),
        ],
        [
            El("text", (0.18, 0.22, 0.44, 0.03), "楽観的+を"),
            El("text", (0.26, 0.26, 0.30, 0.03), "カスタマイズしました"),
        ],
        [
            El("text", (0.12, 0.20, 0.76, 0.03), "楽観的+"),
            El("text", (0.30, 0.24, 0.40, 0.03), "をカスタマイズしました"),
        ],
        [
            El("text", (0.15, 0.30, 0.45, 0.03), "楽観的+を"),
            El("text", (0.78, 0.32, 0.12, 0.03), "270"),
            El("text", (0.20, 0.34, 0.36, 0.03), "カスタマイズしました"),
        ],
        [
            El("text", (0.18, 0.15, 0.44, 0.03), "楽観的+を"),
            El("text", (0.20, 0.40, 0.36, 0.03), "カスタマイズしました"),
        ],
        [
            El("text", (0.05, 0.30, 0.20, 0.03), "楽観的+を"),
            El("text", (0.60, 0.34, 0.35, 0.03), "カスタマイズしました"),
        ],
        [
            El("text", (0.25, 0.74, 0.50, 0.03), "をカスタマイズしました"),
        ],
    ]
    for els in completion_cases:
        view = View(els, ts=10.0)
        py_lines = [e.text for e in training_debit._success_lines(view)]
        assert mod.rust_extract_training_success_lines(view) == py_lines
        assert mod.rust_extract_training_success_lines(els) == py_lines


def test_nfkc_edge_cases_f64_boundary_and_exclude_set_parity():
    """Verify NFKC ellipsis/celsius/voiced marks, exact f64 min_x, and set exclude membership."""
    from gk.exam import _rust

    mod = _rust.load()
    nfkc_samples = [
        "こうかい……？+",
        "気になる……",
        "37℃",
        "℃",
        "か゛",
        "カ゜",
        "゛",
        "゜",
        "‼",
        "⁇",
        "⁈",
        "⁉",
    ]
    for raw in nfkc_samples:
        for strip_p in (True, False):
            assert mod.rust_strip_icon_glyphs(raw, strip_p) == ocr_norm._py_strip_icon_glyphs(raw, strip_p=strip_p)
        assert mod.rust_fold_jp_ocr(raw) == ocr_norm._py_fold_jp_ocr(raw)
    assert mod.rust_fold_jp_ocr("か゛") == "か"
    assert mod.rust_fold_jp_ocr("゛") == ""
    assert mod.rust_match_canonical("こうかい……？+", ["こうかい……？+", "気になる……"]) == "こうかい……？+"

    # Exact f64 boundary: 0.376 must NOT suffer f32 truncation (0.375999987 < 0.376).
    jp_row = El("text", (0.413, 0.485, 0.133, 0.026), "元気+9")
    icon_c = El("text", (0.376, 0.488, 0.054, 0.020), "C")
    assert ocr_norm.is_aligned_icon_glyph(icon_c, [icon_c, jp_row], min_x=0.376) is True
    assert ocr_norm._py_is_aligned_icon_glyph(icon_c, [icon_c, jp_row], min_x=0.376) is True
    assert ocr_norm.is_aligned_icon_glyph(icon_c, [icon_c, jp_row], max_width=0.054) is False
    assert ocr_norm._py_is_aligned_icon_glyph(icon_c, [icon_c, jp_row], max_width=0.054) is False

    # Set membership: frozenset({"CC"}) must NOT exclude "C", while str "CC" DOES.
    assert ocr_norm.is_aligned_icon_glyph(icon_c, [icon_c, jp_row], exclude=frozenset({"CC"})) is True
    assert ocr_norm._py_is_aligned_icon_glyph(icon_c, [icon_c, jp_row], exclude=frozenset({"CC"})) is True
    assert ocr_norm.is_aligned_icon_glyph(icon_c, [icon_c, jp_row], exclude="CC") is False
    assert ocr_norm._py_is_aligned_icon_glyph(icon_c, [icon_c, jp_row], exclude="CC") is False


def test_rust_python_parity_over_masterdata_and_rule_catalog():
    """Zero parity diffs between Rust and Python across all real card/item/drink catalog strings."""
    import json
    import os
    from pathlib import Path
    from gk.exam import _rust, rulelang

    mod = _rust.load()
    names: set[str] = set()
    for db_fn in (rulelang.card_db, rulelang.item_db, rulelang.drink_db):
        names.update(db_fn().keys())

    gk_data = os.environ.get("GK_DATA")
    if gk_data:
        master_dir = Path(gk_data) / "master"
        for fname in ("cards.json", "items.json", "drinks.json", "ProduceCard.json", "ProduceItem.json"):
            p = master_dir / fname
            if not p.is_file():
                continue
            payload = json.loads(p.read_text())
            rows = payload.values() if isinstance(payload, dict) else payload
            for row in rows:
                if isinstance(row, dict):
                    for key in ("name", "title", "description", "desc"):
                        val = row.get(key)
                        if isinstance(val, str) and val:
                            names.add(val)

    assert len(names) >= 500
    diffs = []
    for s in sorted(names):
        if mod.rust_strip_icon_glyphs(s, True) != ocr_norm._py_strip_icon_glyphs(s, strip_p=True):
            diffs.append(("strip_p=True", s))
        if mod.rust_strip_icon_glyphs(s, False) != ocr_norm._py_strip_icon_glyphs(s, strip_p=False):
            diffs.append(("strip_p=False", s))
        if mod.rust_fold_jp_ocr(s) != ocr_norm._py_fold_jp_ocr(s):
            diffs.append(("fold_jp_ocr", s))
        if len(diffs) >= 10:
            break
    assert diffs == [], f"Rust/Python parity mismatches: {diffs}"


def test_simplified_betsu_ocr_fix_parity():
    """`'别' -> '別'` must match across `scene.norm`, `scene.fix_ocr`, and Rust/Python `ocr_norm`."""
    from gk.agent import scene

    assert scene.fix_ocr("特别 指導") == "特別 指導"
    assert scene.norm("特别 指導") == "特別指導"
    assert ocr_norm.strip_icon_glyphs("℗ 特别指導") == "特別指導"
    assert ocr_norm._py_strip_icon_glyphs("℗ 特别指導") == "特別指導"
    assert ocr_norm.fold_jp_ocr("特别指導") == "特別指導"
    assert ocr_norm._py_fold_jp_ocr("特别指導") == "特別指導"
