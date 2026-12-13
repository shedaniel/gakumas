"""Best-effort local recording for a guarded Produce. No transport, retries or game input."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
import unicodedata

import cv2

log = logging.getLogger(__name__)
LOG_CAP = 24 * 1024 * 1024
IMAGE_CAP = 1024 * 1024
SCENES = 128
ENDING = 16
HUD = 64
SENSITIVE = re.compile(
    r"パスワード|認証|連携コード|ログイン(?!ボーナス)|メール|アカウント|プロデューサーID|ユーザーID|"
    r"電話番号|生年月日|DMM|password|sign.?in|login|e.?mail|token|https?://|@|[0-9]{9,}", re.I)
GAME = re.compile(
    r"プロデュース|スキルカード|レッスン|試験|Pアイテム|カスタマイズ|審査基準|メモリー|"
    r"体力|再挑戦|ドリンク|特別指導|初星|アイドル|ミッション|プレゼント|獲得P|授業|週目|活動支給")


def _allowed(elements):
    text = unicodedata.normalize("NFKC", " ".join(str(e.get("text", "")) for e in elements))
    # An authentication label can be split across OCR boxes. Keep numeric
    # separators so ordinary adjacent stat totals do not look like a user ID.
    text = re.sub(r"(?<![0-9])\s+|\s+(?![0-9])", "", text)
    return (bool(GAME.search(text)) and not SENSITIVE.search(text)
            and not any(e.get("kind") in ("input", "password", "textbox") for e in elements))


def _image(path, frame):
    if frame is None or frame.ndim != 3 or frame.shape[2] != 3 or frame.nbytes > 4 * IMAGE_CAP:
        return None
    ok, png = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok or png.nbytes > IMAGE_CAP:
        return None
    with path.open("xb") as f:
        f.write(png)
    return {"file": path.name, "sha256": hashlib.sha256(png).hexdigest()}


def perception_image(data, request, scene, frame):
    """Use only the OCR source array. Never fetch a replacement or publish its pixels."""
    try:
        if not isinstance(request, dict) or not _allowed(scene["elements"]):
            return None
        name, slot = request["run_id"], request["slot"]
        if (not isinstance(name, str) or not re.fullmatch(r"[\w-]+", name)
                or type(slot) is not int or not 0 <= slot < SCENES + ENDING):
            return None
        folder = Path(data) / "produce/evidence" / name
        if folder.is_symlink() or (folder / ".active").read_text() != request["session"]:
            return None
        result = _image(folder / f"scene-{slot:03}.png", frame)
        if result:
            return dict(result, ts=scene["ts"], run_id=name)
    except Exception:
        log.debug("Produce image unavailable", exc_info=True)
    return None


class Recorder:
    """One immutable directory per run. Metadata and PNGs have independent ceilings."""

    @classmethod
    def start(cls, data, state):
        if state.dry_run or os.getenv("GK_PRODUCE_EVIDENCE", "1") == "0":
            return None
        try:
            return cls(data, state)
        except Exception:
            log.warning("Produce evidence unavailable", exc_info=True)
            return None

    def __init__(self, data, state):
        self.state = state
        self.run_id = state.run_id
        if not re.fullmatch(r"[\w-]+", self.run_id):
            raise ValueError("invalid recording ID")
        self.base = Path(data) / "produce"
        self.folder = self.base / "evidence" / self.run_id
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=False)
        self.session = secrets.token_hex(16)
        (self.folder / ".active").write_text(self.session)
        self.stream = (self.folder / "events.jsonl").open("xb", buffering=0)
        self.seq = self.size = self.dropped = self.n_hud = 0
        self.requests = Counter()
        self.omitted = Counter()
        self.pending = threading.BoundedSemaphore(2)
        self.encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="produce-png")
        self.lock = threading.Lock()
        self._emit("start", run_id=self.run_id, version=1)

    def _emit(self, event, **fields):
        with self.lock:
            try:
                if self.size >= LOG_CAP and event != "end":
                    self.dropped += 1
                    return
                row = dict(seq=self.seq+1, event=event, ts=time.time(), **fields)
                line = (json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))+"\n").encode()
                if len(line) > 128 * 1024 or self.size + len(line) > LOG_CAP and event != "end":
                    self.dropped += 1
                    return
                if self.stream.write(line) != len(line):
                    raise OSError("short evidence write")
                self.seq += 1
                self.size += len(line)
            except Exception:
                self.dropped += 1

    def _allowance(self, budget):
        # Unused slots carry forward. Early battles cannot exhaust later weeks.
        total = max(1, self.state.total_weeks)
        return math.ceil(budget * min(total, max(1, self.state.week)) / total)

    def request(self):
        # A long animation must not consume the slots for the exit receipt.
        phase = ("exit" if self.state.status == "done" else
                 "summary" if self.state.memory_generated else
                 "result" if self.state.post_produce or self.state.final_score else "campaign")
        start, count = {"campaign": (0, self._allowance(SCENES)), "result": (SCENES, ENDING - 8),
                        "summary": (SCENES + ENDING - 8, 6), "exit": (SCENES + ENDING - 2, 2)}[phase]
        slot = self.requests[phase]
        if slot >= count:
            return None
        self.requests[phase] += 1
        return dict(run_id=self.run_id, session=self.session, slot=start + slot)

    def scene(self, view, raw):
        try:
            elements = [dict(kind=e.kind, text=e.text, box=list(e.box), state=e.state, badge=e.badge,
                             **{"class": e.tile_class}) for e in view.elements]
            if not _allowed(elements):
                self.omitted["private_or_unclassified"] += 1
                self._emit("omitted_scene", observed_at=view.ts)
                return
            image = raw.get("produce_frame") or {}
            if (image.get("ts") != view.ts or raw.get("ts") != view.ts or image.get("run_id") != self.run_id
                    or not re.fullmatch(r"scene-\d{3}\.png", image.get("file", ""))
                    or not re.fullmatch("[a-f0-9]{64}", image.get("sha256", ""))):
                image = None
                self.omitted["scene_image"] += 1
            self._emit("scene", scene={"ts": view.ts, "elements": elements}, image=(
                {"file":image["file"], "sha256":image["sha256"]} if image else None),
                step=len(self.state.history)+1, week=self.state.week)
        except Exception:
            self.dropped += 1

    def sent(self, kind, sent_at):
        if kind in ("tap", "poke", "drag", "wheel", "move"):
            self._emit("input", kind=kind, sent_at=sent_at, step=len(self.state.history)+1)

    def trace(self, name, row):
        try:
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".jsonl"):
                self.omitted["trace"] += 1
                return
            self._emit("trace", file=name, turn=row.get("turn"), trace_ts=row.get("t"))
        except Exception:
            self.dropped += 1

    def hud(self, hud, frame, captured):
        try:
            values = {k: hud[k] for k in ("turns_left", "hp", "score", "genki", "select", "skip", "type")
                      if type(hud.get(k)) in (int, float, bool, str)}
            values["hand"] = [str(c[0]) for c in hud.get("hand") or []]
            if SENSITIVE.search(str(values)):
                self.omitted["private_hud"] += 1
                return
            self._emit("hud", captured=captured, hud=values, week=self.state.week)
            if (self.n_hud >= self._allowance(HUD) or frame is None or frame.nbytes > 4 * IMAGE_CAP
                    or not self.pending.acquire(blocking=False)):
                self.omitted["hud_image"] += 1
                return
            self.n_hud += 1
            try:
                self.encoder.submit(self._save_hud, self.n_hud, frame.copy(), captured)
            except Exception:
                self.pending.release()
                raise
        except Exception:
            self.dropped += 1

    def _save_hud(self, index, frame, captured):
        try:
            image = _image(self.folder / f"hud-{index:03}.png", frame)
            self._emit("hud_image", captured=captured, image=image)
        except Exception:
            self._emit("hud_image", captured=captured, image=None)
        finally:
            self.pending.release()

    def close(self):
        try:
            (self.folder / ".active").unlink(missing_ok=True)
            self.encoder.shutdown()
            path = self.base / "runs" / f"{self.run_id}.json"
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            self._emit("end", run_id=self.run_id, status=self.state.status if digest else "prelog",
                       run_sha256=digest, dropped=self.dropped, omitted=dict(self.omitted))
        except Exception:
            log.warning("Produce evidence incomplete", exc_info=True)
        finally:
            try:
                self.stream.close()
            except OSError:
                log.warning("Produce evidence close failed")
