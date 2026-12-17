"""Ocr's text cache: a frame whose new lines fill the cache must still read its own cached lines.

Runs without the OCR models: a stub engine finds fixed boxes and "recognises" a crop as its mean colour.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import vision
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


def test_empty_detection_resets_last_misses():
    ocr = make_ocr(2, cache_size=10)
    ocr(frame([10, 20]))
    assert ocr.last_misses == 2
    ocr.engine = SimpleNamespace(_load_det_model=lambda: (lambda bgr: SimpleNamespace(boxes=None)))
    assert ocr(frame([10, 20])) == []
    assert ocr.last_misses == 0


def test_shared_cache_is_thread_safe_and_unlocked_during_rec():
    shared: OrderedDict[bytes, tuple[str, float]] = OrderedDict()
    lock = threading.Lock()
    lock_held_in_rec = []
    barrier = threading.Barrier(2)

    class ConcurrentStubEngine(StubEngine):
        def _load_rec_model(self):
            def rec(inp):
                # Model execution must NOT hold cache_lock; both workers reach the barrier concurrently.
                lock_held_in_rec.append(lock.locked())
                barrier.wait(timeout=2.0)
                time.sleep(0.01)
                return SimpleNamespace(txts=[f"t{int(c.mean())}" for c in inp.img], scores=[0.9] * len(inp.img))
            return rec

    def make_shared(n):
        ocr = Ocr.__new__(Ocr)
        ocr.engine = ConcurrentStubEngine([box(0, 12 * i) for i in range(n)])
        ocr.cache, ocr.cache_lock, ocr.last_misses, ocr.CACHE_SIZE = shared, lock, 0, 100
        return ocr

    w1, w2 = make_shared(3), make_shared(3)

    def run(ocr, vals):
        out = [e.text for e in ocr(frame(vals))]
        return out, ocr.last_misses

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(run, w1, [11, 22, 33])
        f2 = ex.submit(run, w2, [44, 55, 66])
        res1, res2 = f1.result(), f2.result()

    assert res1 == (["t11", "t22", "t33"], 3)
    assert res2 == (["t44", "t55", "t66"], 3)
    assert lock_held_in_rec == [False, False]
    # Now worker 1 reads worker 2's crops with 0 misses from the shared cache.
    assert [e.text for e in w1(frame([44, 55, 66]))] == ["t44", "t55", "t66"]
    assert w1.last_misses == 0


def test_gk_ocr_threads_validation_and_engine_params(monkeypatch):
    import rapidocr

    captured = []

    class FakeRapidOCR:
        def __init__(self, params=None):
            captured.append(dict(params or {}))

    monkeypatch.setattr(rapidocr, "RapidOCR", FakeRapidOCR)

    monkeypatch.setenv("GK_OCR_ENGINE", "onnxruntime")
    monkeypatch.setenv("GK_OCR_THREADS", "2")
    Ocr()
    assert captured[-1]["EngineConfig.onnxruntime.intra_op_num_threads"] == 2
    assert captured[-1]["EngineConfig.onnxruntime.inter_op_num_threads"] == 1

    monkeypatch.setenv("GK_OCR_ENGINE", "openvino")
    monkeypatch.setenv("GK_OCR_THREADS", "3")
    Ocr()
    assert captured[-1]["EngineConfig.openvino.inference_num_threads"] == 3

    monkeypatch.delenv("GK_OCR_THREADS", raising=False)
    Ocr()
    assert "EngineConfig.openvino.inference_num_threads" not in captured[-1]

    for bad in ("0", "-2", "abc", "1.5"):
        monkeypatch.setenv("GK_OCR_THREADS", bad)
        with pytest.raises(ValueError, match="GK_OCR_THREADS"):
            Ocr()
