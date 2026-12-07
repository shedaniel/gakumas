"""The virtual X display the game renders to.

Rootless Xorg with the dummy driver, not Xvfb. Mesa's Vulkan WSI needs a mode with a real
dot clock (Xvfb reports 0 Hz and ANV divides by it), and without DRI3 the game must run with
MESA_VK_WSI_DEBUG=sw. See memory/notes in README.
"""

import asyncio
import logging
import os
import socket
from pathlib import Path

from gk.config import Config

log = logging.getLogger(__name__)

XORG = "/usr/lib/Xorg"


def _x_alive(display: int) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        s.connect(f"/tmp/.X11-unix/X{display}")
        return True
    except OSError:
        return False
    finally:
        s.close()


class XServer:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.proc: asyncio.subprocess.Process | None = None

    @property
    def alive(self) -> bool:
        return _x_alive(self.cfg.display)

    async def ensure(self) -> None:
        """The display normally runs as its own unit (gk-display), so it survives game-host restarts."""
        if self.alive:
            return
        log.info("starting gk-display for %s", self.cfg.display_name)
        self.cfg.logs.mkdir(parents=True, exist_ok=True)
        proc = await asyncio.create_subprocess_exec("systemctl", "--user", "start", "gk-display")
        await proc.wait()
        for _ in range(100):
            if self.alive:
                return
            await asyncio.sleep(0.1)
        raise RuntimeError(f"display {self.cfg.display_name} did not come up, see {self.cfg.logs / 'xorg.log'}")

    async def stop(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            await self.proc.wait()


def x_env(cfg: Config) -> dict[str, str]:
    env = dict(os.environ)
    env["DISPLAY"] = cfg.display_name
    return env
