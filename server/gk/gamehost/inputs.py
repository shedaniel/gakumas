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


class Injector:
    TAP_HOLD = 0.06

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._d: xdisplay.Display | None = None
        self._lock = threading.Lock()
        self.down = False
        self._queue: queue.SimpleQueue[tuple[Region | None, dict]] = queue.SimpleQueue()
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
            xtest.fake_input(d, X.KeyRelease, code)
        else:
            log.warning("unknown input kind %r", kind)
            return
        d.sync()
