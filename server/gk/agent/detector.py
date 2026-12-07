"""Where P図鑑 icons (skill card, P item, P drink) are on any screen: a small YOLO model run with OpenVINO.

The model is trained on synthetic frames from tools/detector/synth.py (see docs/architecture.md, Icon
detector) and lives outside git, in data/models/icons/ (`model.xml`, `model.bin` from an Ultralytics
OpenVINO export). Without it, `Detector()` is falsy and finds nothing. The catalogue names what it finds.
"""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

from gk.config import CONFIG

log = logging.getLogger("gk.detector")

MODEL = CONFIG.data / "models" / "icons" / "model.xml"
CLASSES = ("card", "item", "drink")


class Detector:
    def __init__(self, path: Path = MODEL, conf: float = 0.5, iou: float = 0.5):
        self.conf, self.iou = conf, iou
        self.model = None
        if not path.exists():
            log.info("no icon model at %s", path)
            return
        import openvino as ov

        core = ov.Core()
        self.model = core.compile_model(core.read_model(path), "CPU")
        _, _, self.h, self.w = (int(d) for d in self.model.inputs[0].shape)  # a portrait export fits frames best
        log.info("icon model %s, input %dx%d", path, self.w, self.h)

    def __bool__(self) -> bool:
        return self.model is not None

    def __call__(self, bgr: np.ndarray) -> list[tuple[str, tuple[int, int, int, int], float]]:
        """(class, (x, y, w, h) in frame pixels, confidence) for each icon found."""
        if self.model is None:
            return []
        h, w = bgr.shape[:2]
        scale = min(self.h / h, self.w / w)
        nh, nw = round(h * scale), round(w * scale)
        canvas = np.full((self.h, self.w, 3), 114, np.uint8)
        top, left = (self.h - nh) // 2, (self.w - nw) // 2
        canvas[top:top + nh, left:left + nw] = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        x = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.model(x)[self.model.outputs[0]][0]  # (4 + classes, anchors): cx, cy, w, h, scores
        scores = out[4:]
        cls = scores.argmax(0)
        conf = scores.max(0)
        keep = conf >= self.conf
        if not keep.any():
            return []
        cx, cy, bw, bh = out[:4, keep]
        boxes = np.stack([(cx - bw / 2 - left) / scale, (cy - bh / 2 - top) / scale, bw / scale, bh / scale], 1)
        conf, cls = conf[keep], cls[keep]
        picked = cv2.dnn.NMSBoxes(boxes.tolist(), conf.tolist(), self.conf, self.iou)
        found = []
        for i in np.array(picked).reshape(-1):
            x0, y0, bw_, bh_ = boxes[i]
            x0, y0 = max(0, int(round(x0))), max(0, int(round(y0)))
            found.append((CLASSES[int(cls[i])], (x0, y0, int(round(min(bw_, w - x0))), int(round(min(bh_, h - y0)))),
                          float(conf[i])))
        return found
