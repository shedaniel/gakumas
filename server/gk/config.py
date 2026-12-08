import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ[name]).expanduser() if name in os.environ else default


@dataclass(frozen=True)
class Config:
    root: Path = ROOT
    data: Path = field(default_factory=lambda: _env_path("GK_DATA", ROOT / "data"))
    display: int = int(os.environ.get("GK_DISPLAY", "101"))
    xorg_conf: Path = ROOT / "ops" / "xorg-dummy.conf"
    dgpfl: Path = ROOT / "DMMGamePlayerFastLauncher"
    proton: Path = _env_path("DGP_PROTON", Path.home() / ".dmmgameplayerfastlauncher" / "dwproton-11.0-18-x86_64")
    compat: Path = _env_path("STEAM_COMPAT_DATA_PATH", Path.home() / ".dmmgameplayerfastlauncher" / "proton-fork")
    gateway_host: str = os.environ.get("GK_HOST", "0.0.0.0")
    gateway_port: int = int(os.environ.get("GK_PORT", "7000"))
    fps: int = int(os.environ.get("GK_FPS", "30"))
    jpeg_quality: int = int(os.environ.get("GK_JPEG_Q", "5"))
    audio_source: str = os.environ.get("GK_AUDIO_SOURCE", "gk-game.monitor")  # pulse source, or lavfi:<graph>
    audio_kbps: int = int(os.environ.get("GK_AUDIO_KBPS", "64"))

    @property
    def display_name(self) -> str:
        return f":{self.display}"

    @property
    def logs(self) -> Path:
        return self.data / "logs"

    @property
    def bus_url(self) -> str:
        return f"ws://127.0.0.1:{self.gateway_port}/ws/bus"


CONFIG = Config()
