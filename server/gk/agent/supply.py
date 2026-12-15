"""Visually locate unlabelled rewards in a verified 活動支給 or 差し入れ sequence."""
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from gk.agent.scene import El, View, fix_ocr, norm


def supply_screen(v: View, cue: str) -> bool:
    texts = [norm(e.text) for e in v.elements if e.text]
    return (cue in ("活動支給", "差し入れ") and texts.count(cue) == 1 and not v.dialog
            and any(re.fullmatch(r"\d{1,2}/\d{1,2}", t) for t in texts)
            and any("審査基準" in t or "審查基準" in t or "審查基准" in t for t in texts)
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
            if score >= .60 and y/h > header.box[1]+header.box[3] and (not best or score > best[0]):
                best = score, El("icon", (x/w, y/h, tw/w, th/h), "支給ボックス")
    return best[1] if best else None


def _clean(text):
    return norm(fix_ocr(text))


def drink_titles(titles, fragments):
    """Match a full master name, allowing one icon prefix or a split final syllable."""
    from gk.exam import rulelang

    from gk.exam import resolve
    names = {_clean(name): resolve.rules_canonical("drink", name) or name for name in rulelang.drink_db()}
    for title in titles:
        label = _clean(title.text)
        if not label:
            continue
        matches = {names[s] for s in (label, label[1:]) if s in names}
        if not matches:
            x, y, width, height = title.box
            for e in fragments:
                if (e is title or not y < e.centre[1] < y + height
                        or e.centre[0] <= title.centre[0] or abs(e.centre[0] - x - width) >= height):
                    continue
                joined = label + _clean(e.text)
                matches.update(names[s] for s in (joined, joined + "ー") if s in names)
        if not matches and len(label) >= 4:
            prefix_matches = {canon for key, canon in names.items() if key.startswith(label)}
            if len(prefix_matches) == 1:
                matches = prefix_matches
        if len(matches) == 1:
            yield title, matches.pop()


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for ca in a:
        cur = [prev[0] + 1]
        for j, cb in enumerate(b):
            cur.append(min(prev[j + 1] + 1, cur[j] + 1, prev[j] + (ca != cb)))
        prev = cur
    return prev[-1]


def effect_matches(observed, expected):
    """Digit-, sign-, uppercase-ASCII-, and kanji-strict bounded OCR similarity for effect lines."""
    obs = _clean(observed)
    exp = _clean(expected)
    if not obs or not exp:
        return False
    if obs == exp:
        return True
    if (
        re.findall(r"[0-9+\-%]", obs) != re.findall(r"[0-9+\-%]", exp)
        or re.findall(r"[A-Z]", obs) != re.findall(r"[A-Z]", exp)
        or re.findall(r"[\u4e00-\u9fff]", obs) != re.findall(r"[\u4e00-\u9fff]", exp)
    ):
        return False
    max_len = max(len(obs), len(exp))
    min_len = min(len(obs), len(exp))
    if max_len < 6 or min_len < 4:
        return False
    limit = 1 if max_len <= 8 else 2
    return _edit_distance(obs, exp) <= limit and SequenceMatcher(None, obs, exp).ratio() >= 0.80


def drink_effects(elements, title, lines):
    below = sorted(
        (e for e in elements if e.centre[1] > title.centre[1]
         and not (len(norm(e.text)) == 1 and norm(e.text).isascii() and norm(e.text).isalpha())),
        key=lambda e: (e.centre[1], e.centre[0]),
    )
    readings = [e.text for e in below]
    readings.extend(a.text + b.text for a, b in zip(below, below[1:])
                    if abs(b.centre[1] - a.centre[1]) < 2 * max(a.box[3], b.box[3]))
    return bool(lines) and all(any(effect_matches(text, line) for text in readings) for line in lines)


def drink_transition(view, state, report):
    """Separate an already accepted drink and its support bonus from the next offer."""
    from gk.exam import rulelang

    labels = [norm(e.text) for e in view.elements]
    if (view.dialog or not state.campaign_origin or "活動支給" not in labels
            or any(e.state == "primary" for e in view.all("button"))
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
    titles = list(drink_titles([e for e in view.all("button") if e.state == "secondary"], view.all("text")))
    lines = (rulelang.drink_db().get(name) or {}).get("source_text", [])
    if len(titles) != 1 or titles[0][1] != name or not drink_effects(view.all("text"), titles[0][0], lines):
        return None
    title, _ = titles[0]
    report.update(screen="popup_reward", recommendation={"action":"dismiss_popup","drink":name,"receipt_only":True},
                  planned_tap={"label":title.text,"point":list(title.centre),
                               "reason":"acknowledge verified supply drink receipt"})
    return report
