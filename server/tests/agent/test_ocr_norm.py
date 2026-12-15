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
