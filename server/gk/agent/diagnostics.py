"""Atomic offline Produce pause replays, separate from the evidence archive."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from . import produce_evidence as evidence

MAX_PER_RUN = 12
MAX_TOTAL = 96


def _trim(folders, limit):
    for folder in sorted(folders, key=lambda p: p.stat().st_mtime_ns, reverse=True)[limit:]:
        shutil.rmtree(folder)


def _source(data_dir, run_id, view, frame):
    if isinstance(frame, dict):
        # The perception ring can wrap before the bundle is written.
        if not evidence.scene_image(dict(ts=view.ts, produce_frame=frame), view, run_id):
            return None
        try:
            raw = (data_dir / "produce/evidence" / run_id / frame["file"]).read_bytes()
        except FileNotFoundError:
            return None
        if hashlib.sha256(raw).hexdigest() != frame["sha256"]:
            return None
        return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    return frame


def write_bundle(data_dir: Path, state, *, why, rung, views: Sequence[Any],
                 frames: Sequence[Any], report: Mapping) -> Path | None:
    """Publish only complete bundles. No new screenshots or account state."""
    try:
        if (not views or len(frames) > len(views) or not re.fullmatch(r"[\w-]+", state.run_id)
                or not re.fullmatch(r"[\w-]+", why.screen)):
            return None
        scenes = []
        for view in views:
            if evidence.has_sensitive(view.elements) or any(
                e.kind in {"input", "password", "textbox"} for e in view.elements
            ):
                return None
            elements = []
            for el in view.elements:
                row = asdict(el)
                row["class"] = row.pop("tile_class")
                elements.append(evidence._safe(row))
            scenes.append(dict(ts=view.ts, size=view.size, elements=elements))
        root = data_dir / "produce/diagnostics"
        folder = root / state.run_id
        if folder.is_symlink() or root.is_symlink():
            return None
        folder.mkdir(parents=True, exist_ok=True)
        seq = 1 + max((int(p.name.split("-")[0]) for p in folder.glob("[0-9]*-*-r?")), default=0)
        dest = folder / f"{seq:04}-{why.screen}-r{int(rung)}"
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staging = Path(tmp)
            images = []
            for n, frame in enumerate(frames):
                if frame is None:
                    continue
                source = _source(data_dir, state.run_id, views[n], frame)
                if source is None:
                    continue
                name = f"frame-{n}.png"
                if not cv2.imwrite(str(staging / name), source):
                    return None
                images.append(name)
            payload = dict(why=evidence._safe(asdict(why)), rung=int(rung), views=scenes,
                           frames=images, report=evidence._safe(dict(report)))
            (staging / "bundle.json").write_text(
                json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            staging.rename(dest)
        _trim(folder.glob("[0-9]*-*-r?"), MAX_PER_RUN)
        _trim(root.glob("*/[0-9]*-*-r?"), MAX_TOTAL)
        return dest
    except Exception:
        return None
