"""Where P図鑑 icons (skill card, P item, P drink) are on any screen: a small YOLO model run with OpenVINO.

The model is trained on synthetic frames from tools/detector/synth.py (see docs/architecture.md, Icon
detector) and lives outside git, in data/models/icons/ (`model.xml`, `model.bin` from an Ultralytics
OpenVINO export). Without it, `Detector()` is falsy and finds nothing. The catalogue names what it finds.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import cv2
import numpy as np

from gk.config import CONFIG

log = logging.getLogger("gk.detector")

MODEL = CONFIG.data / "models" / "icons" / "model.xml"
CACHE_DIR = CONFIG.data / "cache" / "openvino"
CLASSES = ("card", "item", "drink")


def _select_device(available_devices: list[str] | tuple[str, ...], override: str | None = None) -> str:
    raw = override if override is not None else os.environ.get("GK_DETECTOR_DEVICE", "")
    dev = raw.strip().upper()
    if dev:
        return dev
    if any(d == "GPU" or d.startswith("GPU.") for d in available_devices):
        return "GPU"
    return "CPU"


class Detector:
    def __init__(
        self,
        path: Path = MODEL,
        conf: float = 0.5,
        iou: float = 0.5,
        *,
        device: str | None = None,
        cache_dir: Path | None = None,
    ):
        self.path = Path(path)
        self.conf, self.iou = conf, iou
        self.model = None
        self.device = "CPU"
        self.cache_dir: Path | None = None
        self._core = None
        if not self.path.exists():
            log.info("no icon model at %s", self.path)
            return
        import openvino as ov

        core = ov.Core()
        self._core = core
        cdir = CACHE_DIR if cache_dir is None else Path(cache_dir)
        try:
            cdir.mkdir(parents=True, exist_ok=True)
            core.set_property({"CACHE_DIR": str(cdir)})
            self.cache_dir = cdir
        except Exception as e:
            log.warning("icon model cache dir %s unavailable: %s", cdir, e)

        target = _select_device(core.available_devices, device)
        self.model, self.device = self._compile(core, self.path, target)
        _, _, self.h, self.w = (int(d) for d in self.model.inputs[0].shape)  # a portrait export fits frames best
        log.info("icon model %s on %s (cache=%s), input %dx%d", self.path, self.device, self.cache_dir, self.w, self.h)

    @staticmethod
    def _compile(core, path: Path, target: str):
        if target != "CPU":
            try:
                return core.compile_model(path, target), target
            except Exception as e:
                log.warning("icon model compile on %s failed (%s); falling back to CPU", target, e)
        return core.compile_model(path, "CPU"), "CPU"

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
        try:
            out = self.model(x)[self.model.outputs[0]][0]  # (4 + classes, anchors): cx, cy, w, h, scores
        except Exception as e:
            if self.device == "CPU" or self._core is None:
                raise
            log.warning("icon model inference on %s failed (%s); falling back to CPU", self.device, e)
            self.model = self._core.compile_model(self.path, "CPU")
            self.device = "CPU"
            out = self.model(x)[self.model.outputs[0]][0]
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
