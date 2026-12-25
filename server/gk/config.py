import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLANS: tuple[str, str, str] = ("センス", "ロジック", "アノマリー")
FREE_PLAN: str = "フリー"


def runs_dir(data: Path | str, *, mkdir: bool = False) -> Path:
    """Directory storing structured M4 produce run logs (`<data>/produce/runs`)."""
    d = Path(data) / "produce" / "runs"
    if mkdir:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ[name]).expanduser() if name in os.environ else default


def _env_path_opt(name: str) -> Path | None:
    return Path(os.environ[name]).expanduser() if name in os.environ and os.environ[name].strip() else None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("", "0", "false", "no", "off")


@dataclass(frozen=True)
class Config:
    root: Path = ROOT
    data: Path = field(default_factory=lambda: _env_path("GK_DATA", ROOT / "data"))
    backend: str = field(default_factory=lambda: os.environ.get("GK_BACKEND", "x11").strip().lower() or "x11")
    display: int = field(default_factory=lambda: int(os.environ.get("GK_DISPLAY", "101")))
    xorg_conf: Path = ROOT / "ops" / "xorg-dummy.conf"
    dgpfl: Path = ROOT / "DMMGamePlayerFastLauncher"
    proton: Path = field(
        default_factory=lambda: _env_path(
            "DGP_PROTON", Path.home() / ".dmmgameplayerfastlauncher" / "dwproton-11.0-18-x86_64"
        )
    )
    compat: Path = field(
        default_factory=lambda: _env_path(
            "STEAM_COMPAT_DATA_PATH", Path.home() / ".dmmgameplayerfastlauncher" / "proton-fork"
        )
    )
    gateway_host: str = field(default_factory=lambda: os.environ.get("GK_HOST", "0.0.0.0"))
    gateway_port: int = field(default_factory=lambda: int(os.environ.get("GK_PORT", "7000")))
    fps: int = field(default_factory=lambda: int(os.environ.get("GK_FPS", "30")))
    jpeg_quality: int = field(default_factory=lambda: int(os.environ.get("GK_JPEG_Q", "5")))
    audio_source: str = field(default_factory=lambda: os.environ.get("GK_AUDIO_SOURCE", "gk-game.monitor"))
    audio_kbps: int = field(default_factory=lambda: int(os.environ.get("GK_AUDIO_KBPS", "64")))
    adb_serial: str = field(default_factory=lambda: os.environ.get("GK_ADB_SERIAL", "").strip())
    adb_package: str = field(
        default_factory=lambda: os.environ.get("GK_ADB_PACKAGE", "com.bandainamcoent.idolmaster_gakuen").strip()
    )
    adb_crop: str = field(default_factory=lambda: os.environ.get("GK_ADB_CROP", "auto").strip() or "auto")
    adb_wm_size: str = field(default_factory=lambda: os.environ.get("GK_ADB_WM_SIZE", "").strip())
    adb_disable_gesture_nav: bool = field(default_factory=lambda: _env_bool("GK_ADB_DISABLE_GESTURE_NAV", True))
    adb_audio: bool = field(default_factory=lambda: _env_bool("GK_ADB_AUDIO", True))
    adb_max_size: int = field(default_factory=lambda: int(os.environ.get("GK_ADB_MAX_SIZE", "960")))
    adb_bitrate_kbps: int = field(default_factory=lambda: int(os.environ.get("GK_ADB_BITRATE_KBPS", "4000")))
    adb_frame_socket: Path = field(default_factory=lambda: _env_path_opt("GK_ADB_FRAME_SOCKET"))  # type: ignore[assignment]
    scrcpy_server_path: Path = field(default_factory=lambda: _env_path_opt("GK_SCRCPY_SERVER"))  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.adb_frame_socket is None:
            object.__setattr__(self, "adb_frame_socket", self.data / "gamehost-frame.sock")
        if self.scrcpy_server_path is None:
            object.__setattr__(self, "scrcpy_server_path", self.data / "bin" / "scrcpy-server-v5.0.1")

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
