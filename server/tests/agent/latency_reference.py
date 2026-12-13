"""Frozen 27b1a69 comparison algorithms for inert latency tests only."""
from difflib import SequenceMatcher
import re

from gk.agent.road import _whole_labels, name_key, is_effect_line_name, loose_name


def best_name(text: str, names: list[str], least: float = 0.6) -> tuple[str | None, float]:
    t = name_key(text)
    best, score = None, 0.0
    for n in names:
        k = name_key(n)
        s = 1.0 if t == k else SequenceMatcher(None, t, k).ratio()
        if s > score:
            best, score = n, s
    return (best, score) if score >= least else (None, score)


def split_labels(text: str, names: list[str]) -> list[tuple[str, int]]:
    """split_names with each label's length in the box. A crowded hand cuts each label off at the next card
    (「シプレヒリクションスリリン花萌季…」), so a name's prefix (4+ characters, or 3 for a short name) counts
    too; the lengths then give the labels' widths."""
    t = name_key(text)
    out = []
    while len(t) >= 2:
        if found := _whole_labels(tuple(names)).get(t):
            out.append((found, len(t)))
            break
        best, score, used = None, 0.0, 0
        for n in names:
            k = name_key(n)
            for cut in range(max(2, len(k) - 2), min(len(t), len(k) + 2) + 1):
                s = SequenceMatcher(None, t[:cut], k).ratio()
                if s > score or (s == score and cut > used):
                    best, score, used = n, s, cut
            for size in range(min(4, len(k) - 1), len(k)):  # a cut-off label: the name's first `size` characters
                if size < 3:
                    continue
                for cut in range(max(2, size - 2), min(len(t), size + 1) + 1):
                    s = SequenceMatcher(None, t[:cut], k[:size]).ratio()
                    if s >= 0.75 and (s > score or (s == score and cut > used)):
                        best, score, used = n, s, cut
        if score < 0.6:
            break
        out.append((best, used))
        t = t[used:]
    return out


def _split_wide_entry(t: str, names: list[str], loose: bool) -> tuple[str, str] | None:
    """Recover `(name, body)` when OCR/element grouping merged a list row at x < 100 into one wide string."""
    stripped = re.sub(r"^[日口吕囗]+\s*", "", t).strip()
    if not stripped or stripped.startswith("+") or is_effect_line_name(stripped):
        return None
    nk_full = name_key(stripped)
    if names and nk_full:
        for cand in sorted(names, key=lambda n: len(name_key(n)), reverse=True):
            ck = name_key(cand)
            if ck and len(ck) >= 2 and nk_full.startswith(ck) and not is_effect_line_name(cand):
                matched = 0
                end_pos = 0
                for idx, ch in enumerate(stripped):
                    if name_key(ch):
                        matched += 1
                    if matched >= len(ck):
                        end_pos = idx + 1
                        break
                return (cand, stripped[end_pos:].strip())
        for parts in (1, 2):
            toks = stripped.split(None, parts)
            if len(toks) >= 2:
                cand_txt = " ".join(toks[:parts])
                n, _ = best_name(cand_txt, names, 0.8)
                if n and not is_effect_line_name(n) and len(cand_txt) >= max(2, len(name_key(n)) - 2):
                    return (n, toks[parts] if len(toks) > parts else "")
    if loose:
        toks = stripped.split(None, 1)
        if len(toks) == 2 and loose_name(toks[0]) and not is_effect_line_name(toks[0]):
            return (toks[0], toks[1])
    return None
