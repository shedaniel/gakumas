"""Ocr's text cache: a frame whose new lines fill the cache must still read its own cached lines.

Runs without the OCR models: a stub engine finds fixed boxes and "recognises" a crop as its mean colour.
"""
from collections import OrderedDict
from types import SimpleNamespace

import numpy as np

from gk.agent.vision import Ocr


class StubEngine:
    def __init__(self, boxes):
        self.boxes = boxes

    def _load_det_model(self):
        return lambda bgr: SimpleNamespace(boxes=self.boxes)

    def crop_text_regions(self, bgr, boxes):
        return [bgr[int(b[0, 1]):int(b[2, 1]), int(b[0, 0]):int(b[2, 0])] for b in boxes]

    def _load_rec_model(self):
        def rec(inp):
            return SimpleNamespace(txts=[f"t{int(c.mean())}" for c in inp.img], scores=[0.9] * len(inp.img))
        return rec


def box(x, y, w=20, h=10):
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.float32)


def make_ocr(n, cache_size):
    ocr = Ocr.__new__(Ocr)
    ocr.engine = StubEngine([box(0, 12 * i) for i in range(n)])
    ocr.cache, ocr.last_misses, ocr.CACHE_SIZE = OrderedDict(), 0, cache_size
    return ocr


def frame(values):
    img = np.zeros((12 * len(values), 20, 3), np.uint8)
    for i, v in enumerate(values):
        img[12 * i:12 * i + 10] = v
    return img


def test_full_cache_does_not_evict_the_frames_own_hits():
    ocr = make_ocr(6, cache_size=6)
    ocr(frame([40, 50, 60, 10, 20, 30]))  # fills the cache; 40, 50, 60 are the oldest entries
    # Bottom three lines are hits (and the oldest entries); the top three are new and push the cache over.
    texts = [e.text for e in ocr(frame([70, 80, 90, 40, 50, 60]))]
    assert texts == ["t70", "t80", "t90", "t40", "t50", "t60"]
    assert ocr.last_misses == 3
    assert len(ocr.cache) == 6


def test_cached_lines_skip_recognition():
    ocr = make_ocr(3, cache_size=100)
    ocr(frame([10, 20, 30]))
    assert [e.text for e in ocr(frame([10, 20, 30]))] == ["t10", "t20", "t30"]
    assert ocr.last_misses == 0
