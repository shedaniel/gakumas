"""Unified Japanese OCR normalization, icon-glyph stripping, and bounded canonical matching.

Never use fuzzy matching (`match_canonical`) for payment totals, balances, or danger dialogs.
"""
from __future__ import annotations

from collections.abc import Iterable
from difflib import SequenceMatcher
import re
import unicodedata

from gk.agent.scene import OCR_FIXES, norm

_EXPLICIT_ICON_GLYPHS = frozenset("?℗©®$¥☃○●◎")
_PRESERVED_SYMBOLS = frozenset("♪♡")
_ISOLATED_P_RE = re.compile(r"(?<![A-Za-z])P+(?![A-Za-z])")
_TRAILING_DOUBLE_PLUS_RE = re.compile(r"(?<!\+)\+\+$")
_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_NON_PICTOGRAM_RE = re.compile(r"[0-9A-Za-z+\-−%\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]")
_DIGITS_RE = re.compile(r"\d+")
_SIGNED_NUM_RE = re.compile(r"[+\-−]?\d+%?")
_SIGN_RE = re.compile(r"[+\-−%]")
_PCT_RATE_RE = re.compile(r"(?:[^\d\s])?(\d{1,2}\.\d)%")

_JP_OCR_CONFUSABLES = str.maketrans({
    "一": "ー",
    "—": "ー",
    "―": "ー",
    "二": "ニ",
    "力": "カ",
    "口": "ロ",
    "夕": "タ",
    "查": "査",
    "准": "準",
    "别": "別",
})


def strip_icon_glyphs(text: str, *, strip_p: bool = True) -> str:
    """Strip P-coin, currency, stat-badge, and pictogram OCR artifacts while keeping semantic text."""
    s = unicodedata.normalize("NFKC", text or "").translate(OCR_FIXES)
    s = "".join(
        ch for ch in s
        if ch not in _EXPLICIT_ICON_GLYPHS
        and not (unicodedata.category(ch) in ("Sc", "So") and ch not in _PRESERVED_SYMBOLS)
    )
    if strip_p:
        s = _ISOLATED_P_RE.sub("", s)
    return "".join(s.split())


def fold_dakuten(text: str) -> str:
    """Fold Japanese dakuten/handakuten combining marks (e.g. `プ`/`ブ` -> `フ`) while preserving `+`."""
    out: list[str] = []
    for ch in text:
        if "\u3040" <= ch <= "\u30ff":
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if c not in ("\u3099", "\u309a")))
        else:
            out.append(ch)
    return "".join(out)


def collapse_double_plus(text: str) -> str:
    """Collapse battle-OCR trailing `++` to `+`, leaving `+++` intact as invalid."""
    return _TRAILING_DOUBLE_PLUS_RE.sub("+", text)


def fold_jp_ocr(text: str) -> str:
    """NFKC + OCR kanji fixes + dakuten/handakuten folding + JP confusables + trailing `++` -> `+`."""
    s = norm(text or "")
    s = fold_dakuten(s)
    s = s.translate(_JP_OCR_CONFUSABLES)
    return collapse_double_plus(s)


def _trailing_plus(text: str) -> int:
    return len(text) - len(text.rstrip("+"))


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
    obs_raw = collapse_double_plus(norm(observed or ""))
    obs_folded = fold_jp_ocr(observed or "")
    if not obs_raw or not obs_folded:
        return None
    unique: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        unique.append(cand)
    if not unique:
        return None

    exact_raw = [c for c in unique if collapse_double_plus(norm(c)) == obs_raw]
    if len(exact_raw) == 1:
        return exact_raw[0]
    if len(exact_raw) > 1:
        return None

    obs_plus = _trailing_plus(obs_folded)
    obs_cmp = obs_folded if preserve_plus else obs_folded.rstrip("+")
    obs_raw_cmp = obs_raw if preserve_plus else obs_raw.rstrip("+")
    if exact_digits:
        obs_digits = _DIGITS_RE.findall(obs_cmp)
        obs_signed = _SIGNED_NUM_RE.findall(obs_cmp)
        obs_signs = _SIGN_RE.findall(obs_cmp)

    scored: list[tuple[float, str]] = []
    for cand in unique:
        c_raw = collapse_double_plus(norm(cand))
        c_folded = fold_jp_ocr(cand)
        if not c_folded:
            continue
        if preserve_plus and _trailing_plus(c_folded) != obs_plus:
            continue
        c_cmp = c_folded if preserve_plus else c_folded.rstrip("+")
        c_raw_cmp = c_raw if preserve_plus else c_raw.rstrip("+")
        if exact_digits:
            if (
                _DIGITS_RE.findall(c_cmp) != obs_digits
                or _SIGNED_NUM_RE.findall(c_cmp) != obs_signed
                or _SIGN_RE.findall(c_cmp) != obs_signs
            ):
                continue
        folded_ratio = SequenceMatcher(None, obs_cmp, c_cmp).ratio()
        raw_ratio = SequenceMatcher(None, obs_raw_cmp, c_raw_cmp).ratio()
        score = 0.90 * folded_ratio + 0.10 * raw_ratio
        scored.append((score, cand))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best_cand = scored[0]
    if best_score < min_similarity:
        return None
    if len(scored) >= 2 and best_score - scored[1][0] < min_margin:
        return None
    return best_cand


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
    if el.kind != "text" or el.state:
        return False
    if min_x is not None and el.box[0] < min_x:
        return False
    if max_width is not None and el.box[2] >= max_width:
        return False
    if max_height is not None and el.box[3] >= max_height:
        return False
    t = norm(el.text)
    if not (1 <= len(t) <= 2):
        return False
    is_single_letter = len(t) == 1 and t.isascii() and t.isalpha() and t not in exclude
    is_symbol_glyph = not _NON_PICTOGRAM_RE.search(t)
    if not (is_single_letter or is_symbol_glyph):
        return False
    limit = max_gap_ratio * el.box[2]
    for peer in peers:
        if peer is el or peer.kind not in ("text", "button"):
            continue
        if not _JP_CHAR_RE.search(norm(peer.text)):
            continue
        if abs(peer.centre[1] - el.centre[1]) >= peer.box[3] / 2:
            continue
        if 0 <= peer.box[0] - el.centre[0] < limit:
            return True
        if allow_after and 0 <= el.centre[0] - (peer.box[0] + peer.box[2]) < limit:
            return True
    return False


def parse_pct_with_icon(text: str) -> float | None:
    """Parse a `DD.D%` rate allowing at most one leading icon glyph (`公28.9%`, `A20.1%`, `▲28.9%`)."""
    cleaned = strip_icon_glyphs(text, strip_p=False)
    m = _PCT_RATE_RE.fullmatch(cleaned)
    return float(m[1]) if m else None
