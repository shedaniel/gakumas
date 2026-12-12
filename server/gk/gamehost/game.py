"""Launches gakumas through the DGPFL CLI and watches the game process.

`cli.py launch` returns once the game has been spawned, so the game's lifetime is tracked by
scanning /proc for the real (post-CrackProof) gakumas.exe instance.
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

from gk.config import Config
from gk.gamehost.display import x_env

log = logging.getLogger(__name__)

GAME_UNIT = "gk-game"


def find_game_pids() -> list[int]:
    pids = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            cmd = Path(entry.path, "cmdline").read_bytes()
        except OSError:
            continue
        if b"gakumas.exe" in cmd and b"/viewer_id=" in cmd and cmd.startswith(b"Z:"):
            pids.append(int(entry.name))
    return pids


@dataclass
class GameState:
    state: str = "stopped"  # stopped | launching | running | exited | failed
    pid: int | None = None
    started_at: float | None = None
    last_exit: str | None = None
    restarts: int = 0
    autorestart: bool = True

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "pid": self.pid,
            "uptime": round(time.time() - self.started_at, 1) if self.started_at and self.state == "running" else None,
            "lastExit": self.last_exit,
            "restarts": self.restarts,
            "autorestart": self.autorestart,
        }


class Game:
    """Owns the game process. `want_running` is the desired state; `run()` converges to it."""

    QUICK_DEATH = 30.0
    MAX_QUICK_DEATHS = 4

    def __init__(self, cfg: Config, on_change):
        self.cfg = cfg
        self.on_change = on_change
        self.s = GameState()
        self.want_running = False
        self.update_next = False
        self._wake = asyncio.Event()
        self._quick_deaths = 0

    def _env(self) -> dict[str, str]:
        env = x_env(self.cfg)
        env.update(
            DGP_PROTON=str(self.cfg.proton),
            DGP_LAUNCH_PREFIX=str(self.cfg.dgpfl / "docker" / "proton" / "dgp-proton"),
            STEAM_COMPAT_DATA_PATH=str(self.cfg.compat),
            GST_PLUGIN_PATH_1_0="/usr/lib/gstreamer-1.0",
            PATH=f"{self.cfg.root / 'tools' / 'game-bin'}:{env.get('PATH', '/usr/bin:/bin')}",
            WINEDLLOVERRIDES="d3d11=n,b;dxgi=n,b",
            DISABLE_RTKIT="1",
        )
        for item in os.environ.get("GK_GAME_ENV", "").split(";"):
            if "=" in item:
                k, v = item.split("=", 1)
                env[k.strip()] = v.strip()
        return env

    async def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self.s, k, v)
        await self.on_change(self.s.as_dict())

    def start(self, update: bool = False) -> None:
        self.want_running = True
        self.update_next = update
        self._quick_deaths = 0
        self._wake.set()

    def stop(self) -> None:
        self.want_running = False
        self._wake.set()

    async def kill(self) -> None:
        wineserver = self.cfg.proton / "files" / "bin" / "wineserver"
        env = self._env()
        env["WINEPREFIX"] = str(self.cfg.compat / "pfx")
        proc = await asyncio.create_subprocess_exec(str(wineserver), "-k", env=env)
        await proc.wait()
        await self._systemctl("stop", GAME_UNIT)
        for _ in range(50):
            if not find_game_pids():
                return
            await asyncio.sleep(0.2)
        for pid in find_game_pids():
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass

    async def _systemctl(self, *args: str) -> int:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "--user", *args,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        return await proc.wait()

    async def _unit_failed(self) -> bool:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "--user", "show", GAME_UNIT, "-p", "ExecMainStatus", "--value",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        return out.strip() not in (b"", b"0")

    async def _launch(self) -> int | None:
        """Runs the launcher in its own transient unit, so the game outlives game-host restarts."""
        args = ["uv", "run", "--no-sync", "python", "DMMGamePlayerFastLauncher/cli.py", "launch", "gakumas"]
        if not self.update_next:
            args.append("--no-update")
        self.update_next = False
        self.cfg.logs.mkdir(parents=True, exist_ok=True)
        await self._systemctl("stop", GAME_UNIT)
        await self._systemctl("reset-failed", GAME_UNIT)
        env = self._env()
        keep = ("PATH", "HOME", "DISPLAY", "GST_PLUGIN_PATH_1_0", "MESA_VK_WSI_DEBUG", "DISABLE_RTKIT")
        setenv = [f"--setenv={k}={v}" for k, v in env.items()
                  if k in keep or k.startswith(("DGP_", "STEAM_", "PROTON_", "WINE", "DXVK_", "LD_"))]
        extra_keys = {i.split("=", 1)[0].strip() for i in os.environ.get("GK_GAME_ENV", "").split(";") if "=" in i}
        extra = [f"--setenv={k}={env[k]}" for k in extra_keys]
        log.info("launching game in unit %s", GAME_UNIT)
        rc = await (await asyncio.create_subprocess_exec(
            "systemd-run", "--user", f"--unit={GAME_UNIT}", "--collect", "--quiet",
            "-p", "RemainAfterExit=yes", "-p", "KillMode=control-group",
            "-p", f"WorkingDirectory={self.cfg.dgpfl}",
            "-p", f"StandardOutput=append:{self.cfg.logs / 'game.log'}",
            "-p", f"StandardError=append:{self.cfg.logs / 'game.log'}",
            *setenv, *extra, "--", *args,
        )).wait()
        if rc != 0:
            log.error("systemd-run failed: %s", rc)
            return None
        deadline = time.time() + 180
        settle = 0
        while time.time() < deadline:
            pids = find_game_pids()
            # CrackProof re-execs a few times; wait until the same set of game pids is seen twice.
            settle = settle + 1 if pids else 0
            if settle >= 6:
                return max(pids)
            if not pids and await self._unit_failed():
                log.error("launcher failed, see %s", self.cfg.logs / "game.log")
                return None
            if not self.want_running:
                return None
            await asyncio.sleep(0.5)
        return None

    async def run(self) -> None:
        existing = find_game_pids()
        if existing:
            self.want_running = True
            await self._set(state="running", pid=max(existing), started_at=time.time())
        while True:
            if self.want_running and self.s.state != "running":
                await self._set(state="launching", pid=None)
                pid = await self._launch()
                if pid is None:
                    await self._set(state="failed", last_exit="launcher failed")
                    self.want_running = False
                    continue
                await self._set(state="running", pid=pid, started_at=time.time())
            if self.s.state == "running":
                alive = find_game_pids()
                if not self.want_running:
                    await self.kill()
                    await self._set(state="stopped", pid=None, last_exit="stopped by user")
                    continue
                if not alive:
                    lived = time.time() - (self.s.started_at or time.time())
                    self._quick_deaths = self._quick_deaths + 1 if lived < self.QUICK_DEATH else 0
                    msg = f"exited after {lived:.0f}s"
                    log.warning("game %s", msg)
                    if self.s.autorestart and self._quick_deaths < self.MAX_QUICK_DEATHS:
                        await self._set(state="exited", pid=None, last_exit=msg, restarts=self.s.restarts + 1)
                        await asyncio.sleep(min(60, 5 * 2 ** self._quick_deaths))
                    else:
                        self.want_running = False
                        await self._set(state="failed" if self._quick_deaths else "stopped", pid=None, last_exit=msg)
                    continue
                elif self.s.pid not in alive:
                    await self._set(pid=max(alive))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1.0)
            except TimeoutError:
                pass
