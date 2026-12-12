"""Image evidence and transaction checks for the desktop 特別指導 screens."""
from __future__ import annotations

import re

import cv2
import numpy as np

from gk.agent.scene import El, View, norm


def tile_evidence(frame: np.ndarray, tile: El) -> tuple[bool, bool] | None:
    """Return (upgraded, disabled) for a complete card square, or None if inconclusive."""
    height, width = frame.shape[:2]
    x, y, w, h = (round(a * b) for a, b in zip(tile.box, (width, height, width, height), strict=True))
    if not (0 <= x < x+w <= width and 0 <= y < y+h <= height and .9*h <= w <= 1.1*h):
        return None
    hsv = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2HSV)
    hue, sat, value = cv2.split(hsv)
    # Card rims and lettering are near white even on dark illustrations. Disabled
    # tiles have a half-bright overlay. Reject fades, blank frames and flat patches.
    peak = np.percentile(value, 95)
    if value.std() < 10 or not (105 <= peak <= 155 or peak >= 220):
        return None
    dim = peak <= 155
    # Red top and crossbar of the red-to-gold +, relative to the detected tile.
    # Compare to its own brightness so dimmed signatures still inform the deck.
    red = ((hue < 13) | (hue > 172)) & (sat > 95) & (value > .70 * peak)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    gold = (hue > 12) & (hue < 36) & (sat > 80)
    plus = any(.81 < (left + bw/2)/w < .91 and .42 < (top + bh/2)/h < .53
               and .10*w <= bw <= .19*w and .08*h <= bh <= .18*h
               and .30 <= area/(bw*bh) <= .76
               and gold[top+bh:top+bh+round(.06*h), left+bw//4:left+3*bw//4].mean() > .22
               for left, top, bw, bh, area in boxes[1:])
    return plus, dim


def option_label(text: str) -> str:
    """Drop the price. Keep the effect, sign and any explicit level for exact matching."""
    return re.sub(r"P(?:ポイント)?\d+$", "", norm(text), flags=re.I)


def price_matches(v: View, control: El, cost: int, *, below: bool = False) -> bool:
    """Reject guessed master defaults and contradictory neighbouring price readings."""
    x, y, w, h = control.box
    prices = set()
    for e in v.elements:
        if e.kind not in ("text", "button") or e.badge:
            continue
        cx, cy = e.centre
        if e is control:
            m = re.search(r"P(?:ポイント)?(\d+)$", norm(e.text))
        elif ((below and x <= cx <= x+w and y <= cy <= y+2*h)
              or (not below and y <= cy <= y+h and cx > control.centre[0])):
            m = re.fullmatch(r"(?:P(?:ポイント)?)?(\d+)", norm(e.text))
        else:
            continue
        if m:
            prices.add(int(m[1]))
    return prices == {cost}


def confirm_cost(v: View) -> int | None:
    amounts = set()
    for e in v.elements:
        text = norm(e.text)
        if m := re.fullmatch(r"P(?:ポイント)?(\d+)", text):
            amounts.add(int(m[1]))
        amounts.update(int(n) for pair in re.findall(r"Pポイントを?(\d+)消費|(\d+)Pポイントを?消費", text)
                       for n in pair if n)
    return amounts.pop() if len(amounts) == 1 else None


def missing_peer(frame: np.ndarray, tiles: list[El]) -> bool:
    """An unassigned bright cross in a visible card row means a detector omission."""
    if not tiles:
        return True
    height, width = frame.shape[:2]
    side = np.median([tile.box[2] for tile in tiles]) * width
    hue, sat, value = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
    red = ((hue < 13) | (hue > 172)) & (sat > 95) & (value > 178)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    for x, y, w, h, area in boxes[1:]:
        if not (.10*side <= w <= .19*side and .08*side <= h <= .18*side and .30 <= area/(w*h) <= .76):
            continue
        cx, cy = (x+w/2)/width, (y+h/2)/height
        peers = [e for e in tiles if abs(cy-e.centre[1]) <= .10*e.box[3]]
        if peers and not any(e.box[0] <= cx <= e.box[0] + e.box[2] for e in peers):
            return True
    return False
