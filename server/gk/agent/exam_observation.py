"""Evidence shared by consecutive reads of a Produce exam hand."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher
from itertools import combinations
import re

from gk.agent.scene import norm
from gk.exam import resolve

_OCR_FOLD = str.maketrans(
    "ぁぃぅぇぉっゃゅょゎゕゖがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽゔ",
    "あいうえおつやゆよわかけかきくけこさしすせそたちつてとはひふへほはひふへほう",
)
_KATA_DASH = re.compile(r"(?<=[ァ-ヶ])[一—―−]")


def _fold_base(text: str) -> str:
    chars = [chr(ord(ch) - 0x60) if 0x30A1 <= ord(ch) <= 0x30F6 else ch for ch in text]
    return "".join(chars).translate(_OCR_FOLD).lower()


def canonical_card(text: str, candidates: Iterable[str] = ()) -> str | None:
    """Resolve one card OCR label to a canonical key, allowing bounded OCR similarity on candidates."""
    name = _KATA_DASH.sub("ー", norm(text or "").replace("！", "!").replace("＋", "+"))
    if not name or name.endswith("+++"):
        return None
    exact = resolve.rules_canonical("card", name)
    if not exact and name.endswith("++"):
        exact = resolve.rules_canonical("card", name[:-1])
    if exact:
        return exact
    if not candidates:
        return None
    effective = name[:-1] if name.endswith("++") else name
    q_plus = effective.endswith("+")
    q_raw = effective[:-1] if q_plus else effective
    q_fold = _fold_base(q_raw)
    if not q_fold:
        return None
    q_chars = set(q_fold)
    scored: list[tuple[float, str]] = []
    seen: set[str] = set()
    for cand in candidates:
        key = resolve.card_key(cand)
        if not key or key in seen or key.endswith("+") != q_plus:
            continue
        seen.add(key)
        c_raw = key[:-1] if q_plus else key
        c_fold = _fold_base(c_raw)
        if not c_fold or q_chars.isdisjoint(c_fold) or abs(len(q_fold) - len(c_fold)) > max(1, len(c_fold) // 4):
            continue
        f_ratio = SequenceMatcher(None, q_fold, c_fold).ratio()
        r_ratio = SequenceMatcher(None, q_raw.lower(), c_raw.lower()).ratio()
        score = 0.85 * f_ratio + 0.15 * r_ratio
        if (q_fold == c_fold and len(q_fold) >= 2) or (len(c_fold) >= 4 and f_ratio >= 0.80 and score >= 0.80):
            scored.append((score, key))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) >= 2 and scored[0][0] - scored[1][0] < 0.06:
        return None
    return scored[0][1]


def isolated_labels(elements, labels, row, *, deck=None):
    """Use the unmerged label boxes directly only when every variant is exact.

    On dark cards the coloured strips can disappear. On bright backgrounds
    multiple strips can join. Neither is a reason to shift an exact OCR box.
    When `deck` is given and an upgraded card's unupgraded variant is absent
    from the deck, an OCR reading that drops the trailing `+` is unambiguous.
    """
    if not elements or len(elements) != len(labels):
        return []
    left, top, width, height = row[:4]
    keys = [resolve.card_key(n) for n, _ in labels]
    deck_keys = {resolve.card_key(d) for d in deck if resolve.card_key(d)} if deck else None
    right = left
    slots = []
    for e, expected_key in zip(elements, keys):
        x, y, w, h = e["box"]
        canon = canonical_card(e["text"], candidates=keys)
        if canon != expected_key and deck_keys is not None and expected_key.endswith("+"):
            base_key = expected_key[:-1]
            if base_key not in deck_keys and (
                    canon == base_key
                    or canonical_card(norm(e["text"]) + "+", candidates=keys) == expected_key):
                canon = expected_key
        if (canon != expected_key
                or x < right or x+w > left+width or w <= 0 or h <= 0
                or not top <= y+h/2 <= top+height or (slots and x+w/2 - slots[-1][1] <= height)):
            return []
        name = labels[len(slots)][0]
        slots.append((name, x+w/2))
        right = x+w
    return slots


def compatible_slots(before, after):
    """Match each shared card identity in position order, including multiple copies.

    A dropped label can be absent from the shorter read. A different slot
    cannot stand in for two copies. Inputs use the existing 12 px buckets.
    """
    def positions(row):
        result = defaultdict(list)
        for name, x in row:
            result[name].append(x)
        return result
    old, new = positions(before), positions(after)
    shared = old.keys() & new.keys()
    for name in shared:
        short, long = sorted((old[name], new[name]), key=len)
        if not any(all(abs(a-b) <= 3 for a, b in zip(short, subset))
                   for subset in combinations(long, len(short))):
            return False
    return bool(shared)


def stable_subset(reads):
    """A loose read can omit a label, never shift or replace one.

    Compare all samples with one fullest hand. Per-pair tolerance alone
    lets a sliding card move one bucket at a time for the entire window.
    Use the one-bucket uncertainty already used when counting distinct slots.
    """
    reference = max((h["hand"] for h in reversed(reads)), key=len)
    if any(h.get("genki_conflict") for h in reads) and any(
            not h.get("genki_conflict") and h.get("genki") is not None for h in reads):
        return False
    for field in ("turns_left", "hp", "genki", "score", "type", "mult"):
        if len({h[field] for h in reads if h.get(field) is not None}) > 1:
            return False
    for h in reads:
        hand = h["hand"]
        if hand is reference:
            continue
        # Each observation must map to a different slot in the original
        # order, including when the same title appears more than once.
        remaining = iter(reference)
        for name, x in hand:
            if not any(abs(round(x/12)-round(y/12)) <= 1
                       and resolve.card_key(name) == resolve.card_key(other)
                       for other, y in remaining):
                return False
    return True


def exam_pixel_confirmable(hud) -> bool:
    """Whether a Produce exam HUD has verified exact-slot hand and core decision scalars
    (`turns_left`, `hp`, `score`) so calm follow-up pixels confirm stability without blocking
    on missing rival scores or transient non-core fields."""
    return bool(
        hud.get("exact_slots")
        and hud.get("skip")
        and hud.get("hand")
        and not hud.get("select")
        and not hud.get("hand_partial")
        and not hud.get("lesson_dial")
        and hud.get("turns_left")
        and hud.get("hp") is not None
        and hud.get("score") is not None
    )


def repeated_exam(before, after):
    """Can a fresh post-status HUD corroborate the preceding settled exam read?"""
    for hud in (before, after):
        if not exam_pixel_confirmable(hud) or not hud.get("type") or not hud.get("mult"):
            return False
    if any(before.get(k) is None or before[k] != after.get(k)
           for k in ("turns_left", "hp", "genki", "score", "type", "mult", "rivals")):
        return False
    return (len(before["hand"]) == len(after["hand"])
            and all(resolve.card_key(n) == resolve.card_key(m) and round(x/12) == round(y/12)
                    for (n, x), (m, y) in zip(before["hand"], after["hand"])))
