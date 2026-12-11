"""Read-only host & service diagnostics for the console's Host view (`#/host`, `GET /api/host/status`).

Collects:
- Systemd user units (`gk-display`, `gk-compositor`, `gk-gamehost`, `gk-gamehost-adb`,
  `gk-perception`, `gk-actions`, `gk-gateway`, `gk-game`) via `systemctl --user show`
- Optional Android ADB device health block from `gamehost`'s latest `status` envelope
- Disk usage via `shutil.disk_usage` (`statvfs` only — never `du`) for `/`, `/tmp`, and `$GK_DATA`
- RAM usage via `/proc/meminfo`
- Runtime & Rust `gk_py` extension info, git commit/branch, Python version, action queue length
- Optional allowlisted `journalctl --user` tail for one `gk-*` unit

Strictly read-only: zero destructive host commands or service restarts.
No starlette import; app.py wraps it with asyncio.to_thread.
"""
from __future__ import annotations

import platform
import shutil
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path

from gk.config import CONFIG

UNITS: tuple[str, ...] = (
    "gk-display",
    "gk-compositor",
    "gk-gamehost",
    "gk-gamehost-adb",
    "gk-perception",
    "gk-actions",
    "gk-gateway",
    "gk-game",
)
ALLOWED_UNITS: frozenset[str] = frozenset(UNITS)

CMD_TIMEOUT = 1.8
DEFAULT_LOG_LINES = 80
MAX_LOG_LINES = 500
_UINT64_MAX = (1 << 64) - 1

RESTART_SAFETY: dict[str, str] = {
    "gk-display": "kills_game",
    "gk-compositor": "kills_game",
    "gk-gamehost": "safe",
    "gk-gamehost-adb": "safe",
    "gk-perception": "safe",
    "gk-actions": "safe",
    "gk-gateway": "safe",
    "gk-game": "game",
}

RESTART_NOTE = (
    "Restarting gk-gamehost or gk-gamehost-adb is safe (adopts running game / keeps phone state). "
    "Restarting gk-display or gk-compositor kills the X11 game."
)

SYSTEMD_PROPS = "ActiveState,SubState,MainPID,MemoryCurrent,ActiveEnterTimestamp"


def valid_unit(unit: str) -> bool:
    return unit in ALLOWED_UNITS


def _run_cmd(cmd: list[str], timeout: float = CMD_TIMEOUT) -> tuple[bool, str, str | None]:
    """Run a short read-only subprocess; return `(ok, stdout, error)`."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return False, "", f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return False, "", f"{cmd[0]} timed out after {timeout:.1f}s"
    except OSError as exc:
        return False, "", str(exc)

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return False, proc.stdout, err.splitlines()[0] if err else f"exit {proc.returncode}"
    return True, proc.stdout, None


def _parse_int(raw: str | None) -> int | None:
    if not raw:
        return None
    s = raw.strip()
    if not s or s == "[not set]":
        return None
    try:
        val = int(s)
    except ValueError:
        return None
    if val < 0 or val >= _UINT64_MAX:
        return None
    return val


def _parse_timestamp(raw: str | None) -> float | None:
    """Parse systemd ActiveEnterTimestamp (`@1796908900` or human-readable local date)."""
    if not raw:
        return None
    s = raw.strip()
    if not s or s in ("n/a", "0", "@0"):
        return None
    if s.startswith("@"):
        try:
            val = float(s[1:])
            return val if val > 0 else None
        except ValueError:
            return None
    # Fallback for human-readable systemd timestamps, e.g. "Thu 2026-12-10 22:21:40 JST"
    parts = s.split()
    if len(parts) >= 3:
        candidate = f"{parts[1]} {parts[2]}"
        try:
            return datetime.strptime(candidate, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _parse_stanzas(stdout: str, units: tuple[str, ...], now: float) -> list[dict]:
    blocks = [b for b in stdout.strip().split("\n\n") if b.strip()] if stdout.strip() else []
    parsed: list[dict[str, str]] = []
    for block in blocks:
        kv: dict[str, str] = {}
        for line in block.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()
        parsed.append(kv)

    out: list[dict] = []
    for idx, unit in enumerate(units):
        kv = parsed[idx] if idx < len(parsed) else {}
        active_state = kv.get("ActiveState") or "unknown"
        sub_state = kv.get("SubState") or ""
        pid_raw = _parse_int(kv.get("MainPID"))
        pid = pid_raw if pid_raw and pid_raw > 0 else None
        mem_bytes = _parse_int(kv.get("MemoryCurrent"))
        active_since = _parse_timestamp(kv.get("ActiveEnterTimestamp"))
        uptime_s: float | None = None
        if active_state == "active" and active_since is not None:
            uptime_s = max(0.0, round(now - active_since, 1))
        out.append({
            "unit": unit,
            "active_state": active_state,
            "sub_state": sub_state,
            "pid": pid,
            "memory_bytes": mem_bytes,
            "active_since": active_since,
            "uptime_s": uptime_s,
            "restart_safety": RESTART_SAFETY.get(unit, "safe"),
        })
    return out


def _systemd_section(now: float) -> dict:
    cmd = [
        "systemctl",
        "--user",
        "show",
        "--timestamp=unix",
        f"--property={SYSTEMD_PROPS}",
        *UNITS,
    ]
    ok, stdout, err = _run_cmd(cmd)
    if not ok:
        return {
            "available": False,
            "error": err,
            "units": [
                {
                    "unit": u,
                    "active_state": "unknown",
                    "sub_state": "",
                    "pid": None,
                    "memory_bytes": None,
                    "active_since": None,
                    "uptime_s": None,
                    "restart_safety": RESTART_SAFETY.get(u, "safe"),
                }
                for u in UNITS
            ],
        }
    return {
        "available": True,
        "error": None,
        "units": _parse_stanzas(stdout, UNITS, now),
    }


def _disk_entry(name: str, label: str, path: str | Path, warn_pct: float) -> dict:
    p = str(path)
    try:
        du = shutil.disk_usage(p)
    except OSError as exc:
        return {
            "name": name,
            "label": label,
            "path": p,
            "ok": False,
            "total_bytes": 0,
            "used_bytes": 0,
            "free_bytes": 0,
            "used_pct": 0.0,
            "warn_pct": warn_pct,
            "warn": False,
            "error": str(exc),
        }
    used_pct = round((du.used / du.total) * 100.0, 1) if du.total > 0 else 0.0
    return {
        "name": name,
        "label": label,
        "path": p,
        "ok": True,
        "total_bytes": du.total,
        "used_bytes": du.used,
        "free_bytes": du.free,
        "used_pct": used_pct,
        "warn_pct": warn_pct,
        "warn": used_pct >= warn_pct,
        "error": None,
    }


def _disks_section(data_dir: Path) -> list[dict]:
    return [
        _disk_entry("root", "/", "/", 90.0),
        _disk_entry("tmp", "/tmp", "/tmp", 70.0),
        _disk_entry("data", "data", data_dir, 90.0),
    ]


def _ram_section(meminfo_path: Path = Path("/proc/meminfo")) -> dict:
    try:
        text = meminfo_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {
            "ok": False,
            "total_bytes": 0,
            "available_bytes": 0,
            "used_bytes": 0,
            "used_pct": 0.0,
            "error": str(exc),
        }

    values_kb: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            values_kb[key.strip()] = int(parts[0])
        except ValueError:
            continue

    total_kb = values_kb.get("MemTotal")
    if total_kb is None or total_kb <= 0:
        return {
            "ok": False,
            "total_bytes": 0,
            "available_bytes": 0,
            "used_bytes": 0,
            "used_pct": 0.0,
            "error": "MemTotal missing",
        }

    avail_kb = values_kb.get("MemAvailable")
    if avail_kb is None:
        avail_kb = values_kb.get("MemFree", 0) + values_kb.get("Buffers", 0) + values_kb.get("Cached", 0)

    total_b = total_kb * 1024
    avail_b = max(0, min(total_b, avail_kb * 1024))
    used_b = max(0, total_b - avail_b)
    used_pct = round((used_b / total_b) * 100.0, 1) if total_b > 0 else 0.0
    return {
        "ok": True,
        "total_bytes": total_b,
        "available_bytes": avail_b,
        "used_bytes": used_b,
        "used_pct": used_pct,
        "error": None,
    }


def _rust_section() -> dict:
    try:
        from gk.exam import _rust
    except Exception as exc:  # noqa: BLE001
        return {
            "loaded": False,
            "version": None,
            "so_path": None,
            "so_mtime": None,
            "workers": None,
            "error": str(exc),
        }

    workers = _rust.rust_workers()
    try:
        mod = _rust.load()
    except Exception as exc:  # noqa: BLE001
        cand = _rust._find_so()
        return {
            "loaded": False,
            "version": None,
            "so_path": str(cand) if cand else None,
            "so_mtime": None,
            "workers": workers,
            "error": str(exc),
        }

    version: str | None = None
    try:
        v_fn = getattr(mod, "version", None)
        version = str(v_fn()) if callable(v_fn) else None
    except Exception:  # noqa: BLE001
        version = None

    so_raw = getattr(mod, "__file__", None)
    so_path = str(so_raw) if so_raw else (str(_rust._find_so()) if _rust._find_so() else None)
    so_mtime: float | None = None
    if so_path:
        try:
            so_mtime = Path(so_path).stat().st_mtime
        except OSError:
            so_mtime = None

    return {
        "loaded": True,
        "version": version,
        "so_path": so_path,
        "so_mtime": so_mtime,
        "workers": workers,
        "error": None,
    }


def _git_section(repo_root: Path) -> dict:
    ok_sha, out_sha, err_sha = _run_cmd(["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"])
    ok_br, out_br, err_br = _run_cmd(["git", "-C", str(repo_root), "rev-parse", "--abbrev-ref", "HEAD"])
    return {
        "commit": out_sha.strip() if ok_sha and out_sha.strip() else None,
        "branch": out_br.strip() if ok_br and out_br.strip() else None,
        "error": None if (ok_sha and ok_br) else (err_sha or err_br),
    }


def journal_tail(unit: str, lines: int = DEFAULT_LOG_LINES) -> dict:
    """Return the recent systemd user journal lines for one allowlisted `gk-*` unit."""
    if not valid_unit(unit):
        raise ValueError(f"unknown unit: {unit!r}")
    n = max(1, min(MAX_LOG_LINES, int(lines)))
    cmd = [
        "journalctl",
        "--user",
        "-u",
        unit,
        "-n",
        str(n),
        "--no-pager",
        "-o",
        "short-iso",
    ]
    ok, stdout, err = _run_cmd(cmd)
    if not ok:
        return {
            "unit": unit,
            "requested_lines": n,
            "lines": [],
            "error": err,
        }
    raw_lines = [ln for ln in stdout.splitlines() if ln.strip()]
    if raw_lines == ["-- No entries --"]:
        raw_lines = []
    return {
        "unit": unit,
        "requested_lines": n,
        "lines": raw_lines,
        "error": None,
    }


def queue_length(last_queue: dict | None) -> int:
    if not isinstance(last_queue, dict):
        return 0
    payload = last_queue.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return len(payload["items"])
    return 0


def _adb_section(last_status: dict | None) -> dict | None:
    """Extract structured Android ADB phone & stream health from gamehost's latest status envelope."""
    if not isinstance(last_status, dict):
        return None
    payload = last_status.get("payload") if isinstance(last_status.get("payload"), dict) else last_status
    display = payload.get("display") if isinstance(payload.get("display"), dict) else {}
    capture = payload.get("capture") if isinstance(payload.get("capture"), dict) else {}
    cap_adb = capture.get("adb") if isinstance(capture.get("adb"), dict) else None
    if display.get("backend") != "adb" and cap_adb is None:
        return None
    cap_adb = cap_adb or {}
    cap_audio = capture.get("audio") if isinstance(capture.get("audio"), dict) else {}
    return {
        "serial": display.get("serial"),
        "model": display.get("model"),
        "android_version": display.get("android_version"),
        "alive": display.get("alive"),
        "battery_level": display.get("battery_level"),
        "temperature_c": display.get("temperature_c"),
        "charging": display.get("charging"),
        "screen_on": display.get("screen_on"),
        "physical_size": display.get("physical_size"),
        "override_size": display.get("override_size"),
        "cutout_top": display.get("cutout_top"),
        "viewport_rect": display.get("viewport_rect"),
        "video_size": cap_adb.get("videoSize"),
        "video_packets": cap_adb.get("videoPackets"),
        "decoded_frames": cap_adb.get("decodedFrames"),
        "audio_source": cap_audio.get("source"),
        "frame_socket": cap_adb.get("frameSocket"),
    }


def status(
    data_dir: Path | None = None,
    repo_root: Path | None = None,
    *,
    unit: str | None = None,
    lines: int = DEFAULT_LOG_LINES,
    last_queue: dict | None = None,
    layers: dict[str, bool] | None = None,
    last_status: dict | None = None,
) -> dict:
    """Build the read-only host status payload for `GET /api/host/status`."""
    now = time.time()
    ddir = Path(data_dir) if data_dir is not None else CONFIG.data
    rroot = Path(repo_root) if repo_root is not None else CONFIG.root

    logs_payload = journal_tail(unit, lines) if unit is not None else None
    systemd_info = _systemd_section(now)

    return {
        "ts": now,
        "hostname": socket.gethostname(),
        "restart_note": RESTART_NOTE,
        "systemd": systemd_info,
        "adb": _adb_section(last_status),
        "disks": _disks_section(ddir),
        "ram": _ram_section(),
        "runtime": {
            "python": platform.python_version(),
            "git": _git_section(rroot),
            "rust": _rust_section(),
            "queue_len": queue_length(last_queue),
            "layers": dict(layers or {}),
        },
        "logs": logs_payload,
    }
