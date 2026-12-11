"""Game host: owns the display/device, game process, capture and input. Talks to the gateway bus."""

import asyncio
import json
import logging
import websockets

from gk.config import CONFIG, Config
from gk.gamehost.capture import Capture
from gk.gamehost.display import XServer
from gk.gamehost.game import Game
from gk.gamehost.inputs import Injector
from gk.proto import BUS_STREAM, envelope, pack_media

log = logging.getLogger("gk.gamehost")


class GameHost:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        if cfg.backend == "adb":
            from gk.gamehost.adb import AdbCapture, AdbDisplay, AdbGame, AdbInjector

            self.x = AdbDisplay(cfg)
            self.game = AdbGame(cfg, self.x, self._on_game)
            self.capture = AdbCapture(cfg, self.x, self._on_frame, self._on_capture_change)
            self.injector = AdbInjector(cfg, self.x, self.capture)
        elif cfg.backend == "x11":
            self.x = XServer(cfg)
            self.game = Game(cfg, self._on_game)
            self.capture = Capture(cfg, self._on_frame, self._on_capture_change)
            self.injector = Injector(cfg)
        else:
            raise ValueError(f"unsupported GK_BACKEND={cfg.backend!r} (expected 'x11' or 'adb')")
        self.ws = None

    async def _send(self, msg) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send(msg)
        except websockets.ConnectionClosed:
            pass

    def status(self) -> dict:
        if self.cfg.backend == "adb":
            tf = getattr(self.capture, "transform", None)
            vp = tf.viewport_rect_physical() if tf is not None else None
            display_info = self.x.status_dict(viewport_rect=vp)
        else:
            display_info = {"name": self.cfg.display_name, "alive": self.x.alive}
        return {
            "game": self.game.s.as_dict(),
            "display": display_info,
            "capture": self.capture.status(),
        }

    async def _on_game(self, _state: dict) -> None:
        await self._send(envelope("status", self.status()))

    async def _on_capture_change(self) -> None:
        await self._send(envelope("status", self.status()))

    async def _on_frame(self, sid: int, kind: int, flags: int, data: bytes, size: tuple[int, int], ts: float) -> None:
        await self._send(BUS_STREAM.pack(sid) + pack_media(kind, flags, size[0], size[1], ts, data))

    async def _handle(self, msg: dict) -> None:
        topic, p = msg.get("topic"), msg.get("payload") or {}
        if topic == "congestion":
            goodput = p.get("goodputKbps")
            self.capture.congestion(int(p.get("id", -1)), int(p.get("lagMs", 0)),
                                    int(goodput) if goodput is not None else None)
        elif topic == "stream-open":
            self.capture.open(int(p["id"]), p.get("settings") or {})
        elif topic == "stream-settings":
            self.capture.configure(int(p["id"]), p.get("settings") or {})
        elif topic == "stream-close":
            self.capture.close(int(p["id"]))
        elif topic == "control":
            action = p.get("action")
            log.info("control %s", action)
            if action == "start":
                self.game.start(update=bool(p.get("update")))
            elif action == "stop":
                self.game.stop()
            elif action == "restart":
                self.game.stop()
                await asyncio.sleep(0.1)
                while self.game.s.state == "running":
                    await asyncio.sleep(0.5)
                self.game.start()
            elif action == "autorestart":
                self.game.s.autorestart = bool(p.get("value"))
            await self._send(envelope("status", self.status()))

    async def _handle_logged(self, msg: dict) -> None:
        try:
            await self._handle(msg)
        except Exception:
            log.exception("bad bus message")

    async def bus(self) -> None:
        while True:
            try:
                async with websockets.connect(
                    self.cfg.bus_url + "?role=gamehost", max_size=None, ping_interval=10, compression=None
                ) as ws:
                    self.ws = ws
                    self.capture.close_all()  # the gateway re-opens one stream per connected viewer
                    log.info("connected to gateway bus")
                    await self._send(envelope("status", self.status()))
                    async for raw in ws:
                        if isinstance(raw, str):
                            try:
                                msg = json.loads(raw)
                            except ValueError:
                                continue
                            if msg.get("topic") == "input":
                                self.injector.submit(self.capture.region, msg.get("payload") or {})
                            else:
                                asyncio.create_task(self._handle_logged(msg))
            except (OSError, websockets.WebSocketException) as e:
                log.debug("bus: %s", e)
            self.ws = None
            await asyncio.sleep(1.0)

    async def heartbeat(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            await self._send(envelope("status", self.status()))

    async def run(self, autostart: bool) -> None:
        await self.x.ensure()
        if autostart:
            self.game.start()
        try:
            await asyncio.gather(self.game.run(), self.capture.run(), self.bus(), self.heartbeat())
        finally:
            if hasattr(self.capture, "stop"):
                await self.capture.stop()
            if hasattr(self.x, "cleanup"):
                await self.x.cleanup()


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--no-autostart", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(GameHost(CONFIG).run(autostart=not args.no_autostart))


if __name__ == "__main__":
    main()
