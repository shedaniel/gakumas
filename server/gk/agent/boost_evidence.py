"""Check both monitored setup controls using the recorded frame. Never generate input."""
from pathlib import Path

import cv2
import numpy as np

from gk.agent.scene import norm


def gray_ticks_off(path, controls) -> bool:
    """The user identified the neutral gray square with white check as OFF."""
    if len(controls) != 2 or any(norm(e.text) != "使う" or e.badge or
                                 e.state not in ("", "dim", "unchecked") for e in controls):
        return False
    image = cv2.imread(str(path))
    tick = cv2.imread(str(Path(__file__).with_name("refs") / "setup" / "boost-gray.png"), 0)
    if image is None or tick is None:
        return False
    height, width = image.shape[:2]
    anchors = np.array([e.box for e in controls]) * [width, height, width, height]
    if not np.isfinite(anchors).all() or (anchors < 0).any() or (anchors[:, 2:] <= 0).any():
        return False
    a, b = sorted(anchors, key=lambda box: box[0])
    pitch = b[0] + b[2]/2 - a[0] - a[2]/2
    if pitch < 24 or abs(a[1]+a[3]-b[1]-b[3]) > pitch * .3:
        return False
    # Icon OCR includes the item above the text. Locate light square components
    # beside each label independently and require two distinct aligned matches.
    matches = []
    for x, y, w, h in (a, b):
        if x+w > width+1 or y+h > height+1 or w > 1.3*pitch or h > 1.7*pitch:
            return False
        left = max(0, round(x - .83*pitch))
        top = max(0, round(y+h - .92*pitch))
        region = image[top:round(y+h+.28*pitch), left:round(x+w*.65)]
        if not region.size:
            return False
        mask = (region.min(axis=2) >= 150).astype(np.uint8)
        found = []
        for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            i, j, u, v = cv2.boundingRect(contour)
            if not (.21*pitch <= u <= .46*pitch and .88*u <= v <= 1.12*u):
                continue
            square = cv2.resize(region[j:j+v, i:i+u], tick.shape[::-1])
            core = square[2:-2, 2:-2]
            if np.percentile(np.ptp(core, axis=2), 95) > 22 or not 190 < core.mean() < 231:
                continue
            gray = cv2.cvtColor(square, cv2.COLOR_BGR2GRAY)
            if cv2.matchTemplate(gray, tick, cv2.TM_CCOEFF_NORMED).item() > .77:
                found.append((left+i, top+j, u))
        if len(found) != 1:
            return False
        matches.append(found[0])
    (x1, y1, s1), (x2, y2, s2) = matches
    return (.73*pitch < x2-x1 < 1.38*pitch and abs(y1-y2) < .2*s1
            and abs(s1-s2) < .2*s1)
