"""Battle inventory anchors and evidence for a single immutable popup scan."""
from __future__ import annotations

from collections import Counter
import re

import cv2
import numpy as np

from gk.agent import ocr_norm
from gk.agent.scene import El, View, norm

ZONES = ("手札", "山札", "捨札", "除外")


def _is_subseq(sub: str, full: str) -> bool:
    it = iter(full)
    return all(ch in it for ch in sub)


def _clean_inventory_title(text: str) -> str:
    """Strip leading icon glyphs/confusables and fold JP OCR variants for inventory headers."""
    cleaned = ocr_norm.strip_icon_glyphs(text, strip_p=False)
    cleaned = ocr_norm.fold_jp_ocr(cleaned)
    return cleaned.lstrip("口ロ+＋一二ニー").strip()


def is_card_inventory_title(text: str) -> bool:
    """Whether an OCR element is the `所持スキルカード` modal heading (tolerating dropped katakana/icons)."""
    cleaned = _clean_inventory_title(text)
    return len(cleaned) >= 4 and cleaned.startswith("所持") and _is_subseq(
        cleaned, ocr_norm.fold_jp_ocr("所持スキルカード")
    )


def is_item_inventory_title(text: str) -> bool:
    """Whether an OCR element is the `所持Pアイテム` modal heading (tolerating dropped katakana/icons)."""
    cleaned = _clean_inventory_title(text)
    return len(cleaned) >= 5 and cleaned.startswith("所持P") and _is_subseq(
        cleaned, ocr_norm.fold_jp_ocr("所持Pアイテム")
    )


def card_tab_count(text: str) -> int | None:
    """Extract N from `スキルカード(N)` (tolerating dropped katakana such as `スルカド(22)`)."""
    m = re.fullmatch(r"([ァ-ヶー]{3,6})\((\d+)\)", norm(text))
    if not m or not m[1].startswith("ス") or not _is_subseq(m[1], "スキルカード"):
        return None
    return int(m[2])


def inventory_button(frame: np.ndarray) -> tuple[int, int] | None:
    """The bag outline and handle immediately left of the hamburger menu. Require all three bars."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    _, _, boxes, _ = cv2.connectedComponentsWithStats((gray > 202).astype(np.uint8))
    parts = [(x + w / 2, y + h / 2, float(w), float(h), area / (w * h))
             for x, y, w, h, area in boxes[1:] if w > .015 * frame.shape[1]]
    bars = [(x, y, w) for x, y, w, h, fill in parts
            if 4 < w / h < 12 and .032 < w / frame.shape[1] < .065 and fill > .70]  # antialiasing can add a sparse fourth row
    hits = set()
    for x, y, w in bars:
        neighbours = [(cy - y) / w for cx, cy, cw in bars if abs(cx - x) < .1 * w and abs(cw - w) < .2 * w]
        if not (any(-.5 < dy < -.25 for dy in neighbours) and any(.25 < dy < .5 for dy in neighbours)):
            continue
        for cx, cy, cw, ch, fill in parts:
            if not (2.4*w < x-cx < 3.1*w and 0 < cy-y < .4*w and .9*w < cw < 1.4*w
                    and .65*w < ch < 1.1*w and .15 < fill < .55):
                continue
            if any(abs(ax-cx) < .1*w and .48*w < cy-ay < .85*w and .35*w < aw < .8*w
                   and .15*w < ah < .5*w for ax, ay, aw, ah, _ in parts):
                hits.add((round(cx), round(y)))
    return hits.pop() if len(hits) == 1 else None


def tab_count(view: View) -> int | None:
    values = {n for e in view.elements if (n := card_tab_count(e.text)) is not None}
    return values.pop() if len(values) == 1 else None


def _inventory_tabs(view: View) -> tuple[El | None, El | None]:
    """Locate the paired `スキルカード(N)` and `Pアイテム` tabs on the same row, if unique."""
    cards = [e for e in view.all("button") if card_tab_count(e.text) is not None]
    items = [e for e in view.all("button") if norm(e.text).startswith("Pアイテム")]
    if len(cards) != 1 or len(items) != 1:
        return None, None
    left, right = cards[0], items[0]
    if (left.centre[0] >= right.centre[0]
            or abs(left.centre[1] - right.centre[1]) >= min(left.box[3], right.box[3]) / 2):
        return None, None
    return left, right


def _inventory_close_button(view: View, left: El, right: El) -> El | None:
    """Return the unique non-dim `閉じる` button below the corroborated tab row, if any."""
    tab_bottom = max(left.box[1] + left.box[3], right.box[1] + right.box[3])
    closes = [
        e for e in view.all("button")
        if norm(e.text) == "閉じる" and e.state != "dim" and e.centre[1] > tab_bottom
    ]
    return closes[0] if len(closes) == 1 else None


def _has_inventory_close_below_tabs(view: View, left: El, right: El) -> bool:
    """Whether a unique non-dim `閉じる` button sits below the corroborated tab row."""
    return _inventory_close_button(view, left, right) is not None


_OWNED_INVENTORY_DISALLOWED_BUTTONS = frozenset((
    "受け取る",
    "決定",
    "決定する",
    "強化",
    "強化する",
    "削除",
    "削除する",
    "チェンジ",
    "チェンジする",
    "カスタマイズ",
    "再抽選",
    "スキップ",
    "獲得",
    "獲得する",
))


_BATTLE_ZONE_HEADER_RE = re.compile(rf"(?:{'|'.join(ZONES)})\s*\(\d+\)")


def owned_inventory_overlay_close(view: View) -> tuple[str, El] | None:
    """Detect an open non-battle `所持スキルカード` / `所持Pアイテム` inventory overlay and return `(title, 閉じる)`.

    Strictly fail-closed: requires no dialog, paired `(スキルカード(N), Pアイテム)` tabs on one row,
    a top-band inventory heading, a unique active `閉じる` button below the tabs, zero battle zone
    count headers (`手札(N)`/`山札(N)`/`捨札(N)`/`除外(N)`), and zero active picker/confirm buttons
    so battle deck-inspect modals and genuine card/drink/deck pickers are never misclassified.
    """
    if view.dialog:
        return None
    left, right = _inventory_tabs(view)
    if not left or not right:
        return None
    close = _inventory_close_button(view, left, right)
    if close is None:
        return None
    if any(_BATTLE_ZONE_HEADER_RE.search(norm(e.text)) for e in view.elements):
        return None
    tab_top = min(left.box[1], right.box[1])
    card_titles = [
        e for e in card_inventory_titles(view)
        if e.centre[1] < tab_top and e.box[1] < 0.25 * tab_top
    ]
    item_titles = [
        e for e in item_inventory_titles(view)
        if e.centre[1] < tab_top and e.box[1] < 0.25 * tab_top
    ]
    if not (card_titles or item_titles):
        return None
    for btn in view.all("button"):
        if btn.state == "dim":
            continue
        cleaned = ocr_norm.strip_icon_glyphs(btn.text, strip_p=False)
        if cleaned in _OWNED_INVENTORY_DISALLOWED_BUTTONS:
            return None
    title = "所持スキルカード" if card_titles else "所持Pアイテム"
    return title, close


def _is_corroborated_truncated_card_title(text: str) -> bool:
    """Truncated/garbled-tail `所持スキルカ...` heading; valid only with corroborated modal chrome."""
    cleaned = _clean_inventory_title(text)
    return cleaned.startswith(("所持スキルカ", "所持スキル")) and len(cleaned) <= 14


def _is_corroborated_truncated_item_title(text: str) -> bool:
    """Truncated/garbled-tail `所持Pアイテ...` heading; valid only with corroborated modal chrome."""
    cleaned = _clean_inventory_title(text)
    return cleaned.startswith("所持Pアイテ") and len(cleaned) <= 14


def card_inventory_titles(view: View) -> list[El]:
    """Locate `所持スキルカード` heading elements, accepting truncated/garbled-tail prefixes
    in the top title band only when corroborated by the tab row and `閉じる` button."""
    exact = [e for e in view.elements if is_card_inventory_title(e.text)]
    if exact:
        return exact
    if view.dialog:
        return []
    left, right = _inventory_tabs(view)
    if not left or not right or not _has_inventory_close_below_tabs(view, left, right):
        return []
    tab_top = min(left.box[1], right.box[1])
    return [
        e for e in view.elements
        if e.centre[1] < tab_top and e.box[1] < 0.25 * tab_top
        and _is_corroborated_truncated_card_title(e.text)
    ]


def item_inventory_titles(view: View) -> list[El]:
    """Locate `所持Pアイテム` heading elements, accepting truncated/garbled-tail prefixes
    in the top title band only when corroborated by the tab row and `閉じる` button."""
    exact = [e for e in view.elements if is_item_inventory_title(e.text)]
    if exact:
        return exact
    if view.dialog:
        return []
    left, right = _inventory_tabs(view)
    if not left or not right or not _has_inventory_close_below_tabs(view, left, right):
        return []
    tab_top = min(left.box[1], right.box[1])
    return [
        e for e in view.elements
        if e.centre[1] < tab_top and e.box[1] < 0.25 * tab_top
        and _is_corroborated_truncated_item_title(e.text)
    ]


def scroll_anchor(view: View, size: tuple[int, int]) -> tuple[int, int]:
    """Inside the list, vertically between the title and the tabs and horizontally at the tab seam."""
    from gk.agent.actions import Failed

    titles = card_inventory_titles(view) or item_inventory_titles(view)
    title = titles[0] if titles else None
    right = next((e for e in view.all("button") if norm(e.text).startswith("Pアイテム")), None)
    left = next((e for e in view.all("button") if card_tab_count(e.text) is not None), None)
    tab = right or left
    if not title or not tab or title.centre[1] >= tab.box[1]:
        raise Failed("could not locate the inventory title and tab row")
    x = right.box[0] if right else left.box[0] + left.box[2]
    top = title.box[1] + title.box[3]
    return round(size[0] * x), round(size[1] * (top + tab.box[1]) / 2)


def view_icon(view: View) -> El | None:
    """An icon describes the current mode. Ambiguous icons must not trigger the legacy toggle."""
    from gk.agent.actions import Failed

    icons = [e for e in view.all("icon") if e.text in ("view-grid", "view-list")]
    if not icons:
        return None
    if len(icons) != 1 or view.dialog or icons[0].state in ("dim", "disabled"):
        raise Failed("inventory layout icon is ambiguous or blocked")
    return icons[0]


def grid_toggle(frame: np.ndarray, view: View) -> tuple[int, int] | None:
    """Small white rounded toggle just above the right tab. OCR can miss its four empty squares."""
    tab = next((e for e in view.all("button") if norm(e.text).startswith("Pアイテム")), None)
    if not tab:
        return None
    h, w = frame.shape[:2]
    tx, ty, tw, th = tab.box
    if icon := view_icon(view):
        cx, cy = icon.centre
        if (icon.text == "view-grid" and tab_count(view)
                and card_inventory_titles(view)
                and tx + tw/2 < cx < tx + tw + th/2 and 0 < ty - cy < 3*th
                and 0 < icon.box[2] < tw and 0 < icon.box[3] < th):
            return round(cx*w), round(cy*h)
        return None
    # The grid icon is four little squares, often recognized as 品. The
    # white button background can merge with a tile below it during glow.
    if (card_inventory_titles(view)
            and any(card_tab_count(e.text) is not None for e in view.all("button"))):
        controls = [e for e in view.all("button") if norm(e.text) == "品" and e.state != "dim"
                    and tx < e.centre[0] < tx + tw and 0 < ty - e.centre[1] < 1.4 * th
                    and e.box[2] < tw and e.box[3] < th]
        if len(controls) == 1:
            cx, cy = controls[0].centre
            return round(cx*w), round(cy*h)
        if len(controls) > 1:
            return None
    # The surrounding white pill can join the card illustration. Look for
    # four equally sized dark hollow squares independently of that background.
    if (not view.dialog and card_inventory_titles(view)
            and tab_count(view) and view.find("スキルカードが選択されていません")):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        _, _, boxes, _ = cv2.connectedComponentsWithStats((gray < 155).astype(np.uint8))
        squares = [(x+a/2, y+b/2, (a+b)/2) for x, y, a, b, area in boxes[1:]
                   if tx < (x+a/2)/w < tx+tw and 0 < ty-(y+b/2)/h < 1.4*th
                   and .065*th < a/h < .16*th and .7 < a/b < 1.4 and .22 < area/(a*b) < .88]
        hits = []
        for x, y, d in squares:
            group = [(cx, cy) for cx, cy, side in squares
                     if .7*d < side < 1.4*d and -.3*d < cx-x < 1.8*d and -.3*d < cy-y < 1.8*d]
            if (len(group) == 4 and all(any(abs(cx-x-u*d) < .35*d and abs(cy-y-v*d) < .35*d
                                            for cx, cy in group)
                                        for u, v in ((1.3, 0), (0, 1.3), (1.3, 1.3)))):
                hits.append(tuple(round(sum(axis)/4) for axis in zip(*group)))
        if hits:
            return hits[0] if len(hits) == 1 else None
    _, _, boxes, _ = cv2.connectedComponentsWithStats((frame.min(axis=2) > 234).astype(np.uint8))
    hits = [(round(x + a/2), round(y + b/2)) for x, y, a, b, area in boxes[1:]
            if .16*tw < a/w < .34*tw and .36*th < b/h < .78*th and area > .54*a*b
            and abs((x+a)/w - tx - tw) < .12*tw and 0 < ty - (y+b)/h < .64*th]
    return hits[0] if len(hits) == 1 else None


def evidence(piles: dict, tab: int | None, pages: int, repeated: bool) -> dict:
    counts = dict(piles.get("counts") or {})
    seen = {z: len(piles.get(z) or ()) for z in ZONES}
    total = sum(seen.values())
    exact = (total > 0 and total == sum(counts.values())
             and (tab is None or tab == total)
             and (tab is not None or all(z in counts for z in ZONES))
             and all(counts.get(z, 0) == n for z, n in seen.items()))
    return dict(pages=pages, stop="repeat" if repeated else "limit", counts=counts, observed=seen,
                observed_count=total, tab_count=tab, complete=exact and repeated)


def _rule_contains(effects: list, predicate) -> bool:
    for eff in effects or ():
        if not isinstance(eff, dict):
            continue
        if predicate(eff):
            return True
        for branch in ("then", "else"):
            if _rule_contains(eff.get(branch) or (), predicate):
                return True
    return False


def _has_turn1_score_trigger(item_rules: list, turn1_type: str | None) -> bool:
    """Whether any compiled P-item rule can add score at Turn 1 start before any card play."""
    def _adds_score(eff: dict) -> bool:
        return eff.get("do") in ("score", "score_pct")

    def _matches_turn1(eff: dict) -> bool:
        if eff.get("do") == "trigger" and eff.get("event") == "turn_start":
            cond = eff.get("cond")
            if isinstance(cond, dict) and cond.get("test") == "turn_type":
                if not turn1_type or cond.get("name") != turn1_type:
                    return False
            return _rule_contains(eff.get("then") or (), _adds_score)
        if eff.get("do") == "stage_start":
            return _rule_contains(eff.get("then") or (), _adds_score)
        return False

    return any(_rule_contains(rules, _matches_turn1) for rules in (item_rules or ()))


def _has_stage_start_remove_basic(item_rules: list) -> bool:
    """Whether any compiled P-item rule moves 「基本」 cards to 除外 at stage start."""
    def _is_remove_basic(eff: dict) -> bool:
        return eff.get("do") == "zone" and eff.get("op") == "remove_basic"

    def _at_stage_start(eff: dict) -> bool:
        return eff.get("do") == "stage_start" and _rule_contains(eff.get("then") or (), _is_remove_basic)

    return any(_rule_contains(rules, _at_stage_start) for rules in (item_rules or ()))


def turn1_passive_opening_score(
    counts: dict | None,
    zones: dict | None,
    item_rules: list,
    turn1_type: str | None,
) -> bool:
    """Whether a non-zero Turn-1 HUD score is explained by a Turn-1 passive P-item with zero cards played.

    Strictly fail-closed: requires `捨札 == 0`, every card in `除外` (if any) to be a 「基本」 card
    explained by a `stage_start` `remove_basic` item, and a compiled `turn_start`/`stage_start`
    scoring P-item applicable to `turn1_type`.
    """
    if not isinstance(counts, dict) or not isinstance(zones, dict):
        return False
    if counts.get("捨札", 0) != 0 or len(zones.get("捨札") or ()) != 0:
        return False
    removed = list(zones.get("除外") or ())
    if counts.get("除外", 0) != len(removed):
        return False
    if removed:
        if not _has_stage_start_remove_basic(item_rules):
            return False
        if any("基本" not in str(name) for name in removed):
            return False
    return _has_turn1_score_trigger(item_rules, turn1_type)


def verified_opening_read(report: dict | None, deck: list[str] | None) -> bool:
    """Whether an opening pile scan accounted for every card in `deck` across all zones.

    Normally `report["complete"]` is True (exact counts + observed footer repeat). When a
    large deck hits the scroll limit right after reading the final card (`stop == "limit"`),
    an opening `piles` scan is still verified if `tab_count == observed_count == len(deck)`,
    every zone header count matches its observed count, and any recorded zone cards match
    the `deck` multiset.
    """
    if not isinstance(report, dict) or not report.get("opening") or not deck:
        return False
    if report.get("complete"):
        tab = report.get("tab_count")
        obs = report.get("observed_count")
        return (tab is None or tab == len(deck)) and (obs is None or obs == len(deck))
    if report.get("source") != "piles" or report.get("turn_at_scan") != 1:
        return False
    counts = report.get("counts")
    observed = report.get("observed")
    if (not isinstance(counts, dict) or not isinstance(observed, dict)
            or report.get("tab_count") != len(deck)
            or report.get("observed_count") != len(deck)
            or sum(counts.values()) != len(deck)
            or sum(observed.values()) != len(deck)
            or any(counts.get(z, 0) != observed.get(z, 0) for z in ZONES)):
        return False
    zones = report.get("zones")
    if isinstance(zones, dict):
        if any(len(zones.get(z) or ()) != observed.get(z, 0) for z in ZONES):
            return False
        scanned = [n for z in ZONES for n in (zones.get(z) or ())]
        if Counter(scanned) != Counter(deck):
            return False
    return True


def quality(report: dict) -> tuple:
    """Prefer verified completion, then avoid overcounts, then use the fullest single pass."""
    seen, counts = report["observed"], report["counts"]
    over = any(n > counts[z] for z, n in seen.items() if z in counts)
    if report["tab_count"] is not None:
        over |= report["observed_count"] > report["tab_count"]
    return report["complete"], not over, report["observed_count"], len(counts)


def permanent_inventory(deck: list[str], report: dict, tracked: list[str]) -> tuple[list[str] | None, dict]:
    """A full *current* pile can include generated cards. Only an opening
    multiset with matching counts can replace a Produce run's inventory.

    Unmatched copies are evidence of uncertainty, never proof that a specific
    copy was generated. Report them by base name so a temporary + cannot mask
    a missing instance or manufacture an acquisition.
    """
    zones = report.get("zones") or {}
    scanned = [name for zone in ZONES for name in zones.get(zone, ())]
    if not report.get("opening") or report.get("turn_at_scan") != 1:
        reason = "in_battle"
    elif report.get("source") != "piles" or not report.get("complete"):
        reason = "unverified_opening"
    else:
        verified = evidence({**zones, "counts": report.get("counts")},
                            report.get("tab_count"), report.get("pages"), report.get("stop") == "repeat")
        if (verified["complete"] and verified["observed_count"] == report.get("observed_count")
                and Counter(scanned) == Counter(deck)):
            return list(deck), {"status": "verified_opening", "count": len(deck)}
        reason = "inconsistent_opening"
    prior = Counter(n.removesuffix("+") for n in tracked)
    current = Counter(n.removesuffix("+") for n in scanned)
    return None, {"status": "unknown", "reason": reason, "tracked_count": len(tracked),
                  "unverified_extra": dict(current - prior), "unseen_tracked": dict(prior - current)}


def panel_evidence(view: View) -> dict:
    """Retain the actual OCR anchors, whether or not they resolved a valid panel."""
    return {"ts": view.ts, "dialog": view.dialog.text if view.dialog else None,
            "title": [e.text for e in view.elements if _clean_inventory_title(e.text).startswith("所持")],
            "card_tab": [e.text for e in view.all("button")
                         if card_tab_count(e.text) is not None or norm(e.text).startswith("スキルカード")],
            "item_tab": [e.text for e in view.all("button") if norm(e.text).startswith("Pアイテム")],
            "modes": [{"text": e.text, "state": e.state, "box": e.box} for e in view.all("icon")
                      if e.text.startswith("view-")],
            "count": tab_count(view),
            "headers": [e.text for e in view.elements if any(z in e.text for z in ZONES)]}


def card_panel(view: View) -> bool:
    """Both tabs must belong to the same row below the card inventory heading."""
    titles = card_inventory_titles(view)
    cards = [e for e in view.all("button") if card_tab_count(e.text) is not None]
    items = [e for e in view.all("button") if norm(e.text) == "Pアイテム"]
    if view.dialog or not tab_count(view) or not len(titles) == len(cards) == len(items) == 1:
        return False
    left, right = cards[0], items[0]
    return (left.centre[0] < right.centre[0] and titles[0].centre[1] < min(left.box[1], right.box[1])
            and abs(left.centre[1] - right.centre[1]) < min(left.box[3], right.box[3])/2)


def at_hand_header(view: View) -> bool:
    """A single full hand header above the tabs proves the beginning of the scrollable list."""
    tab = next((e for e in view.all("button") if norm(e.text) == "Pアイテム"), None)
    headers = [e for e in view.elements if re.fullmatch(r"[+＋]?手札\(\d+\)", norm(e.text))]
    return bool(tab and len(headers) == 1 and headers[0].centre[1] < tab.box[1])


def retry_upgrades(opening: dict, tracked: list[str], report: dict, hud: dict) -> dict[int, str]:
    """Use only upgrades independently seen in both openings to refine a short tracked fallback.

    Never infer an unseen + from the previous attempt. Never resolve the
    physical identity of a duplicate here or certify an incomplete inventory.
    """
    from gk.exam import resolve

    try:
        if (opening["stage_key"] != "produce-final" or opening["from_turn"] != 1
                or hud.get("turns_left") != len(opening["turns"]) or hud.get("score") != 0
                or hud.get("hp") != opening["stamina"] or not hud.get("skip") or hud.get("select")
                or report["source"] != "tracked" or report["complete"]
                or report["stop"] != "repeat" or report["tab_count"] != len(tracked)):
            return {}
        prior, _ = permanent_inventory(opening["deck"], opening["deck_read"], tracked)
        if not prior or len(prior) != len(tracked) or len(prior) != opening["deck_read"]["tab_count"]:
            return {}
        zones, counts = report["zones"], report["counts"]
        if (sum(counts.values()) != len(tracked) or counts["除外"] or counts["捨札"]
                or any(len(zones[z]) != report["observed"][z] or len(zones[z]) > counts[z] for z in ZONES)
                or not 0 < report["observed_count"] == sum(map(len,zones.values())) < len(tracked)):
            return {}
        seen = [resolve.rules_canonical("card", n) for z in ZONES for n in zones[z]]
        reference = [resolve.rules_canonical("card", n) for n in prior]
        names = [resolve.rules_canonical("card", n) for n in tracked]
        if (not all(seen + reference + names) or Counter(seen) - Counter(reference)
                or any(n.endswith("+") and n not in reference for n in names)):
            return {}
        bases = Counter(n.removesuffix("+") for n in names)
        if bases != Counter(n.removesuffix("+") for n in reference):
            return {}
        return {i: name+"+" for i, name in enumerate(names)
                if not name.endswith("+") and bases[name] == 1 and name+"+" in seen}
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}


def verified_lesson_grid(view: View, zones: dict, after: float) -> El | None:
    """Match the visible zone counts and ordered art to a replay, never infer card upgrades."""
    from gk.exam import resolve

    if (view.ts <= after or not card_panel(view) or not at_hand_header(view)
            or tab_count(view) != sum(len(zones[k]) for k in ZONES)):
        return None
    icon = view_icon(view)
    close = [e for e in view.all("button") if norm(e.text) == "閉じる" and e.state == "secondary"]
    if not icon or icon.text != "view-grid" or len(close) != 1:
        return None
    headers = []
    for e in view.elements:
        match = re.fullmatch(r"[+＋]?(手札|山札|捨札|除外)\((\d+)\)", norm(e.text))
        if match:
            headers.append((e.centre[1], match[1], int(match[2])))
    headers.sort()
    if ([k for _, k, _ in headers] != ["手札", "山札"]
            or any(count != len(zones[k]) for _, k, count in headers)):
        return None
    cutoff = next(e.box[1] for e in view.all("button") if norm(e.text) == "Pアイテム")
    if not headers[0][0] < headers[1][0] < cutoff < close[0].centre[1]:
        return None
    def base(name):
        return resolve.card_key(name).removesuffix("+")
    for (top, zone, _), bottom in zip(headers, (headers[1][0], cutoff), strict=True):
        tiles = sorted((t for t in view.all("tile") if t.tile_class == "card"
                        and top < t.centre[1] < bottom), key=lambda t:t.centre[1])
        rows = []
        for t in tiles:
            if not rows or t.centre[1] - rows[-1][0].centre[1] > t.box[3]/2:
                rows.append([])
            rows[-1].append(t)
        observed = [base(t.text) for row in rows for t in sorted(row,key=lambda e:e.centre[0])]
        expected = [base(n) for n in zones[zone]]
        if (not observed or observed != expected[:len(observed)]
                or zone == "手札" and len(observed) != len(expected)
                or zone == "山札" and len(rows)<2 and len(observed) < len(expected)):
            return None
    return close[0]
