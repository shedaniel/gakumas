"""Visually locate unlabelled rewards in a verified 活動支給 or 差し入れ sequence."""
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from gk.agent import ocr_norm
from gk.agent.scene import El, View, fix_ocr, norm
from gk.exam.customs import edit_distance as _edit_distance


def supply_screen(v: View, cue: str) -> bool:
    texts = [norm(e.text) for e in v.elements if e.text]
    return (cue in ("活動支給", "差し入れ") and texts.count(cue) == 1 and not v.dialog
            and any(re.search(r"(?:^|\D)\d{1,2}\s*/\s*\d{1,2}(?:\D|$)", t) for t in texts)
            and any("審査基準" in ocr_norm.fold_jp_ocr(t) for t in texts)
            and not any(e.state == "primary" or e.tile_class == "card" for e in v.elements)
            and not any(w in t for w in ("選択", "選ん", "決定", "受け取", "キャンセル", "獲得", "確認",
                                          "購入", "消費", "交換", "削除", "チェンジ") for t in texts))


def outline(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return cv2.subtract(cv2.GaussianBlur(gray, (0, 0), 3), gray)


@lru_cache(maxsize=1)
def templates():
    folder = Path(__file__).with_name("refs") / "rewards"
    return [outline(cv2.imread(str(path))) for path in sorted(folder.glob("supply-*.png"))]


def chest(frame: np.ndarray, v: View, cue: str) -> El | None:
    """All visible chests are sequential grants. Locate the clearest clasp and lid."""
    if not isinstance(frame, np.ndarray) or not supply_screen(v, cue):
        return None
    header = next(e for e in v.elements if norm(e.text) == cue)
    f = outline(cv2.resize(frame, (540, 960), interpolation=cv2.INTER_AREA))
    h, w = f.shape
    best = None
    for ref in templates():
        for scale in (.94, 1., 1.04):
            template = cv2.resize(ref, None, fx=scale, fy=scale)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(f, template, cv2.TM_CCOEFF_NORMED))
            th, tw = template.shape
            if score >= .55 and y/h > header.box[1]+header.box[3] and (not best or score > best[0]):
                best = score, El("icon", (x/w, y/h, tw/w, th/h), "支給ボックス")
    return best[1] if best else None


def _clean(text):
    return norm(fix_ocr(text))


_DRINK_CANON_CACHE: tuple[int, tuple[str, ...], dict[str, str]] | None = None


def _canonical_drink_index() -> tuple[tuple[str, ...], dict[str, str]]:
    """Cached `(sorted canonical drink names, fold_jp_ocr(name) -> canonical)` from `rulelang.drink_db()`."""
    global _DRINK_CANON_CACHE
    from gk.exam import resolve, rulelang

    db = rulelang.drink_db()
    if _DRINK_CANON_CACHE is not None and _DRINK_CANON_CACHE[0] == id(db):
        return _DRINK_CANON_CACHE[1], _DRINK_CANON_CACHE[2]
    canonical = tuple(sorted({resolve.rules_canonical("drink", name) or name for name in db}))
    by_folded: dict[str, str] = {}
    for name in canonical:
        by_folded.setdefault(ocr_norm.fold_jp_ocr(name), name)
    _DRINK_CANON_CACHE = (id(db), canonical, by_folded)
    return canonical, by_folded


def canonical_drink_name(
    text: str | None,
    *,
    strip_leading: bool = False,
    allow_fuzzy: bool = False,
) -> str | None:
    """Resolve an OCR'd or catalog P-drink name to its canonical master/rule name via `resolve` + `ocr_norm`.

    Fails closed (`None`) on empty or unrecognized strings.
    """
    from gk.exam import resolve

    raw = (text or "").strip()
    if not raw:
        return None
    if hit := resolve.rules_canonical("drink", raw):
        return hit
    canonical, by_folded = _canonical_drink_index()
    label = ocr_norm.strip_icon_glyphs(fix_ocr(raw))
    if not label:
        return None
    if hit := resolve.rules_canonical("drink", label):
        return hit
    candidates = (label, label[1:]) if strip_leading and len(label) > 1 else (label,)
    for candidate in candidates:
        if hit := by_folded.get(ocr_norm.fold_jp_ocr(candidate)):
            return hit
    if allow_fuzzy:
        return ocr_norm.match_canonical(label, canonical)
    return None


def drink_titles(titles, fragments):
    """Match a full master name via ocr_norm, joining a split trailing fragment if needed."""
    for title in titles:
        label = ocr_norm.strip_icon_glyphs(fix_ocr(title.text))
        if not label:
            continue
        matched = canonical_drink_name(title.text, strip_leading=True, allow_fuzzy=True)
        if not matched:
            x, y, width, height = title.box
            joined_hits = set()
            for e in fragments:
                if (e is title or not y < e.centre[1] < y + height
                        or e.centre[0] <= title.centre[0] or abs(e.centre[0] - x - width) >= height):
                    continue
                hit = canonical_drink_name(
                    label + ocr_norm.strip_icon_glyphs(fix_ocr(e.text)),
                    strip_leading=True,
                    allow_fuzzy=True,
                )
                if hit:
                    joined_hits.add(hit)
            if len(joined_hits) == 1:
                matched = joined_hits.pop()
        if matched:
            yield title, matched


def effect_matches(observed, expected):
    """Digit-, sign-, uppercase-ASCII-, and kanji-strict bounded OCR similarity for effect lines."""
    obs = _clean(observed)
    exp = _clean(expected)
    if not obs or not exp:
        return False
    if obs == exp:
        return True
    obs_folded = ocr_norm.fold_jp_ocr(obs)
    exp_folded = ocr_norm.fold_jp_ocr(exp)
    if (
        re.findall(r"[0-9+\-%]", obs) != re.findall(r"[0-9+\-%]", exp)
        or re.findall(r"[A-Z]", obs) != re.findall(r"[A-Z]", exp)
        or re.findall(r"[\u4e00-\u9fff]", obs_folded) != re.findall(r"[\u4e00-\u9fff]", exp_folded)
    ):
        return False
    if obs_folded == exp_folded:
        return True
    max_len = max(len(obs_folded), len(exp_folded))
    min_len = min(len(obs_folded), len(exp_folded))
    if max_len < 6 or min_len < 4:
        return False
    limit = 1 if max_len <= 8 else 2
    return (
        _edit_distance(obs_folded, exp_folded) <= limit
        and ocr_norm.match_canonical(obs, (exp,), min_similarity=0.80) == exp
    )


_KATAKANA_RE = re.compile(r"[\u30a0-\u30ff]")


def effect_matches_katakana_drops(
    observed: str,
    expected: str,
    *,
    min_expected_len: int = 20,
    max_drops: int = 3,
    min_similarity: float = 0.85,
) -> bool:
    """Match an effect line via `effect_matches`, or allow bounded katakana-only OCR omissions
    on long lines while preserving exact digits, signs, `%`, uppercase ASCII, kanji, hiragana,
    and punctuation."""
    if effect_matches(observed, expected):
        return True
    obs = _clean(observed)
    exp = _clean(expected)
    if not obs or not exp:
        return False
    obs_folded = ocr_norm.fold_jp_ocr(obs)
    exp_folded = ocr_norm.fold_jp_ocr(exp)
    drops = len(exp_folded) - len(obs_folded)
    if len(exp_folded) < min_expected_len or drops < 1 or drops > max_drops:
        return False
    if (
        re.findall(r"[0-9+\-%]", obs) != re.findall(r"[0-9+\-%]", exp)
        or re.findall(r"[A-Z]", obs) != re.findall(r"[A-Z]", exp)
        or _KATAKANA_RE.sub("", obs_folded) != _KATAKANA_RE.sub("", exp_folded)
    ):
        return False
    it = iter(exp_folded)
    if not all(ch in it for ch in obs_folded):
        return False
    return ocr_norm.match_canonical(obs, (exp,), min_similarity=min_similarity) == exp


def drink_effects(elements, title, lines):
    raw_below = sorted(
        (e for e in elements if e.centre[1] > title.centre[1]),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    below = [
        e for e in raw_below
        if not ocr_norm.is_aligned_icon_glyph(e, raw_below, allow_after=True, max_gap_ratio=2.0)
    ]
    readings = [e.text for e in below]

    def _add_grouped_rows(els: list[El]) -> None:
        rows: list[list[El]] = []
        for e in els:
            if rows:
                prev_row = rows[-1]
                row_y = sum(item.centre[1] for item in prev_row) / len(prev_row)
                max_h = max(max(item.box[3] for item in prev_row), e.box[3])
                if abs(e.centre[1] - row_y) <= 0.5 * max_h:
                    prev_row.append(e)
                    continue
            rows.append([e])
        row_items: list[tuple[float, float, str]] = []
        for row in rows:
            row.sort(key=lambda item: item.centre[0])
            text = "".join(item.text for item in row)
            if len(row) > 1:
                readings.append(text)
            row_items.append((
                sum(item.centre[1] for item in row) / len(row),
                max(item.box[3] for item in row),
                text,
            ))
        for (ay, ah, atext), (by, bh, btext) in zip(row_items, row_items[1:]):
            if abs(by - ay) < 2 * max(ah, bh):
                readings.append(atext + btext)

    _add_grouped_rows([e for e in below if e.kind == "text"])
    tx, _, tw, _ = title.box
    _add_grouped_rows([
        e for e in below
        if e.kind == "button"
        and e.state not in ("primary", "dim", "disabled")
        and e.box[0] >= tx - 0.05
        and e.box[0] + e.box[2] <= tx + tw + 0.05
    ])

    def _matches(text: str, line: str) -> bool:
        return effect_matches_katakana_drops(text, line, min_expected_len=20, max_drops=4, min_similarity=0.85)

    return bool(lines) and (
        all(any(_matches(text, line) for text in readings) for line in lines)
        or (len(lines) > 1 and any(_matches(text, "".join(lines)) for text in readings))
    )


def drink_transition(view, state, report):
    """Separate an already accepted drink and its support bonus from the next offer."""
    from gk.exam import rulelang

    labels = [norm(e.text) for e in view.elements]
    if (view.dialog or not state.campaign_origin
            or not any(cue in labels for cue in ("活動支給", "差し入れ"))
            or not any(e.state == "dim" and norm(e.text) == "受け取る" for e in view.all("button"))):
        return None
    last = next((row for row in reversed(state.prior_history + state.history) if row.get("planned_tap")), {})
    rec = last.get("recommendation") or {}
    if last.get("week") != state.week or last.get("dry_run") or not last.get("ts") or view.ts <= last["ts"]:
        return None
    if any("Pドリンク獲得時" in (text + text) for text in labels):
        report.update(screen="popup_reward", recommendation={"action": "wait_reward_transition"})
        return report
    name = rec.get("pick")
    if (rec.get("action") != "confirm_drink" or not name or name not in state.drinks
            or state.drinks != rec.get("resulting_drinks") or any(e.tile_class == "drink" for e in view.all("tile"))):
        return None
    candidates = [
        e for e in view.all("button")
        if e.state in ("secondary", "primary") and norm(e.text) != "受け取る"
    ]
    titles = list(drink_titles(candidates, view.all("text")))
    lines = (rulelang.drink_db().get(name) or {}).get("source_text", [])
    if len(titles) != 1 or titles[0][1] != name:
        return None
    title, _ = titles[0]
    if any(e is not title and e.state == "primary" for e in view.all("button")):
        return None
    if not drink_effects(view.all("text"), title, lines):
        return None
    report.update(screen="popup_reward", recommendation={"action":"dismiss_popup","drink":name,"receipt_only":True},
                  planned_tap={"label":title.text,"point":list(title.centre),
                               "reason":"acknowledge verified supply drink receipt"})
    return report
