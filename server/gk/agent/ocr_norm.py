"""Unified Japanese OCR normalization, icon-glyph stripping, and bounded canonical matching.

Delegates directly to the shared Rust implementation in `gk-produce-ui::ocr_norm` via `gk_py`
(`_rust.load()`), except `fold_latin_diacritics` which is a lightweight pure-Python helper.

Never use fuzzy matching (`match_canonical`) for payment totals, balances, or danger dialogs.
"""
from __future__ import annotations

from collections.abc import Iterable
import re
import unicodedata

from gk.exam import _rust

WEEK_SCHEDULE_LESSON_LABEL_RE = re.compile(r"^(VO|DA|VI)[.・。,:･]?レツスン?$")
_TRAILING_CHOICE_CHEVRON_RE = re.compile(r"\s+(?:[+＋]|>{1,2}|＞{1,2}|[»≫])$")
_TRAILING_CHOICE_ELLIPSIS_RE = re.compile(r"(?:\s*[…‥⋯・･·•.．])+$")
_SMALL_KANA_TRANS = str.maketrans("ぁぃぅぇぉゃゅょっァィゥェォャュョッ", "あいうえおやゆよつアイウエオヤユヨツ")


def fold_small_kana(text: str) -> str:
    """Fold Japanese small kana (`ァ`->`ア`, `っ`->`つ`, etc.) to full-size kana without touching dakuten."""
    return (text or "").translate(_SMALL_KANA_TRANS)


def strip_trailing_choice_chevron(text: str) -> str:
    """Strip a whitespace-separated trailing confirm-chevron OCR artifact (` +`, ` >>`, ` »`) on a choice label.

    Requires at least 2 non-whitespace characters before the whitespace so attached upgrade/sign
    suffixes (`カード強化+`, `体力回復-`) and short fragments (`A +`) stay intact.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    stripped = _TRAILING_CHOICE_CHEVRON_RE.sub("", raw)
    if stripped != raw and len(re.sub(r"\s+", "", stripped)) >= 2:
        return stripped
    return raw


def strip_trailing_choice_ellipsis(text: str) -> str:
    """Strip trailing ellipsis/dot OCR jitter (`……`, `…`, `·`, `•`, `...`) on a choice label.

    Requires at least 2 non-whitespace characters before the trailing ellipsis/dots so
    standalone punctuation (`……`, `...`) and 1-char labels (`A.`) stay intact.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    stripped = _TRAILING_CHOICE_ELLIPSIS_RE.sub("", raw)
    if stripped != raw and len(re.sub(r"\s+", "", stripped)) >= 2:
        return stripped
    return raw


def strip_trailing_choice_artifacts(text: str) -> str:
    """Strip trailing confirm-chevron and ellipsis/dot OCR artifacts from a choice label."""
    return strip_trailing_choice_ellipsis(strip_trailing_choice_chevron(text))


def strip_icon_glyphs(text: str, *, strip_p: bool = True) -> str:
    """Strip P-coin, currency, stat-badge, and pictogram OCR artifacts while keeping semantic text."""
    return _rust.load().rust_strip_icon_glyphs(text or "", strip_p)


def strip_picker_icon_prefix(text: str, verb: str) -> str:
    """Strip at most one leading OCR icon/arrow/box glyph before `verb` (e.g. `ニチェンジ` -> `チェンジ`)."""
    return _rust.load().rust_strip_picker_icon_prefix(text or "", verb or "")


def contains_ui_select_cue(text: str) -> bool:
    """True for UI selection/picker cues (`選択`, `選択してください`, `選択肢`, etc.), false for tutor clauses (`選択し、`)."""
    return _rust.load().rust_contains_ui_select_cue(text or "")


def fold_dakuten(text: str) -> str:
    """Fold Japanese dakuten/handakuten combining marks (e.g. `プ`/`ブ` -> `フ`) while preserving `+`."""
    return _rust.load().rust_fold_dakuten(text or "")


def fold_latin_diacritics(text: str) -> str:
    """Fold Unicode combining diacritics on Latin letters (`Š`->`S`, `É`->`E`) without touching kana dakuten."""
    if not text or text.isascii():
        return text
    out: list[str] = []
    prev_is_latin = False
    for ch in text:
        if unicodedata.category(ch) == "Mn":
            if prev_is_latin and ch not in ("\u3099", "\u309a"):
                continue
            out.append(ch)
            continue
        if ch.isascii():
            out.append(ch)
            prev_is_latin = ch.isalpha()
            continue
        decomp = unicodedata.normalize("NFD", ch)
        if len(decomp) > 1 and decomp[0].isascii() and decomp[0].isalpha():
            base = "".join(c for c in decomp if unicodedata.category(c) != "Mn")
            if base:
                out.append(base)
                prev_is_latin = True
                continue
        out.append(ch)
        prev_is_latin = False
    return "".join(out)


def collapse_double_plus(text: str) -> str:
    """Collapse battle-OCR trailing `++` to `+`, leaving `+++` intact as invalid."""
    return _rust.load().rust_collapse_double_plus(text or "")


def fold_jp_ocr(text: str) -> str:
    """NFKC + OCR kanji fixes + dakuten/handakuten folding + JP confusables + trailing `++` -> `+`."""
    return _rust.load().rust_fold_jp_ocr(text or "")


def match_canonical(
    observed: str,
    candidates: Iterable[str],
    *,
    min_similarity: float = 0.80,
    min_margin: float = 0.08,
    exact_digits: bool = True,
    preserve_plus: bool = True,
) -> str | None:
    """Resolve `observed` against canonical `candidates` with digit-strict unique-margin matching.

    Never call on payment totals, balances, or danger dialogs.
    """
    cand_list = [c for c in candidates if isinstance(c, str)]
    return _rust.load().rust_match_canonical(
        observed or "",
        cand_list,
        min_similarity=min_similarity,
        min_margin=min_margin,
        exact_digits=exact_digits,
        preserve_plus=preserve_plus,
    )


def is_aligned_icon_glyph(
    el,
    peers,
    *,
    min_x: float | None = None,
    max_width: float | None = None,
    max_height: float | None = None,
    exclude: frozenset[str] = frozenset("Pp"),
    allow_after: bool = False,
    max_gap_ratio: float = 1.2,
) -> bool:
    """True for a tiny stateless icon glyph (e.g. '😂', 'C', 'M') aligned next to Japanese text.

    Rejects currency `'P'` by default, digits, signs, Japanese text, and unaligned standalone tokens.
    """
    return _rust.load().rust_is_aligned_icon_glyph(
        el,
        peers,
        min_x=min_x,
        max_width=max_width,
        max_height=max_height,
        exclude=exclude,
        allow_after=allow_after,
        max_gap_ratio=max_gap_ratio,
    )


def parse_pct_with_icon(text: str) -> float | None:
    """Parse a `DD.D%` rate allowing at most one leading icon glyph (`公28.9%`, `A20.1%`, `▲28.9%`)."""
    return _rust.load().rust_parse_pct_with_icon(text or "")
