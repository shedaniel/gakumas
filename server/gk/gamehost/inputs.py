"""Input injection with XTest. The mouse stands in for touch.

Coordinates arrive normalised (0..1) to the captured region, so the UI and the agent never
need to know the window position or the display size.
"""

import time
import logging
import queue
import threading

from Xlib import X, XK, display as xdisplay
from Xlib.ext import xtest

from gk.config import Config
from gk.gamehost.capture import Region

log = logging.getLogger(__name__)

_ASCII_KEYSYM_NAMES: dict[str, str] = {
    " ": "space",
    "!": "exclam",
    '"': "quotedbl",
    "#": "numbersign",
    "$": "dollar",
    "%": "percent",
    "&": "ampersand",
    "'": "apostrophe",
    "(": "parenleft",
    ")": "parenright",
    "*": "asterisk",
    "+": "plus",
    ",": "comma",
    "-": "minus",
    ".": "period",
    "/": "slash",
    ":": "colon",
    ";": "semicolon",
    "<": "less",
    "=": "equal",
    ">": "greater",
    "?": "question",
    "@": "at",
    "[": "bracketleft",
    "\\": "backslash",
    "]": "bracketright",
    "^": "asciicircum",
    "_": "underscore",
    "`": "grave",
    "{": "braceleft",
    "|": "bar",
    "}": "braceright",
    "~": "asciitilde",
}
_SHIFTED_ASCII: frozenset[str] = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZ~!@#$%^&*()_+{}|:"<>?')


def _valid_ascii_text(value: object, max_len: int) -> str | None:
    if not isinstance(value, str) or not value or len(value) > max_len:
        return None
    if any(not (0x20 <= ord(ch) <= 0x7E) for ch in value):
        return None
    return value


def _char_to_keysym(ch: str) -> tuple[int, bool]:
    name = _ASCII_KEYSYM_NAMES.get(ch, ch)
    sym = XK.string_to_keysym(name)
    return int(sym or 0), ch in _SHIFTED_ASCII


class Injector:
    TAP_HOLD = 0.06
    KEY_HOLD = 0.025
    TEXT_KEY_GAP = 0.030
    MAX_TEXT_LEN = 64

    def __init__(self, cfg: Config, start_worker: bool = True):
        self.cfg = cfg
        self._d: xdisplay.Display | None = None
        self._lock = threading.Lock()
        self.down = False
        self._queue: queue.SimpleQueue[tuple[Region | None, dict]] = queue.SimpleQueue()
        if start_worker:
            threading.Thread(target=self._drain, name="xtest", daemon=True).start()

    def submit(self, region: Region | None, ev: dict) -> None:
        """Non-blocking; events are injected in order on the xtest thread."""
        self._queue.put((region, ev))

    def _drain(self) -> None:
        while True:
            self.handle(*self._queue.get())

    def _disp(self) -> xdisplay.Display:
        if self._d is None:
            self._d = xdisplay.Display(self.cfg.display_name)
        return self._d

    def _to_px(self, region: Region, x: float, y: float) -> tuple[int, int]:
        x = min(max(x, 0.0), 1.0)
        y = min(max(y, 0.0), 1.0)
        return region.x + round(x * (region.w - 1)), region.y + round(y * (region.h - 1))

    def handle(self, region: Region | None, ev: dict) -> None:
        """Blocking; call from a worker thread."""
        if region is None:
            return
        with self._lock:
            try:
                self._handle(region, ev)
            except Exception:
                log.exception("input failed")
                self._d = None

    def _handle(self, region: Region, ev: dict) -> None:
        d = self._disp()
        kind = ev.get("kind")
        if kind in ("down", "move", "up", "tap"):
            px, py = self._to_px(region, float(ev["x"]), float(ev["y"]))
            xtest.fake_input(d, X.MotionNotify, x=px, y=py)
            if kind in ("down", "tap") and not self.down:
                xtest.fake_input(d, X.ButtonPress, 1)
                self.down = True
            if kind in ("up", "tap") and self.down:
                if kind == "tap":
                    # Unity reads the button once per frame: a press and release in the same frame is lost.
                    d.sync()
                    hold = ev.get("hold")
                    time.sleep(min(max(float(hold), 0.02), 0.5) if hold is not None else self.TAP_HOLD)
                xtest.fake_input(d, X.ButtonRelease, 1)
                self.down = False
        elif kind == "wheel":
            button = 4 if float(ev.get("dy", 0)) < 0 else 5
            xtest.fake_input(d, X.ButtonPress, button)
            xtest.fake_input(d, X.ButtonRelease, button)
        elif kind == "key":
            sym = XK.string_to_keysym(str(ev.get("key", "")))
            code = d.keysym_to_keycode(sym) if sym else 0
            if not code:
                log.warning("unknown key %r", ev.get("key"))
                return
            xtest.fake_input(d, X.KeyPress, code)
            d.sync()
            time.sleep(self.KEY_HOLD)
            xtest.fake_input(d, X.KeyRelease, code)
        elif kind == "text":
            text = _valid_ascii_text(ev.get("text"), self.MAX_TEXT_LEN)
            if text is None:
                log.warning("invalid text input payload %r", ev.get("text"))
                return
            resolved: list[tuple[int, bool]] = []
            for ch in text:
                sym, need_shift = _char_to_keysym(ch)
                code = d.keysym_to_keycode(sym) if sym else 0
                if not code:
                    log.warning("unmapped text char %r", ch)
                    return
                resolved.append((code, need_shift))
            shift_code = 0
            if any(need_shift for _, need_shift in resolved):
                shift_sym = XK.string_to_keysym("Shift_L")
                shift_code = d.keysym_to_keycode(shift_sym) if shift_sym else 0
                if not shift_code:
                    log.warning("Shift_L keycode unavailable for text input")
                    return
            for idx, (code, need_shift) in enumerate(resolved):
                shift_down = False
                key_down = False
                try:
                    if need_shift:
                        xtest.fake_input(d, X.KeyPress, shift_code)
                        shift_down = True
                    xtest.fake_input(d, X.KeyPress, code)
                    key_down = True
                    d.sync()
                    time.sleep(self.KEY_HOLD)
                    xtest.fake_input(d, X.KeyRelease, code)
                    key_down = False
                    if need_shift:
                        xtest.fake_input(d, X.KeyRelease, shift_code)
                        shift_down = False
                    d.sync()
                finally:
                    if key_down or shift_down:
                        if key_down:
                            try:
                                xtest.fake_input(d, X.KeyRelease, code)
                            except Exception:
                                pass
                        if shift_down:
                            try:
                                xtest.fake_input(d, X.KeyRelease, shift_code)
                            except Exception:
                                pass
                        try:
                            d.sync()
                        except Exception:
                            pass
                if idx + 1 < len(resolved):
                    time.sleep(self.TEXT_KEY_GAP)
            return
        else:
            log.warning("unknown input kind %r", kind)
            return
        d.sync()
