"""Visually locate unlabelled rewards in a verified 活動支給 or 差し入れ sequence."""
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from gk.agent.scene import El, View, norm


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
