"""Gateway tests for GET /api/host/status (gk.gateway.hostweb)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.gateway import hostweb


def _fake_proc(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _sample_systemctl_stdout(now: float) -> str:
    t_active = int(now - 3600)
    stanzas = [
        # gk-display
        f"ActiveState=active\nSubState=running\nMainPID=1001\nMemoryCurrent=41943040\nActiveEnterTimestamp=@{t_active}",
        # gk-compositor
        f"ActiveState=active\nSubState=running\nMainPID=1002\nMemoryCurrent=20971520\nActiveEnterTimestamp=@{t_active}",
        # gk-gamehost
        f"ActiveState=active\nSubState=running\nMainPID=1003\nMemoryCurrent=52428800\nActiveEnterTimestamp=@{t_active}",
        # gk-gamehost-adb
        f"ActiveState=active\nSubState=running\nMainPID=1004\nMemoryCurrent=48234496\nActiveEnterTimestamp=@{t_active}",
        # gk-perception
        "ActiveState=failed\nSubState=failed\nMainPID=0\nMemoryCurrent=18446744073709551615\nActiveEnterTimestamp=",
        # gk-actions
        f"ActiveState=active\nSubState=running\nMainPID=1005\nMemoryCurrent=62914560\nActiveEnterTimestamp=@{t_active}",
        # gk-gateway
        f"ActiveState=active\nSubState=running\nMainPID=1006\nMemoryCurrent=31457280\nActiveEnterTimestamp=@{t_active}",
        # gk-game
        "ActiveState=inactive\nSubState=dead\nMainPID=0\nMemoryCurrent=[not set]\nActiveEnterTimestamp=n/a",
    ]
    return "\n\n".join(stanzas) + "\n"


def test_systemd_parsing_and_uptime(monkeypatch):
    now = 1796912500.0
    seen_cmds: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        seen_cmds.append(list(cmd))
        return _fake_proc(stdout=_sample_systemctl_stdout(now))

    monkeypatch.setattr(hostweb.subprocess, "run", fake_run)
    sec = hostweb._systemd_section(now)

    assert sec["available"] is True
    assert sec["error"] is None
    assert len(sec["units"]) == len(hostweb.UNITS)
    assert seen_cmds[0][:3] == ["systemctl", "--user", "show"]

    by_name = {u["unit"]: u for u in sec["units"]}
    assert by_name["gk-display"]["active_state"] == "active"
    assert by_name["gk-display"]["pid"] == 1001
    assert by_name["gk-display"]["memory_bytes"] == 41943040
    assert by_name["gk-display"]["uptime_s"] == pytest.approx(3600.0, abs=1.0)
    assert by_name["gk-display"]["restart_safety"] == "kills_game"

    assert by_name["gk-gamehost"]["restart_safety"] == "safe"
    assert by_name["gk-gamehost-adb"]["active_state"] == "active"
    assert by_name["gk-gamehost-adb"]["pid"] == 1004
    assert by_name["gk-gamehost-adb"]["restart_safety"] == "safe"

    assert by_name["gk-perception"]["active_state"] == "failed"
    assert by_name["gk-perception"]["pid"] is None
    assert by_name["gk-perception"]["memory_bytes"] is None
    assert by_name["gk-perception"]["uptime_s"] is None

    assert by_name["gk-game"]["active_state"] == "inactive"
    assert by_name["gk-game"]["memory_bytes"] is None
    assert by_name["gk-game"]["active_since"] is None


def test_systemd_missing_and_timeout_fallback(monkeypatch):
    def raise_missing(*_a, **_kw):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(hostweb.subprocess, "run", raise_missing)
    sec = hostweb._systemd_section(1796912500.0)
    assert sec["available"] is False
    assert "not found" in (sec["error"] or "")
    assert len(sec["units"]) == len(hostweb.UNITS)
    assert all(u["active_state"] == "unknown" for u in sec["units"])

    def raise_timeout(cmd, **_kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.8)

    monkeypatch.setattr(hostweb.subprocess, "run", raise_timeout)
    sec2 = hostweb._systemd_section(1796912500.0)
    assert sec2["available"] is False
    assert "timed out" in (sec2["error"] or "")


def test_disks_warn_thresholds_and_ram(tmp_path: Path, monkeypatch):
    usages = {
        "/": shutil._ntuple_diskusage(1000, 910, 90),  # 91% >= 90% -> warn
        "/tmp": shutil._ntuple_diskusage(1000, 720, 280),  # 72% >= 70% -> warn
        str(tmp_path): shutil._ntuple_diskusage(1000, 400, 600),  # 40% < 90% -> ok
    }

    def fake_disk_usage(p: str):
        if p in usages:
            return usages[p]
        raise OSError("missing mount")

    monkeypatch.setattr(hostweb.shutil, "disk_usage", fake_disk_usage)
    disks = hostweb._disks_section(tmp_path)
    by_name = {d["name"]: d for d in disks}
    assert by_name["root"]["warn"] is True
    assert by_name["root"]["used_pct"] == 91.0
    assert by_name["tmp"]["warn"] is True
    assert by_name["tmp"]["used_pct"] == 72.0
    assert by_name["data"]["warn"] is False
    assert by_name["data"]["used_pct"] == 40.0

    # Missing path returns ok=False gracefully
    missing = hostweb._disk_entry("missing", "/missing", "/does/not/exist", 90.0)
    assert missing["ok"] is False
    assert missing["warn"] is False

    # RAM parsing from /proc/meminfo
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       16384000 kB\n"
        "MemFree:         2048000 kB\n"
        "MemAvailable:    4096000 kB\n",
        encoding="utf-8",
    )
    ram = hostweb._ram_section(meminfo)
    assert ram["ok"] is True
    assert ram["total_bytes"] == 16384000 * 1024
    assert ram["available_bytes"] == 4096000 * 1024
    assert ram["used_pct"] == 75.0

    ram_missing = hostweb._ram_section(tmp_path / "no-such-meminfo")
    assert ram_missing["ok"] is False


def test_journal_tail_allowlist_and_mocked_output(monkeypatch):
    for bad in ("sshd", "systemd-journald", "../gk-actions", "gk-actions;id", ""):
        with pytest.raises(ValueError):
            hostweb.journal_tail(bad)

    seen: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        seen.append(list(cmd))
        return _fake_proc(
            stdout=(
                "2026-12-10T22:21:40+09:00 archlinux gk-actions[1005]: INFO ready\n"
                "2026-12-10T22:21:45+09:00 archlinux gk-actions[1005]: ERROR boom\n"
            )
        )

    monkeypatch.setattr(hostweb.subprocess, "run", fake_run)
    res = hostweb.journal_tail("gk-actions", 50)
    assert seen[0] == [
        "journalctl",
        "--user",
        "-u",
        "gk-actions",
        "-n",
        "50",
        "--no-pager",
        "-o",
        "short-iso",
    ]
    assert res["unit"] == "gk-actions"
    assert res["requested_lines"] == 50
    assert res["error"] is None
    assert len(res["lines"]) == 2
    assert "ERROR boom" in res["lines"][1]

    # Empty journal output ("-- No entries --") normalizes to []
    monkeypatch.setattr(hostweb.subprocess, "run", lambda *_a, **_kw: _fake_proc(stdout="-- No entries --\n"))
    empty_res = hostweb.journal_tail("gk-game", 20)
    assert empty_res["lines"] == []
    assert empty_res["error"] is None


def test_starlette_host_status_route(tmp_path: Path, monkeypatch):
    tc = pytest.importorskip("starlette.testclient")
    from gk.gateway import app as gw

    now = 1796912500.0

    def fake_run(cmd, **_kwargs):
        if cmd[0] == "systemctl":
            return _fake_proc(stdout=_sample_systemctl_stdout(now))
        if cmd[0] == "journalctl":
            return _fake_proc(
                stdout="2026-12-10T22:21:41+09:00 archlinux gk-actions[1005]: WARNING slow frame\n"
            )
        if cmd[0] == "git" and "--short" in cmd:
            return _fake_proc(stdout="b6676e6\n")
        if cmd[0] == "git" and "--abbrev-ref" in cmd:
            return _fake_proc(stdout="t3/host-console-status-api\n")
        return _fake_proc()

    monkeypatch.setattr(hostweb.subprocess, "run", fake_run)
    monkeypatch.setattr(gw, "DATA", tmp_path)
    monkeypatch.setattr(
        gw.hub,
        "last_queue",
        {"topic": "action-queue", "payload": {"items": [{"id": "q1"}, {"id": "q2"}]}},
    )
    monkeypatch.setattr(
        hostweb,
        "_rust_section",
        lambda: {
            "loaded": True,
            "version": "0.1.0",
            "so_path": "/repo/target/release/libgk_py.so",
            "so_mtime": 1796900000.0,
            "workers": 2,
            "error": None,
        },
    )

    client = tc.TestClient(gw.app)

    # Base status without logs
    monkeypatch.setattr(gw.hub, "last_status", None)
    r = client.get("/api/host/status")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-cache"
    body = r.json()
    assert body["systemd"]["available"] is True
    assert len(body["systemd"]["units"]) == len(hostweb.UNITS) == 8
    assert body["adb"] is None
    assert body["logs"] is None
    assert body["runtime"]["queue_len"] == 2
    assert body["runtime"]["git"]["commit"] == "b6676e6"
    assert body["runtime"]["git"]["branch"] == "t3/host-console-status-api"
    assert body["runtime"]["rust"]["loaded"] is True
    assert "gk-gamehost" in body["restart_note"]
    assert "gk-gamehost-adb" in body["restart_note"]

    # With allowlisted ADB unit + lines
    r_adb_logs = client.get("/api/host/status?unit=gk-gamehost-adb&lines=20")
    assert r_adb_logs.status_code == 200
    assert r_adb_logs.json()["logs"]["unit"] == "gk-gamehost-adb"

    # With allowlisted unit + lines
    r_logs = client.get("/api/host/status?unit=gk-actions&lines=40")
    assert r_logs.status_code == 200
    logs = r_logs.json()["logs"]
    assert logs["unit"] == "gk-actions"
    assert logs["requested_lines"] == 40
    assert len(logs["lines"]) == 1
    assert "WARNING slow frame" in logs["lines"][0]

    # X11 last_status leaves adb=None
    monkeypatch.setattr(
        gw.hub,
        "last_status",
        {
            "topic": "status",
            "payload": {
                "display": {"name": ":101", "alive": True},
                "capture": {"audio": {"source": "pipewire:opus"}},
            },
        },
    )
    assert client.get("/api/host/status").json()["adb"] is None

    # ADB last_status populates structured adb phone health
    monkeypatch.setattr(
        gw.hub,
        "last_status",
        {
            "topic": "status",
            "payload": {
                "display": {
                    "name": "adb:3B163W00GNN00000",
                    "alive": True,
                    "backend": "adb",
                    "serial": "3B163W00GNN00000",
                    "model": "CPH2723",
                    "android_version": "16",
                    "battery_level": 84,
                    "temperature_c": 31.4,
                    "charging": True,
                    "screen_on": True,
                    "physical_size": [1216, 2640],
                    "override_size": [1080, 1920],
                    "cutout_top": 0,
                    "viewport_rect": {"x": 0, "y": 0, "w": 1080, "h": 1920},
                },
                "capture": {
                    "audio": {"source": "scrcpy:opus", "error": None},
                    "adb": {
                        "videoSize": [540, 960],
                        "videoPackets": 4200,
                        "decodedFrames": 4198,
                        "frameSocket": "/tmp/gamehost-frame.sock",
                    },
                },
            },
        },
    )
    r_adb = client.get("/api/host/status")
    assert r_adb.status_code == 200
    adb = r_adb.json()["adb"]
    assert adb == {
        "serial": "3B163W00GNN00000",
        "model": "CPH2723",
        "android_version": "16",
        "alive": True,
        "battery_level": 84,
        "temperature_c": 31.4,
        "charging": True,
        "screen_on": True,
        "physical_size": [1216, 2640],
        "override_size": [1080, 1920],
        "cutout_top": 0,
        "viewport_rect": {"x": 0, "y": 0, "w": 1080, "h": 1920},
        "video_size": [540, 960],
        "video_packets": 4200,
        "decoded_frames": 4198,
        "audio_source": "scrcpy:opus",
        "frame_socket": "/tmp/gamehost-frame.sock",
    }

    # Disallowed unit rejected with 400
    r_bad_unit = client.get("/api/host/status?unit=sshd")
    assert r_bad_unit.status_code == 400
    assert "unknown unit" in r_bad_unit.json()["error"]

    # Non-integer lines rejected with 400
    r_bad_lines = client.get("/api/host/status?unit=gk-actions&lines=abc")
    assert r_bad_lines.status_code == 400

    # Strictly read-only (POST not allowed)
    r_post = client.post("/api/host/status", json={"unit": "gk-gateway"})
    assert r_post.status_code == 405
