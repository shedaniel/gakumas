"""The recogniser: turns one game frame into the things on it a player could read or tap.

Everything is found from generic cues, not per-screen templates:
- text lines come from OCR (PP-OCRv5 through RapidOCR on OpenVINO);
- a button is the flat-filled shape around a text line (a pill or a panel);
- an icon button is a round shape directly above a short label;
- a badge is a small saturated red disc;
- a dialog is a wide flat panel under a coloured header band.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import cv2
import numpy as np

Box = tuple[int, int, int, int]  # x, y, w, h in frame pixels

TIMER = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")


@dataclass
class Element:
    kind: str  # text | timer | button | icon | badge | dialog | tile
    box: Box
    text: str = ""
    score: float = 1.0
    fill: tuple[int, int, int] | None = None  # RGB of a button's face
    state: str = ""  # button: primary | secondary | dim
    badge: bool = False
    children: list[int] = field(default_factory=list)

    def as_dict(self, size: tuple[int, int]) -> dict:
        """With the box normalised to the frame (0..1), as it goes on the wire."""
        w, h = size
        d = asdict(self)
        x, y, bw, bh = self.box
        d["box"] = [round(x / w, 4), round(y / h, 4), round(bw / w, 4), round(bh / h, 4)]
        return {k: v for k, v in d.items() if v not in ("", None, [], False)}


def _inside(inner: Box, outer: Box, slack: int = 2) -> bool:
    x, y, w, h = inner
    X, Y, W, H = outer
    return x >= X - slack and y >= Y - slack and x + w <= X + W + slack and y + h <= Y + H + slack


def _overlap(a: Box, b: Box) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy / max(1, min(aw * ah, bw * bh))


def _iou(a: Box, b: Box) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / max(1, aw * ah + bw * bh - inter)


def _parse_ocr_threads() -> int | None:
    raw = os.environ.get("GK_OCR_THREADS")
    if raw is None or not raw.strip():
        return None
    try:
        threads = int(raw.strip())
    except ValueError:
        raise ValueError(f"GK_OCR_THREADS must be a positive integer, got {raw!r}") from None
    if threads <= 0:
        raise ValueError(f"GK_OCR_THREADS must be a positive integer, got {raw!r}")
    return threads


class Ocr:
    """PP-OCRv5 mobile: reads the game's Japanese, digits and Latin.

    Detection runs on every frame (about 0.3 s). Recognition, the expensive part, runs only on text
    crops it has not seen: the game redraws the same labels pixel for pixel, so a return to a known
    screen or a ticking timer costs a few crops instead of the whole screen."""

    CACHE_SIZE = 5000
    MIN_SCORE = 0.5

    def __init__(
        self,
        cache: OrderedDict[bytes, tuple[str, float]] | None = None,
        cache_lock: threading.Lock | None = None,
    ):
        from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

        threads = _parse_ocr_threads()
        # OpenVINO is fastest on the x86 box; elsewhere (the Mac helper) plain ONNX Runtime. GK_OCR_ENGINE overrides.
        default = "openvino" if platform.machine() in ("x86_64", "AMD64") else "onnxruntime"
        engine = EngineType(os.environ.get("GK_OCR_ENGINE", default))
        common = {"engine_type": engine, "ocr_version": OCRVersion.PPOCRV5, "model_type": ModelType.MOBILE}
        params: dict[str, Any] = {"Global.log_level": "error", "Global.use_cls": False, "Rec.lang_type": "ch",
                                  # The frame is already 540x960: detect at that size instead of upscaling it.
                                  "Det.limit_type": "max", "Det.limit_side_len": 960, "Rec.rec_batch_num": 16}
        if threads is not None:
            if engine == EngineType.ONNXRUNTIME:
                params["EngineConfig.onnxruntime.intra_op_num_threads"] = threads
                params["EngineConfig.onnxruntime.inter_op_num_threads"] = 1
            elif engine == EngineType.OPENVINO:
                params["EngineConfig.openvino.inference_num_threads"] = threads
        for stage in ("Det", "Rec"):
            params.update({f"{stage}.{k}": v for k, v in common.items()})
        self.engine = RapidOCR(params=params)
        self.cache: OrderedDict[bytes, tuple[str, float]] = cache if cache is not None else OrderedDict()
        self.cache_lock: threading.Lock | None = cache_lock
        self.last_misses = 0

    @property
    def last_misses(self) -> int:
        tls = self.__dict__.get("_last_misses_tls")
        return getattr(tls, "value", 0) if tls is not None else 0

    @last_misses.setter
    def last_misses(self, value: int) -> None:
        tls = self.__dict__.get("_last_misses_tls")
        if tls is None:
            tls = threading.local()
            self.__dict__["_last_misses_tls"] = tls
        tls.value = value

    @staticmethod
    def _key(crop: np.ndarray) -> bytes:
        h, w = crop.shape[:2]
        return hashlib.blake2b(crop.tobytes(), digest_size=16, person=f"{w}x{h}".encode()[:16]).digest()

    def __call__(self, bgr: np.ndarray) -> list[Element]:
        from rapidocr.ch_ppocr_rec import TextRecInput

        det = self.engine._load_det_model()(bgr)
        if det.boxes is None:
            self.last_misses = 0
            return []
        crops = self.engine.crop_text_regions(bgr, det.boxes)
        keys = [self._key(c) for c in crops]
        # Resolve this frame's texts locally: trimming a full cache below can evict this frame's own hits.
        found: dict[bytes, tuple[str, float]] = {}
        lock = getattr(self, "cache_lock", None)
        with (lock if lock is not None else nullcontext()):
            for k in keys:
                if k in self.cache:
                    self.cache.move_to_end(k)
                    found[k] = self.cache[k]
        misses = [i for i, k in enumerate(keys) if k not in found]
        self.last_misses = len(misses)
        if misses:
            rec = self.engine._load_rec_model()(TextRecInput(img=[crops[i] for i in misses]))
            new_entries = [(keys[i], (text, float(score))) for i, text, score in zip(misses, rec.txts, rec.scores)]
            for key, val in new_entries:
                found[key] = val
            with (lock if lock is not None else nullcontext()):
                for key, val in new_entries:
                    self.cache[key] = val
                    self.cache.move_to_end(key)
                while len(self.cache) > self.CACHE_SIZE:
                    self.cache.popitem(last=False)
        out = []
        for quad, key in zip(det.boxes, keys):
            text, score = found[key]
            if score < self.MIN_SCORE or not text.strip():
                continue
            xs, ys = quad[:, 0], quad[:, 1]
            x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(np.ceil(xs.max())), int(np.ceil(ys.max()))
            out.append(Element("text", (x0, y0, x1 - x0, y1 - y0), text.strip(), round(score, 3)))
        return out


class Frame:
    """One frame and the cheap image measures the recogniser shares."""

    def __init__(self, bgr: np.ndarray):
        self.bgr = bgr
        self.h, self.w = bgr.shape[:2]

    @cached_property
    def smooth(self) -> np.ndarray:
        return cv2.bilateralFilter(self.bgr, 5, 20, 5)

    @cached_property
    def half(self) -> np.ndarray:
        return cv2.resize(self.bgr, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)

    @cached_property
    def hsv(self) -> np.ndarray:
        return cv2.cvtColor(self.bgr, cv2.COLOR_BGR2HSV)

    @cached_property
    def outlines(self) -> list[Box]:
        """Bounding boxes of closed outlines: catches white pills on white cards, where flat fill leaks."""
        gray = cv2.cvtColor(self.smooth, cv2.COLOR_BGR2GRAY)
        edges = cv2.dilate(cv2.Canny(gray, 18, 50), np.ones((2, 2), np.uint8))
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if w >= 24 and h >= 18 and w * h < 0.12 * self.w * self.h and cv2.contourArea(c) > 0.6 * w * h:
                out.append((x, y, w, h))
        return out

    def flat_region(self, seed: tuple[int, int], tol: int = 10) -> tuple[Box, float] | None:
        """The flat-coloured area around `seed`: its bounding box and how much of that box it fills."""
        x, y = seed
        if not (0 <= x < self.w and 0 <= y < self.h):
            return None
        mask = np.zeros((self.h + 2, self.w + 2), np.uint8)
        flags = 4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
        area, _, _, rect = cv2.floodFill(self.smooth, mask, (x, y), 0, (tol,) * 3, (tol,) * 3, flags)
        if rect[2] * rect[3] == 0:
            return None
        return tuple(int(v) for v in rect), area / (rect[2] * rect[3])


def _button_sized(t: Box, rect: Box, f: Frame) -> bool:
    x, y, w, h = t
    rx, ry, rw, rh = rect
    return _inside(t, rect, slack=1) and rw * rh <= 0.12 * f.w * f.h and rh <= 4 * h + 30 and rw >= w + 8


def _button_fill_and_state(f: Frame, box: Box) -> tuple[tuple[int, int, int], str]:
    bx, by, bw, bh = box
    y0, y1 = max(0, by + bh // 2 - 2), min(f.h, by + bh // 2 + 2)
    x0, x1 = max(0, bx + 3), min(f.w, bx + 8)
    patch = f.bgr[y0:y1, x0:x1]
    if patch.size == 0:
        patch = f.bgr[max(0, by):min(f.h, by + bh), max(0, bx):min(f.w, bx + bw)]
    face = patch.reshape(-1, 3).mean(0)
    b, g, r = (int(v) for v in face)
    hsv = cv2.cvtColor(np.uint8([[[b, g, r]]]), cv2.COLOR_BGR2HSV)[0, 0]
    if hsv[1] > 120 and hsv[2] > 220:
        state = "primary"
    elif hsv[1] > 120:  # the game dims a used-up primary button rather than greying it
        state = "dim"
    elif hsv[2] > 200:
        state = "secondary"
    else:
        state = "dim"
    return (r, g, b), state


def find_button(f: Frame, t: Element) -> Element | None:
    """The flat shape or closed outline a text line sits on, if it is button-sized."""
    x, y, w, h = t.box
    seeds = [(x - 4, y + h // 2), (x + w + 3, y + h // 2), (x + w // 2, y - 3), (x + w // 2, y + h + 3)]
    best = None
    for s in seeds:
        found = f.flat_region(s)
        if not found:
            continue
        rect, fill = found
        if fill < 0.55 or not _button_sized(t.box, rect, f):
            continue
        if best is None or rect[2] * rect[3] < best[2] * best[3]:
            best = rect
    if best is None:
        fits = [r for r in f.outlines if _button_sized(t.box, r, f) and r[1] + r[3] > y + h + 3 and r[1] < y - 3]
        best = min(fits, key=lambda r: r[2] * r[3], default=None)
    if best is None:
        return None
    fill_rgb, state = _button_fill_and_state(f, best)
    return Element("button", best, t.text, t.score, fill_rgb, state)


def _is_pill_geometry(f: Frame, w: int, h: int, area: float) -> bool:
    return (
        0.15 * f.w <= w <= 0.65 * f.w
        and 0.03 * f.h <= h <= 0.09 * f.h
        and 1.8 <= w / max(1, h) <= 6.0
        and area / max(1, w * h) >= 0.70
    )


def _pill_is_covered(box: Box, existing_boxes: Sequence[Box]) -> bool:
    """Whether `box` is already represented in `existing_boxes`, without letting wide dialog panels mask pills."""
    _, _, pw, ph = box
    for eb in existing_boxes:
        _, _, ew, eh = eb
        if ew > 1.35 * pw or eh > 1.6 * ph:
            if _iou(box, eb) > 0.35:
                return True
        elif _overlap(box, eb) > 0.35:
            return True
    return False


def find_primary_pill_candidates(
    f: Frame,
    existing_boxes: Sequence[Box],
    *,
    limit: int = 4,
) -> list[tuple[Box, tuple[int, int, int]]]:
    """Bright saturated orange-yellow primary button pills missed by full-frame text detection.

    PP-OCRv5 mobile `Det` occasionally drops white text rendered over bright orange gradient pills on
    lossless frames. Detecting uncovered primary pill geometry in HSV (relative to frame size, never
    fixed coordinates) lets callers re-read only those cropped pills.
    """
    if f.w < 32 or f.h < 32:
        return []
    hsv = f.hsv
    orange = (hsv[:, :, 0] >= 5) & (hsv[:, :, 0] <= 25) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 200)
    if not orange.any():
        return []
    mask = cv2.morphologyEx(orange.astype(np.uint8) * 255, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out: list[tuple[Box, tuple[int, int, int]]] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not _is_pill_geometry(f, w, h, cv2.contourArea(c)):
            continue
        roi_hsv = hsv[y:y + h, x:x + w]
        white_ratio = float(((roi_hsv[:, :, 1] < 60) & (roi_hsv[:, :, 2] > 220)).mean())
        if not (0.015 <= white_ratio <= 0.50):
            continue
        box = (int(x), int(y), int(w), int(h))
        if _pill_is_covered(box, existing_boxes):
            continue
        fill_rgb, state = _button_fill_and_state(f, box)
        if state != "primary":
            continue
        out.append((box, fill_rgb))
    out.sort(key=lambda item: (item[0][1], item[0][0]))
    return out[:limit]


def find_dialog_secondary_pill_candidates(
    f: Frame,
    dialog_boxes: Sequence[Box],
    existing_boxes: Sequence[Box],
    *,
    limit: int = 4,
) -> list[tuple[Box, tuple[int, int, int]]]:
    """Uncovered white secondary pill buttons anchored to the bottom band of a detected `dialog` box.

    On lossless frames, PP-OCRv5 `Det` can also drop dark text on white secondary pills straddling a
    modal's bottom edge (for example `× タイトルへ` on `日付変更`). Each pill is separated from the
    white dialog body by its rounded border/shadow and detected purely by relative geometry anchored
    to `dialog.box` (never fixed coordinates).
    """
    if f.w < 32 or f.h < 32 or not dialog_boxes:
        return []
    band_half = max(1, int(0.08 * f.h))
    max_center_offset = 0.05 * f.h
    out: list[tuple[Box, tuple[int, int, int]]] = []
    for dx, dy, dw, dh in dialog_boxes:
        bottom = dy + dh
        y0, y1 = max(0, bottom - band_half), min(f.h, bottom + band_half)
        x0, x1 = max(0, dx), min(f.w, dx + dw)
        if y1 <= y0 or x1 <= x0:
            continue
        band_hsv = f.hsv[y0:y1, x0:x1]
        white = ((band_hsv[:, :, 1] < 40) & (band_hsv[:, :, 2] > 220)).astype(np.uint8) * 255
        contours, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            cx, cy, cw, ch = cv2.boundingRect(c)
            if not _is_pill_geometry(f, cw, ch, cv2.contourArea(c)):
                continue
            box = (int(x0 + cx), int(y0 + cy), int(cw), int(ch))
            if abs((box[1] + box[3] / 2.0) - bottom) > max_center_offset:
                continue
            roi_hsv = band_hsv[cy:cy + ch, cx:cx + cw]
            dark_ratio = float((roi_hsv[:, :, 2] < 180).mean())
            if not (0.015 <= dark_ratio <= 0.50):
                continue
            if _pill_is_covered(box, existing_boxes) or any(_overlap(box, prev) > 0.35 for prev, _ in out):
                continue
            fill_rgb, state = _button_fill_and_state(f, box)
            if state != "secondary":
                continue
            out.append((box, fill_rgb))
    out.sort(key=lambda item: (item[0][1], item[0][0]))
    return out[:limit]


def find_dropped_pill_candidates(
    f: Frame,
    existing_boxes: Sequence[Box],
    *,
    dialog_boxes: Sequence[Box] = (),
    limit: int = 4,
) -> list[tuple[Box, tuple[int, int, int], str]]:
    """Uncovered primary orange pills and dialog-bottom white secondary pills missed by full-frame `Det`."""
    out: list[tuple[Box, tuple[int, int, int], str]] = [
        (box, fill_rgb, "primary")
        for box, fill_rgb in find_primary_pill_candidates(f, existing_boxes, limit=limit)
    ]
    for box, fill_rgb in find_dialog_secondary_pill_candidates(f, dialog_boxes, existing_boxes, limit=limit):
        if any(_overlap(box, prev) > 0.35 for prev, _, _ in out):
            continue
        out.append((box, fill_rgb, "secondary"))
    out.sort(key=lambda item: (item[0][1], item[0][0]))
    return out[:limit]


def read_pill_text(texts: Sequence[Element | Mapping[str, Any]]) -> tuple[str, float] | None:
    """Join OCR text elements read from a single cropped button pill in reading order."""
    kept: list[Element | Mapping[str, Any]] = []
    for t in texts:
        txt = (t.get("text", "") if isinstance(t, Mapping) else t.text).strip()
        score = float(t.get("score", 1.0) if isinstance(t, Mapping) else t.score)
        if txt and score >= Ocr.MIN_SCORE:
            kept.append(t)
    if not kept:
        return None
    ordered = order_reading_rows(kept)
    joined = " ".join((t.get("text", "") if isinstance(t, Mapping) else t.text).strip() for t in ordered)
    score = min(float(t.get("score", 1.0) if isinstance(t, Mapping) else t.score) for t in ordered)
    return joined, round(score, 3)


def find_icon(f: Frame, t: Element) -> Element | None:
    """A round icon directly above a short label (the home screen's side buttons)."""
    x, y, w, h = t.box
    if len(t.text) > 8:
        return None
    cx = x + w // 2
    top = max(0, y - 80)
    crop = f.bgr[top:y, max(0, cx - 45): cx + 45]
    if crop.size == 0:  # a label at the very top or edge: nothing above it
        return None
    roi = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    circles = cv2.HoughCircles(cv2.medianBlur(roi, 5), cv2.HOUGH_GRADIENT, 1.2, 40,
                               param1=80, param2=28, minRadius=18, maxRadius=36)
    if circles is None:
        return None
    ox = max(0, cx - 45)
    c = min(circles[0], key=lambda c: abs(c[0] + ox - cx))
    ccx, ccy, r = int(c[0] + ox), int(c[1] + top), int(c[2])
    if abs(ccx - cx) > 15 or ccy + r < y - 25:
        return None
    x0, y0 = min(x, ccx - r), ccy - r
    x1, y1 = max(x + w, ccx + r), y + h
    return Element("icon", (x0, y0, x1 - x0, y1 - y0), t.text, t.score)


def _cluster(values: list[float], reach: float) -> list[tuple[float, int]]:
    """Runs of nearby values: (mean, count) per run."""
    runs: list[list[float]] = []
    for v in sorted(values):
        if runs and v - runs[-1][-1] <= reach:
            runs[-1].append(v)
        else:
            runs.append([v])
    return [(sum(r) / len(r), len(r)) for r in runs]


def selection_score(bgr: np.ndarray, box: Box, margin: int = 7) -> float:
    """How much of the ring around `box` is the game's orange selection bracket (0..1; selected > 0.04).
    `bgr` is a frame, or any crop holding the box plus `margin`, with the box in that crop's coordinates."""
    x, y, w, h = box
    x0, y0 = max(0, x - margin), max(0, y - margin)
    hsv = cv2.cvtColor(bgr[y0:y + h + margin, x0:x + w + margin], cv2.COLOR_BGR2HSV)
    orange = (hsv[:, :, 0] >= 11) & (hsv[:, :, 0] <= 17) & (hsv[:, :, 1] > 150) & (hsv[:, :, 2] > 200)
    orange[y - y0:y - y0 + h, x - x0:x - x0 + w] = False
    return float(orange.mean()) if orange.size else 0.0


def tile_selected(bgr: np.ndarray, box: Box, margin: int = 7) -> bool:
    return selection_score(bgr, box, margin) > 0.04


def _white(bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return ((hsv[:, :, 2] > 220) & (hsv[:, :, 1] < 40)).astype(np.uint8) * 255


LOCK = _white(cv2.imread(str(Path(__file__).with_name("refs") / "tile" / "lock.png")))


def tile_locked(tile: np.ndarray) -> bool:
    """Whether a tile (its own crop, ~108 px, or any size) shows the game's white lock glyph over dimmed art."""
    h, w = tile.shape[:2]
    side = min(h, w)
    if side < 24:
        return False
    r = int(side * 0.37)  # the middle, where the lock sits (80 px of a 108 px tile)
    centre = _white(tile[max(0, h // 2 - r):h // 2 + r, max(0, w // 2 - r):w // 2 + r])
    if centre.mean() > 0.6 * 255:  # a white card face, not a glyph
        return False
    lock = LOCK if side == 108 else cv2.resize(LOCK, None, fx=side / 108, fy=side / 108, interpolation=cv2.INTER_AREA)
    if centre.shape[0] < lock.shape[0] or centre.shape[1] < lock.shape[1]:
        return False
    _, score, _, _ = cv2.minMaxLoc(cv2.matchTemplate(centre, lock, cv2.TM_CCOEFF_NORMED))
    return score > 0.45


def tile_dimmed(tile: np.ndarray) -> bool:
    """Whether a tile's art is covered: a lock, or a dark overlay such as 強化なし (centre brightness under
    ~155, where plain tiles sit at 170 and up). Some dark art also counts; that only costs a wait."""
    h, w = tile.shape[:2]
    m = min(20, h // 5, w // 5)  # the middle, clear of the frame
    v = cv2.cvtColor(tile[m:h - m, m:w - m], cv2.COLOR_BGR2HSV)[:, :, 2].mean()
    return v < 155 or tile_locked(tile)


def find_selected(bgr: np.ndarray, x: int, size: int, y_range: tuple[int, int]) -> int | None:
    """The top y of the selection bracket's tile in the column at `x` (tile left edge), searching `y_range`:
    a scrolled grid's selected tile, found without needing the grid itself to be detected."""
    best, at = 0.0, None
    for y in range(max(8, y_range[0]), min(bgr.shape[0] - size - 8, y_range[1]), 2):
        if (sc := selection_score(bgr, (x, y, size, size))) > best:
            best, at = sc, y
    if at is None or best <= 0.04:
        return None
    for y in range(at - 2, at + 3):  # refine to the pixel
        if (sc := selection_score(bgr, (x, y, size, size))) > best:
            best, at = sc, y
    return at


def _group(runs: list[tuple[float, int]], reach: float) -> list[list[tuple[float, int]]]:
    groups: list[list[tuple[float, int]]] = []
    for r in sorted(runs):
        if groups and r[0] - groups[-1][-1][0] <= reach:
            groups[-1].append(r)
        else:
            groups.append([r])
    return groups


def find_tiles(f: Frame, cols: list[float] | None = None) -> list[Element]:
    """Square tiles laid out in a grid: P図鑑 cards and items, idols, inventories.

    A tile is a solid square set off from the light background by its frame. One or two tiles in view may
    not look square (a selection bracket merges with it, or it is still bouncing from a tap), so the grid
    is completed: every row with a tile gets a cell in every column, and gaps between evenly spaced
    columns are filled. A lone square, such as a detail panel's big icon, is not a grid and is dropped."""
    hsv = f.hsv
    mask = ((hsv[:, :, 2] < 215) | (hsv[:, :, 1] > 40)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    squares = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if 0.85 < w / h < 1.18 and 0.12 * f.w < w < 0.3 * f.w and cv2.contourArea(c) > 0.85 * w * h:
            squares.append((x, y, w, h))
    if len(squares) < 2:
        return []
    size = float(np.median([b[2] for b in squares]))
    squares = [b for b in squares if abs(b[2] - size) < 0.12 * size]
    col_runs = _cluster([b[0] + b[2] / 2 for b in squares], 0.2 * size) + [(c, 2) for c in cols or []]
    col_runs = [(sum(x for x, _ in g) / len(g), sum(n for _, n in g)) for g in _group(col_runs, 0.2 * size)]
    strong = [x for x, n in col_runs if n >= 2]
    if len(strong) < 2:
        strong = [x for x, _ in col_runs]
    if len(strong) < 2:
        return []
    col_pitch = min(b - a for a, b in zip(strong, strong[1:]))
    on_pitch = lambda x: any(abs((x - c) / col_pitch - round((x - c) / col_pitch)) < 0.15 for c in strong)
    cols = sorted(set(strong) | {x for x, n in col_runs if n == 1 and on_pitch(x)})
    # A row needs two squares. A row of shimmering locked tiles may show only one: that counts when it sits
    # in a known column one pitch from an accepted row (not, say, a detail panel's big icon further up).
    runs = _cluster([b[1] + b[3] / 2 for b in squares], 0.2 * size)
    rows = [y for y, n in runs if n >= 2]
    if not rows:
        return []
    weak = [y for y, n in runs if n == 1 and any(abs(b[1] + b[3] / 2 - y) < 0.2 * size and any(
        abs(b[0] + b[2] / 2 - c) < 0.2 * size for c in cols) for b in squares)]
    while add := [y for y in weak if y not in rows and any(0.8 < abs(y - r) / col_pitch < 1.25 for r in rows)]:
        rows = sorted(rows + add)

    def fill(xs: list[float], pitch: float) -> list[float]:
        out = [xs[0]]
        for v in xs[1:]:
            steps = max(1, round((v - out[-1]) / pitch))
            out += [out[-1] + (v - out[-1]) * i / steps for i in range(1, steps)] + [v]
        return out

    filled = fill(cols, col_pitch)
    row_gaps = [b - a for a, b in zip(rows, rows[1:])]
    rows = fill(rows, min(row_gaps) if row_gaps and min(row_gaps) > 0.8 * size else col_pitch)
    half = size / 2
    seen = [(b[0] + b[2] / 2, b[1] + b[3] / 2) for b in squares]
    tiles = []
    for cy in rows:
        for cx in filled:
            t = Element("tile", (int(cx - half), int(cy - half), int(size), int(size)))
            if tile_selected(f.bgr, t.box):
                t.state = "selected"
            elif not any(abs(cx - x) < size / 4 and abs(cy - y) < size / 4 for x, y in seen):
                t.state = "inferred"  # not seen as a square: selected, mid-bounce, or under an overlay
            tiles.append(t)
    return tiles


def scroll_shift(before: np.ndarray, after: np.ndarray, region: Box, expect: float, slices: int = 6) -> int | None:
    """How many pixels the content in `region` (x, y, w, h) moved up between two frames: 0 if it did not
    move, `expect` (to within 8 px) if that is confirmed, else None (it moved some other amount).

    Only those two shifts are tested, because a grid of look-alike tiles (locked cards) matches a whole row
    off nearly as well as at the true shift: callers should scroll by a non-whole number of rows. Pixel
    equality cannot tell "did not move" either, since some tiles shimmer. Strips of `before` are matched in
    vertical slices that vote, so one changing tile does not decide it."""
    x, y, w, h = region
    g0 = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)[y:y + h, x:x + w]
    g1 = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)[y:y + h, x:x + w]
    strip_h = h // 4

    def test(shift: float, reach: int) -> tuple[float, int]:
        found: list[tuple[float, int]] = []
        for top in (h - strip_h, h // 2 - strip_h // 2, h // 4):
            lo, hi = max(0, int(top - shift - reach)), int(top - shift + reach + 1)
            for i in range(slices):
                x0, x1 = w * i // slices, w * (i + 1) // slices
                strip = g0[top:top + strip_h, x0:x1]
                if hi <= 0 or strip.std() < 3:
                    continue
                r = cv2.matchTemplate(g1[:, x0:x1], strip, cv2.TM_CCOEFF_NORMED)[:, 0]
                if lo < len(r):
                    j = lo + int(np.argmax(r[lo:hi]))
                    found.append((float(r[j]), top - j))
        if len(found) < 3:
            return 0.0, 0
        return float(np.median([sc for sc, _ in found])), int(np.median([d for _, d in found]))

    if test(0, 2)[0] >= 0.7:
        return 0
    score, dy = test(expect, 8)
    return dy if score >= 0.55 else None


def find_badges(f: Frame) -> list[Element]:
    """Small saturated red discs: the notification dots and counters."""
    hsv = f.hsv
    red = (((hsv[..., 0] < 6) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 150) & (hsv[..., 2] > 170)).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(red, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (8 <= w <= 30 and 8 <= h <= 30 and 0.7 < w / h < 1.4):
            continue
        if area < 0.5 * w * h:  # a disc fills ~0.78 of its box; a counter digit cuts into it
            continue
        out.append(Element("badge", (x, y, w, h)))
    return out


def find_dialog(f: Frame, texts: list[Element]) -> Element | None:
    """A wide white panel directly under a saturated header band, spanning most of the width."""
    hsv = f.hsv
    sat = (hsv[..., 1] > 110) & (hsv[..., 2] > 180)
    rows = sat[:, int(f.w * 0.1): int(f.w * 0.6)].mean(1) > 0.7  # the band fades out to the right, and its title cuts into it
    y = 0
    while y < f.h:
        if not rows[y]:
            y += 1
            continue
        y0 = y
        while y < f.h and rows[y]:
            y += 1
        band = y - y0
        if 30 <= band <= 80:
            found = f.flat_region((f.w // 2, min(f.h - 1, y + 12)), tol=6)
            if found:
                (px, py, pw, ph), fill = found
                bright = f.bgr[py + 2: py + 6, f.w // 2].mean() > 225
                if pw > 0.8 * f.w and ph > 60 and bright:
                    title = next((t.text for t in texts if _inside(t.box, (0, y0, f.w, band))), "")
                    return Element("dialog", (px, y0, pw, py + ph - y0), title)
    return None


REFS = Path(__file__).with_name("refs")


class KnownIcons:
    """Icon-only controls OCR cannot name (home, back), found by template match against refs/<name>.png."""

    THRESHOLD = 0.8

    def __init__(self, refs: Path = REFS):
        self.refs = {p.stem: cv2.imread(str(p)) for p in sorted(refs.glob("*.png"))}
        # Matched at half size: a quarter of the work, and these icons stay distinct.
        self.small = {k: cv2.resize(v, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA) for k, v in self.refs.items()}

    def __call__(self, f: Frame) -> list[Element]:
        out = []
        small = f.half
        for name, ref in self.refs.items():
            r = cv2.matchTemplate(small, self.small[name], cv2.TM_CCOEFF_NORMED)
            _, score, _, (x, y) = cv2.minMaxLoc(r)
            if score >= self.THRESHOLD:
                h, w = ref.shape[:2]
                out.append(Element("icon", (x * 2, y * 2, w, h), name, round(float(score), 3)))
        return out


def _nearest(box: Box, cands: list[Element], reach: int) -> Element | None:
    """The element whose box is closest to `box`'s centre, within `reach` pixels."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2

    def gap(e: Element) -> float:
        x, y, w, h = e.box
        return float(np.hypot(max(x - cx, 0, cx - x - w), max(y - cy, 0, cy - y - h)))

    best = min(cands, key=gap, default=None)
    return best if best and gap(best) <= reach else None


SEPARATORS = set("+＋✦◆・|｜/")


def order_reading_rows(elements: Sequence[Any], *, row_tol: float = 0.6) -> list[Any]:
    """Order box-bearing OCR elements left-to-right within each visual row, top-to-bottom across rows."""
    if len(elements) <= 1:
        return list(elements)

    def _box(item: Any) -> tuple[float, float, float, float]:
        return item["box"] if isinstance(item, Mapping) else item.box

    rows: list[tuple[float, float, list[Any]]] = []
    for item in sorted(elements, key=lambda el: (_box(el)[1] + _box(el)[3] / 2.0, _box(el)[0])):
        _, y, _, h = _box(item)
        cy = y + h / 2.0
        hf = float(h)
        if rows and abs(cy - rows[-1][0]) <= row_tol * max(hf, rows[-1][1], 1e-6):
            row_cy, row_h, group = rows[-1]
            group.append(item)
            n = len(group)
            rows[-1] = ((row_cy * (n - 1) + cy) / n, max(row_h, hf), group)
        else:
            rows.append((cy, hf, [item]))
    ordered: list[Any] = []
    for _, _, group in rows:
        ordered.extend(sorted(group, key=lambda el: _box(el)[0]))
    return ordered


def _segments(el: Element, texts: list[Element]) -> list[Element]:
    """One element per group of labels, splitting where labels sit far apart side by side (a segmented
    control such as スキルカード ✦ Pアイテム ✦ Pドリンク); multi-line labels join in row-major reading
    order instead of column-splitting. Separator glyphs between single-row segments are dropped."""
    # Nested button candidates can overlap completely yet enclose different labels.
    # Keep the measured text, never clip or extrapolate a control from those bounds.
    def raw_texts() -> list[Element]:
        return [Element("timer" if TIMER.match(t.text) else "text", t.box, t.text, t.score)
                for t in sorted(texts, key=lambda t: t.box[0]) if t.box[2] > 0 and t.box[3] > 0]

    if not texts or any(t.box[2] <= 0 or t.box[3] <= 0 or not _inside(t.box, el.box) for t in texts):
        return raw_texts()
    texts = order_reading_rows(texts)
    height = max(t.box[3] for t in texts)
    centres_y = [t.box[1] + t.box[3] / 2.0 for t in texts]
    if len(texts) >= 2 and max(centres_y) - min(centres_y) > 0.6 * height:
        el.text = " ".join(t.text for t in texts)
        return [el]
    words = [t for t in texts if not set(t.text.replace(" ", "")) <= SEPARATORS] or texts
    groups = [[words[0]]]
    for a, b in zip(words, words[1:]):
        if b.box[0] - (a.box[0] + a.box[2]) < 0.9 * height:
            groups[-1].append(b)
        else:
            groups.append([b])
    if len(groups) == 1:
        el.text = " ".join(t.text for t in texts)
        return [el]
    x, y, w, h = el.box
    ends = [(g[0].box[0], g[-1].box[0] + g[-1].box[2]) for g in groups]
    edges = [x] + [round((e1 + s2) / 2) for (_, e1), (s2, _) in zip(ends, ends[1:])] + [x + w]
    if any(x1 <= x0 or any(not _inside(t.box, (x0, y, x1-x0, h)) for t in group)
           for group, x0, x1 in zip(groups, edges, edges[1:])):
        return raw_texts()
    return [Element(el.kind, (x0, y, x1 - x0, h), " ".join(t.text for t in g), g[0].score, el.fill, el.state,
                    el.badge) for g, x0, x1 in zip(groups, edges, edges[1:])]


def _glyph_holes(gray: np.ndarray, box: Box) -> list[tuple[int, int, int, int]]:
    """The enclosed light holes of a small dark line glyph, as (x, y, w, h) at 4x scale: a 2x2 grid icon has four
    square ones, a list icon two wide ones. Holes touching the box edge are open, not enclosed."""
    x, y, w, h = box
    c = cv2.resize(gray[y:y + h, x:x + w], None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    white = np.percentile(gray[max(0, y - 4):y + h + 4, max(0, x - 4):x + w + 4], 90)
    light = (c >= white - 45).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(light, connectivity=4)
    H, W = light.shape
    return [(int(sx), int(sy), int(sw), int(sh)) for sx, sy, sw, sh, a in stats[1:]
            if sx > 0 and sy > 0 and sx + sw < W and sy + sh < H and a >= 6]


def _view_mode(holes: list[tuple[int, int, int, int]]) -> str | None:
    """grid for four square holes in two rows and two columns, list for two wide holes one above the other.
    A soft or blurred grid can also enclose the gap where its four squares meet: a fifth hole at the centre."""
    if len(holes) == 5:
        mx = np.mean([x + w / 2 for x, _, w, _ in holes])
        my = np.mean([y + h / 2 for _, y, _, h in holes])
        centre = min(holes, key=lambda b: np.hypot(b[0] + b[2] / 2 - mx, b[1] + b[3] / 2 - my))
        holes = [b for b in holes if b is not centre]
    if len(holes) == 4 and all(0.6 <= w / h <= 1.6 for _, _, w, h in holes):
        cx = sorted(x + w / 2 for x, _, w, _ in holes)
        cy = sorted(y + h / 2 for _, y, _, h in holes)
        size = np.median([max(w, h) for *_, w, h in holes])
        if cx[1] - cx[0] < size / 2 and cx[3] - cx[2] < size / 2 and cx[2] - cx[1] > size / 2 \
                and cy[1] - cy[0] < size / 2 and cy[3] - cy[2] < size / 2 and cy[2] - cy[1] > size / 2:
            return "grid"
    if len(holes) == 2 and all(w / h >= 2.5 for _, _, w, h in holes):
        (ax, ay, aw, ah), (bx, by, bw, bh) = sorted(holes, key=lambda b: b[1])
        if by >= ay + ah and min(ax + aw, bx + bw) - max(ax, bx) > 0.7 * min(aw, bw):
            return "list"
    return None


def find_view_toggle(f: Frame, elements: list[Element]) -> Element | None:
    """The grid/list view toggle of the 所持スキルカード / 所持Pアイテム panel: a white pill just above the right
    end of the panel's スキルカード ✦ Pアイテム tab bar, holding a line glyph OCR reads as 品, 吕, □□ or nothing.
    Anchored on that tab bar in this frame (both tabs side by side), never on fixed coordinates. The glyph shows
    the panel's CURRENT layout: four squares → text "view-grid", two stacked bars → "view-list"."""
    tabs = [e for e in elements if e.kind in ("button", "text") and e.text and e.box[1] > f.h / 2]
    item = next((e for e in tabs if "Pアイテム" in e.text.replace(" ", "")), None)
    if item is None:
        return None
    tx, ty, tw, th = item.box
    if not any("スキルカード" in e.text and e.box[0] + e.box[2] <= tx + th // 2
               and abs((e.box[1] + e.box[3] / 2) - (ty + th / 2)) < th / 2 for e in tabs):
        return None
    x0, x1 = tx + tw // 2, min(f.w, tx + tw + th // 2)
    y0, y1 = max(0, ty - 3 * th), ty
    gray = cv2.cvtColor(f.bgr, cv2.COLOR_BGR2GRAY)
    band = gray[y0:y1, x0:x1]
    if band.size == 0:
        return None
    paper = float(np.percentile(band, 99))  # the pill's white, whatever the frame's brightness
    white = band > paper - 30
    blobs = cv2.dilate((band < paper - 60).astype(np.uint8), np.ones((5, 5), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(blobs)
    best = None
    for bx, by, bw, bh, _ in stats[1:].tolist():
        if not (0.15 * th <= bw <= 0.6 * th and 0.15 * th <= bh <= 0.6 * th and 0.6 <= bw / bh <= 1.6):
            continue
        px, py = int(0.6 * bw), int(0.4 * bh)
        rx, ry = max(0, bx - px), max(0, by - py)
        around = white[ry:by + bh + py, rx:bx + bw + px].copy().astype(float)
        around[by - ry:by - ry + bh, bx - rx:bx - rx + bw] = np.nan  # the margin only, not the glyph itself
        ring = float(np.nanmean(around))
        if ring < 0.85:  # the glyph sits on the white pill, not on card art
            continue
        mode = _view_mode(_glyph_holes(gray, (x0 + bx, y0 + by, bw, bh)))
        if mode and (best is None or ring > best[0]):
            best = (ring, mode, x0 + bx, y0 + by, bw, bh)
    if best is None:
        return None
    ring, mode, gx, gy, gw, gh = best
    # Report the pill around the glyph (about 3 glyphs wide, 1.7 tall), so a tap lands on the control.
    px, py = int(round(1.1 * gw)), int(round(0.35 * gh))
    x, y = max(0, gx - px), max(0, gy - py)
    return Element("icon", (x, y, min(f.w, gx + gw + px) - x, min(f.h, gy + gh + py) - y), f"view-{mode}",
                   round(ring, 3))


class Recogniser:
    def __init__(
        self,
        cache: OrderedDict[bytes, tuple[str, float]] | None = None,
        cache_lock: threading.Lock | None = None,
    ):
        self.ocr = Ocr(cache=cache, cache_lock=cache_lock)
        self.icons = KnownIcons()

    def __call__(self, bgr: np.ndarray) -> list[Element]:
        f = Frame(bgr)
        texts = self.ocr(bgr)
        out: list[Element] = []
        used: set[int] = set()
        labels: dict[int, list[Element]] = {}  # the texts each found element was built from
        for i, t in enumerate(texts):
            el = find_button(f, t) or find_icon(f, t)
            if el is None:
                continue
            used.add(i)
            same = next((o for o in out if o.kind == el.kind and _overlap(el.box, o.box) > 0.8), None)
            if same:
                labels[id(same)].append(t)
                continue
            out.append(el)
            labels[id(el)] = [t]
        unwrapped: list[Element] = []
        for el in out:
            ts = labels[id(el)]
            # Wide 1-3 line list rows (所持スキルカード / 所持Pアイテム) have a white panel outline around the
            # card/item thumbnail on the left and stacked title/effect text on the right; `_button_sized`
            # captures them as `button`s and `_segments` merges all rows into one x≈15 line. Unwrap those
            # containers so their constituent lines stay individual `text` elements at their true x columns.
            if (
                el.kind == "button"
                and el.box[0] <= 0.06 * f.w
                and el.box[2] >= 0.62 * f.w
                and el.box[3] >= 70
                and len(ts) >= 2
                and min(t.box[0] for t in ts) - el.box[0] >= 0.18 * f.w
                and max(t.box[1] + t.box[3] for t in ts) - min(t.box[1] for t in ts) >= max(t.box[3] for t in ts) * 1.8
            ):
                for t in ts:
                    t.kind = "timer" if TIMER.match(t.text) else "text"
                    unwrapped.append(t)
            else:
                unwrapped.extend(_segments(el, ts))
        out = unwrapped
        for i, t in enumerate(texts):
            if i not in used:
                t.kind = "timer" if TIMER.match(t.text) else "text"
                out.append(t)
        icons = self.icons(f)
        if toggle := find_view_toggle(f, out):
            icons.append(toggle)
        for icon in icons:
            # A known icon is surer than OCR's reading of it; drop element boxes of about its size there.
            size = icon.box[2] * icon.box[3]
            out = [o for o in out if not (_overlap(icon.box, o.box) > 0.5 and o.box[2] * o.box[3] < 3 * size)]
            out.append(icon)
        badges = find_badges(f)
        for b in badges:
            owner = _nearest(b.box, [o for o in out if o.kind in ("button", "icon", "text")], 30)
            if owner:
                owner.badge = True
        out.extend(badges)
        tiles = find_tiles(f)
        out = [o for o in out if not any(_inside(o.box, t.box) for t in tiles) or o.kind in ("text", "timer")]
        out.extend(tiles)
        if d := find_dialog(f, texts):
            out.insert(0, d)
        dialog_boxes = [d.box] if d is not None else []
        covered_boxes = [e.box for e in out if e.kind in ("button", "text", "icon", "tile")]
        for box, fill_rgb, state in find_dropped_pill_candidates(f, covered_boxes, dialog_boxes=dialog_boxes):
            px, py, pw, ph = box
            parsed = read_pill_text(self.ocr(bgr[py:py + ph, px:px + pw]))
            if parsed is not None:
                text, score = parsed
                out.append(Element("button", box, text, score, fill_rgb, state))
        return out


def draw(bgr: np.ndarray, elements: list[Element]) -> np.ndarray:
    """The frame with every element boxed, for checking the recogniser by eye."""
    colours = {"button": (255, 140, 0), "icon": (0, 200, 0), "badge": (0, 0, 255), "dialog": (255, 0, 255),
               "timer": (0, 200, 255), "text": (160, 160, 160)}
    img = bgr.copy()
    for e in elements:
        x, y, w, h = e.box
        c = colours[e.kind]
        cv2.rectangle(img, (x, y), (x + w, y + h), c, 2 if e.kind != "text" else 1)
        if e.kind in ("button", "icon") and (e.state or e.badge):
            tag = e.state[:3] + ("*" if e.badge else "")
            cv2.putText(img, tag, (x + 2, y + h - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.4, c, 1, cv2.LINE_AA)
    return img
