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
import subprocess
import threading
import time
import unicodedata
import weakref

import cv2

log = logging.getLogger(__name__)
LOG_CAP = 24 * 1024 * 1024
IMAGE_CAP = 1024 * 1024
SCENES = 128
ENDING = 16
HUD = 64
FULL_IMAGES = 3800  # separate ceilings for perception and battle images
FULL_LOG_CAP = 512 * 1024 * 1024
FULL_IMAGE_CAP = 2 * 1024 * 1024
JPEG_QUALITY = 95


def mode():
    return {"0": "off", "full": "full"}.get(os.getenv("GK_PRODUCE_EVIDENCE"), "sampled")


def image_format(*, full=False):
    """Select evidence image format via `GK_PRODUCE_EVIDENCE_FORMAT` (`auto|jpeg|png`).

    `auto` uses JPEG q=95 for sampled mode (fits well within perception's timeout) and
    lossless PNG-c0 for full mode (preserving exact pixel receipts for offline audits).
    """
    raw = (os.getenv("GK_PRODUCE_EVIDENCE_FORMAT") or "auto").strip().lower()
    if raw in ("jpeg", "jpg"):
        return "jpeg"
    if raw == "png":
        return "png"
    return "png" if full else "jpeg"


def _safe(value):
    """Only serialize plain data. Never follow object references or save account fields."""
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()
                if not SENSITIVE.search(str(k)) and str(k) not in {"password", "path", "error", "raw", "dialog_text"}}
    if isinstance(value, (tuple, list)):
        return [_safe(v) for v in value]
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value)
        return None if SENSITIVE.search("".join(text.split())) else value
    return value if type(value) in (int, float, bool) else None


def _extra(method):
    """An optional diagnostic must never change an action or its outcome."""
    def record(self, *args, **kwargs):
        if self.full:
            try:
                method(self, *args, **kwargs)
            except Exception:
                self.dropped += 1
    return record


SENSITIVE = re.compile(
    r"パスワード|認証|連携コード|ログイン(?!ボーナス)|メール|アカウント|プロデューサーID|ユーザーID|"
    r"電話番号|生年月日|DMM|password|sign.?in|login|e.?mail|token|https?://|@|[0-9]{9,}", re.I)
GAME = re.compile(
    r"プロデュース|スキルカード|レッスン|試験|Pアイテム|カスタマイズ|審査基準|メモリー|"
    r"体力|再挑戦|ドリンク|特別指導|初星|アイドル|ミッション|プレゼント|獲得P|授業|週目|活動支給")


def _element_fields(el) -> tuple[str, str, tuple | list | None]:
    if isinstance(el, dict):
        return str(el.get("kind") or ""), str(el.get("text") or ""), el.get("box")
    return str(getattr(el, "kind", "") or ""), str(getattr(el, "text", "") or ""), getattr(el, "box", None)


def has_sensitive(elements) -> bool:
    """True when `elements` contain sensitive auth/PII text, while ignoring adjacent 5-digit exam
    rival scores (`21808` + `14951` fused into one top scoreboard box) on verified battle HUDs."""
    items = [_element_fields(el) for el in elements]
    norm_texts = [unicodedata.normalize("NFKC", txt) for _, txt, _ in items]
    compact = re.sub(r"(?<![0-9])\s+|\s+(?![0-9])", "", " ".join(t for t in norm_texts if t))
    if not SENSITIVE.search(compact):
        return False
    # Adjacent 5-6 digit player/rival scores in the top exam scoreboard strip (anchored to the
    # rank badges above SKIP) can fuse into one long digit string (`698802180814951`, `630415939`).
    # Only exempt pure-digit scoreboard rows aligned with detected rank badges on battle HUDs.
    skip_ys = [
        float(box[1]) for kind, txt, box in items
        if kind == "button" and "SKIP" in txt.upper() and box is not None and len(box) >= 4
    ]
    has_skip = any(kind == "button" and "SKIP" in txt.upper() for kind, txt, _ in items)
    has_battle = bool(has_skip and re.search(r"残り[夕タ]|ビジュアル|ダンス|ボーカル", compact)
                      and re.search(r"(?:1st|3rd|4th|6th)", compact))
    if not has_battle:
        return True
    rank_ys = [
        float(box[1]) for (_, _, box), ntxt in zip(items, norm_texts)
        if box is not None and len(box) >= 4 and re.search(r"(?:1st|2nd|3rd|4th|5th|6th)", ntxt)
    ]
    if not rank_ys or not skip_ys:
        return True
    skip_top = min(skip_ys)
    kept = [
        ntxt for (_, _, box), ntxt in zip(items, norm_texts)
        if ntxt and not (box is not None and len(box) >= 4
                         and float(box[1]) < skip_top and float(box[3]) <= 0.06
                         and any(abs(float(box[1]) - ry) <= 0.08 for ry in rank_ys)
                         and re.fullmatch(r"[0-9]{9,}", ntxt.strip()))
    ]
    cleaned = re.sub(r"(?<![0-9])\s+|\s+(?![0-9])", "", " ".join(kept))
    return bool(SENSITIVE.search(cleaned))


def _allowed(elements, *, full=False):
    text = unicodedata.normalize("NFKC", " ".join(str(e.get("text", "")) for e in elements))
    # An authentication label can be split across OCR boxes. Keep numeric
    # separators so ordinary adjacent stat totals do not look like a user ID.
    text = re.sub(r"(?<![0-9])\s+|\s+(?![0-9])", "", text)
    battle = full and "SKIP" in text and re.search(r"残り[夕タ]|ビジュアル|ダンス|ボーカル|好調|集中|の基本", text)
    setup = full and re.search(r"サポートカード|編成確認|チャレンジP|P手帳|プロデュース準備|編成する", text)
    return (bool(GAME.search(text) or battle or setup) and not has_sensitive(elements)
            and not any(e.get("kind") in ("input", "password", "textbox") for e in elements))


def _image(path, frame, *, full=False, fmt=None):
    if frame is None or frame.ndim != 3 or frame.shape[2] != 3 or frame.nbytes > 4 * IMAGE_CAP:
        return None
    chosen = fmt or ("jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "png")
    if chosen == "jpeg":
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    else:
        ok, encoded = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 0 if full else 1])
    if not ok or encoded.nbytes > (FULL_IMAGE_CAP if full else IMAGE_CAP):
        return None
    with path.open("xb") as f:
        f.write(encoded)
    return {"file": path.name, "sha256": hashlib.sha256(encoded).hexdigest()}


def perception_image(data, request, scene, frame):
    """Use only the OCR source array. Never fetch a replacement or publish its pixels."""
    try:
        if not isinstance(request, dict):
            return None
        full = request.get("mode") == "full" and mode() == "full"
        if not _allowed(scene["elements"], full=full):
            return None
        name, slot = request["run_id"], request["slot"]
        if (not isinstance(name, str) or not re.fullmatch(r"[\w-]+", name)
                or type(slot) is not int or not 0 <= slot < (FULL_IMAGES if full else SCENES + ENDING)):
            return None
        folder = Path(data) / "produce/evidence" / name
        if folder.is_symlink() or (folder / ".active").read_text() != request["session"]:
            return None
        if full and not (folder / ".full").is_file():
            return None
        fmt = image_format(full=full)
        ext = "jpg" if fmt == "jpeg" else "png"
        result = _image(folder / f"scene-{slot:03}.{ext}", frame, **({"full": True} if full else {}))
        if result:
            return dict(result, ts=scene["ts"], run_id=name)
    except Exception:
        log.debug("Produce image unavailable", exc_info=True)
    return None


def scene_image(raw, view, run_id):
    """Return only the receipt for this run's exact perception frame."""
    image = raw.get("produce_frame") if isinstance(raw, dict) else None
    if (isinstance(image, dict) and image.get("ts") == view.ts == raw.get("ts") and image.get("run_id") == run_id
            and isinstance(image.get("file"), str) and re.fullmatch(r"scene-\d{3,4}\.(?:png|jpg)", image["file"])
            and isinstance(image.get("sha256"), str) and re.fullmatch("[a-f0-9]{64}", image["sha256"])):
        return image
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
        self.full = mode() == "full"
        self.limit = FULL_LOG_CAP if self.full else LOG_CAP
        self.last_scene = self.last_hud = None
        self.last_omitted = False
        self.traces = set()
        self.state = state
        self.run_id = state.run_id
        if not re.fullmatch(r"[\w-]+", self.run_id):
            raise ValueError("invalid recording ID")
        self.base = Path(data) / "produce"
        self.folder = self.base / "evidence" / self.run_id
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=False)
        if self.full:
            (self.folder / ".full").touch(exist_ok=False)
        self.session = secrets.token_hex(16)
        (self.folder / ".active").write_text(self.session)
        self.stream = (self.folder / "events.jsonl").open("x", encoding="utf-8", buffering=1)
        self.seq = self.size = self.dropped = self.n_hud = 0
        self.requests = Counter()
        self.omitted = Counter()
        self.pending = threading.BoundedSemaphore(8 if self.full else 2)
        self.encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="produce-png")
        self.lock = threading.Lock()
        self._emit("start", run_id=self.run_id, version=1, mode="full" if self.full else "sampled")
        if self.full:
            state._evidence = weakref.ref(self)
            self.encoder.submit(self._manifest)

    @_extra
    def _manifest(self):
        from gk.exam import _rust

        root = Path(__file__).resolve().parents[3]
        loaded_path: Path | None = None
        try:
            mod_file = getattr(_rust.load(), "__file__", None)
            if mod_file:
                loaded_path = Path(mod_file)
        except Exception:  # noqa: BLE001
            loaded_path = None
        paths = {"release": root/"target/release/libgk_py.so",
                 "master": self.base.parent/"master/produce_hajime_legend.json"}
        if loaded_path is not None:
            paths["loaded_gk_py"] = loaded_path
        paths.update({p.name: p for p in (root/"server/gk/exam/rules").glob("*.json")})
        digests = {}
        for key, path in paths.items():
            try:
                with path.open("rb") as stream:
                    digests[key] = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                digests[key] = None
        if "loaded_gk_py" not in digests:
            digests["loaded_gk_py"] = None
        try:
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root,
                                               stderr=subprocess.DEVNULL, timeout=2, text=True).strip()
        except (OSError, subprocess.SubprocessError):
            revision = None
        self._emit(
            "manifest",
            revision=revision,
            on_disk_sha256=digests,
            gk_py_loaded=str(loaded_path) if loaded_path is not None else None,
            gk_py_profile=os.environ.get("GK_PY_PROFILE", "").strip() or None,
        )

    @_extra
    def settings(self, deals, think, seed, loadout, resume):
        self._emit("settings", deals=deals, think=think, seed0=seed, game_seed=None,
                   preset=self.state.target_preset, loadout=loadout if loadout in ("keep", "auto") else "custom",
                   resume=_safe(resume))

    @_extra
    def checkpoint(self, snapshot, event=None):
        history = snapshot["history"]
        latest = history[-1] if history else None
        values = {k:v for k,v in snapshot.items() if k not in ("history", "guard_audit", "guard_block")}
        if self.last_omitted and latest:
            latest = {k:latest[k] for k in ("step", "screen", "ts", "week") if k in latest}
        self._emit("checkpoint", run_id=self.run_id, step=len(history), snapshot=_safe(values),
                   campaign_origin=snapshot.get("campaign_origin"), campaign_parent=snapshot.get("campaign_parent"),
                   campaign_sources=snapshot.get("campaign_sources", []),
                   latest_event=_safe(latest), save_event=(event or {}).get("event"),
                   guard_count=len(snapshot["guard_audit"]))

    @_extra
    def decision(self, step, view, report):
        visible = view.ts == self.last_scene
        context = {k:getattr(self.state, k) for k in (
            "stats", "stamina", "max_stamina", "p_points", "deck", "items", "drinks", "custom_cards",
            "rest_weeks", "consult_upgrade_count", "consult_delete_count", "challenge_triggers",
            "setup_challenge_equipped", "midterm_result", "offer_rerolls_used")}
        self._emit("decision", step=step, scene_ts=view.ts, screen=report["screen"], week=self.state.week,
                   before_dispatch=_safe(context) if visible else None,
                   parsed=_safe(report.get("parsed")) if visible else None,
                   recommendation=_safe(report.get("recommendation")) if visible else None,
                   omitted=None if visible else "unlinked_or_private")

    @_extra
    def setup(self, step, targets, memory):
        keys = ("idx", "phase", "plan", "idol_card_id") if memory else ("name", "level", "id", "limit_break")
        self._emit("setup", step=len(self.state.history)+1, stage=step,
                   intended=[_safe({k:t.get(k) for k in keys}) for t in targets])

    @_extra
    def battle(self, rng, config, resumed):
        self._emit("battle_open", step=len(self.state.history), week=self.state.week, resumed=bool(resumed),
                   mirror_rng=rng.getstate(), stage=_safe({k:config.get(k) for k in (
                       "stage_key", "turns", "deck", "items", "drinks", "stamina", "challenge", "objective",
                       "clear_score", "perfect_score", "from_turn", "mults", "custom")}))

    @_extra
    def skipped(self, view, reason):
        self._emit("skipped_scene", observed_at=view.ts if view else None, reason=reason,
                   step=len(self.state.history)+1)

    @_extra
    def unavailable(self, cause):
        self.omitted[cause] += 1
        if cause == "unverified_hud":
            self.last_hud = self.last_scene = None
        self._emit("missing", reason=cause, step=len(self.state.history)+1)


    def _emit(self, event, **fields):
        with self.lock:
            try:
                limit = self.limit if self.full else LOG_CAP
                if self.size >= limit and event != "end":
                    self.dropped += 1
                    return
                row = dict(seq=self.seq+1, event=event, ts=time.time(), **fields)
                text = json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
                nbytes = len(text.encode("utf-8"))
                if nbytes > (2 * IMAGE_CAP if self.full else 128 * 1024) or self.size + nbytes > limit and event != "end":
                    self.dropped += 1
                    return
                if self.stream.write(text) != len(text):
                    raise OSError("short evidence write")
                self.seq += 1
                self.size += nbytes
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
        if self.full:
            start, count = {"campaign": (0, FULL_IMAGES-200), "result": (FULL_IMAGES-200, 128),
                            "summary": (FULL_IMAGES-72, 64), "exit": (FULL_IMAGES-8, 8)}[phase]
            slot = self.requests[phase]
            if slot >= count:
                self.omitted["scene_budget"] += 1
                return None
            self.requests[phase] += 1
            return dict(run_id=self.run_id, session=self.session, slot=start + slot, mode="full")
        start, count = {"campaign": (0, self._allowance(SCENES)), "result": (SCENES, ENDING - 8),
                        "summary": (SCENES + ENDING - 8, 6), "exit": (SCENES + ENDING - 2, 2)}[phase]
        slot = self.requests[phase]
        if slot >= count:
            return None
        self.requests[phase] += 1
        return dict(run_id=self.run_id, session=self.session, slot=start + slot)

    def scene(self, view, raw):
        self.last_scene = self.last_hud = None
        self.controls = []
        self.last_omitted = True
        try:
            elements = [dict(kind=e.kind, text=e.text, box=list(e.box), state=e.state, badge=e.badge,
                             **{"class": e.tile_class}) for e in view.elements]
            if not _allowed(elements, full=self.full):
                self.omitted["private_or_unclassified"] += 1
                self._emit("omitted_scene", observed_at=view.ts, reason="sensitive_or_unclassified",
                           step=len(self.state.history)+1)
                return
            self.last_omitted = False
            self.last_scene = view.ts
            if self.full and raw.get("ts") == view.ts:
                source = raw.get("elements") or []
                for el, meta in zip(elements, source):
                    if (el["text"] == meta.get("text", "") and el["box"] == list(meta.get("box", ()))):
                        el.update(_safe({k:meta[k] for k in ("score", "detected") if k in meta}))
                        ref = meta.get("ref")
                        if isinstance(ref, dict):
                            el["ref"] = _safe({k:ref[k] for k in ("kind","id") if k in ref})
            self.controls = elements
            image = scene_image(raw, view, self.run_id)
            if image is None:
                self.omitted["scene_image"] += 1
            self._emit("scene", scene={"ts": view.ts, "elements": elements}, image=(
                {"file":image["file"], "sha256":image["sha256"]} if image else None),
                step=len(self.state.history)+1, week=self.state.week)
        except Exception:
            self.dropped += 1

    def sent(self, kind, sent_at, el=None):
        if kind not in ("tap", "poke", "drag", "wheel", "move"):
            return
        extra = {}
        if self.full:
            try:
                target = next((e for e in self.controls if e["text"] == el.text and e["box"] == list(el.box)
                               and e["kind"] == el.kind), None) if self.last_scene and el is not None else None
                if not target and kind == "tap":
                    self.omitted["unlinked_tap"] += 1
                extra = dict(target=target, scene_ts=self.last_scene if target else None,
                             last_hud_at=self.last_hud, last_observation=self.last_scene)
            except Exception:
                self.dropped += 1
        self._emit("input", kind=kind, sent_at=sent_at, step=len(self.state.history)+1, **extra)

    def trace(self, name, row):
        try:
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".jsonl"):
                self.omitted["trace"] += 1
                return
            extra = {}
            if self.full:
                self.traces.add(name)
                extra = dict(step=len(self.state.history), week=self.state.week, config=name[:-6]+".config.json",
                             outcome=_safe({k:row[k] for k in ("kind","play","result","score","rank","turns_left",
                                                         "sim_before","sim_after","prev_landed") if k in row}))
            self._emit("trace", file=name, turn=row.get("turn"), trace_ts=row.get("t"), **extra)
        except Exception:
            self.dropped += 1

    def hud(self, hud, frame, captured):
        try:
            values = {k: hud[k] for k in ("turns_left", "hp", "score", "genki", "select", "skip", "type")
                      if type(hud.get(k)) in (int, float, bool, str)}
            values["hand"] = [str(c[0]) for c in hud.get("hand") or []]
            if SENSITIVE.search(str(values)):
                self.last_scene = self.last_hud = None
                self.last_omitted = True
                self.omitted["private_hud"] += 1
                return
            self.last_scene, self.last_hud = None, captured
            self.last_omitted = False
            self._emit("hud", captured=captured, hud=values, week=self.state.week, step=len(self.state.history))
            if (self.n_hud >= (FULL_IMAGES if self.full else self._allowance(HUD)) or frame is None or frame.nbytes > 4 * IMAGE_CAP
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
            raw = (os.getenv("GK_PRODUCE_EVIDENCE_FORMAT") or "auto").strip().lower()
            ext = "jpg" if raw in ("jpeg", "jpg") else "png"
            path = self.folder / f"hud-{index:03}.{ext}"
            image = _image(path, frame, full=True) if self.full else _image(path, frame)
            if not image:
                self.omitted["hud_encode"] += 1
            self._emit("hud_image", captured=captured, image=image)
        except Exception:
            self.omitted["hud_encode"] += 1
            self._emit("hud_image", captured=captured, image=None)
        finally:
            self.pending.release()

    def close(self):
        try:
            (self.folder / ".active").unlink(missing_ok=True)
            self.encoder.shutdown()
            path = self.base / "runs" / f"{self.run_id}.json"
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            if self.full:
                for name in sorted(self.traces):
                    for file in (name, name[:-6]+".config.json"):
                        try:
                            with (self.base.parent / "road/traces" / file).open("rb") as stream:
                                size = os.fstat(stream.fileno()).st_size
                                sha = hashlib.file_digest(stream, "sha256").hexdigest()
                            self._emit("trace_digest", file=file, bytes=size, sha256=sha)
                        except OSError:
                            self.unavailable("trace_file")
            self._emit("end", run_id=self.run_id, status=self.state.status if digest else "prelog",
                       run_sha256=digest, dropped=self.dropped, omitted=dict(self.omitted))
        except Exception:
            log.warning("Produce evidence incomplete", exc_info=True)
        finally:
            try:
                self.stream.flush()
                self.stream.close()
            except OSError:
                log.warning("Produce evidence close failed")
