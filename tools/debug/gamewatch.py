#!/usr/bin/env python3
"""Sample the game's health and the box's load, one JSON line per interval, to find why the game exits.

Read-only: it touches nothing but /proc and /sys/fs/cgroup.

    python3 tools/debug/gamewatch.py [--every 10] [--out data/logs/gamewatch.jsonl]

Each line has: time, load average, CPU and memory pressure (box-wide and for gk-game.service),
the game's pid, RSS, swap, thread count and CPU use since the last sample, the busiest user cgroups,
and the commands using the most CPU. When the game pid disappears, the line has "exit": true, and
Player.log and Player-prev.log are copied next to --out as player-<time>-{cur,prev}.log (the next
launch overwrites them; which one is the dead run depends on whether the relaunch has started yet).
"""

import argparse
import json
import os
import shutil
import time
from pathlib import Path

USER_CG = Path(f"/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service")
GAME_CG = USER_CG / "app.slice/gk-game.service"
HZ = os.sysconf("SC_CLK_TCK")
PREFIX = Path(os.environ.get("GK_PREFIX", Path.home() / ".dmmgameplayerfastlauncher/proton-fork"))
PLAYER_DIR = PREFIX / "pfx/drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas"


def pressure(path: Path) -> dict:
    out = {}
    try:
        for line in path.read_text().splitlines():
            kind, *fields = line.split()
            out[kind] = float(dict(f.split("=") for f in fields)["avg10"])
    except OSError:
        pass
    return out


def game_pids() -> list[int]:
    pids = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                if (d / "comm").read_text().strip().lower().startswith("gakumas.exe"):
                    pids.append(int(d.name))
            except OSError:
                pass
    return pids


def proc_status(pid: int) -> dict:
    out = {}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            k, _, v = line.partition(":")
            if k in ("VmRSS", "VmSwap", "Threads"):
                out[k] = int(v.split()[0])
    except OSError:
        pass
    try:
        for line in Path(f"/proc/{pid}/limits").read_text().splitlines():
            if line.startswith("Max realtime timeout"):
                out["rttime"] = line.split()[3]
    except OSError:
        pass
    return out


def proc_ticks() -> dict[int, tuple[int, str]]:
    out = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
            comm = stat[stat.index("(") + 1:stat.rindex(")")]
            f = stat[stat.rindex(")") + 2:].split()
            out[int(d.name)] = (int(f[11]) + int(f[12]), comm)
        except (OSError, ValueError, IndexError):
            pass
    return out


def cgroup_usage(root: Path, depth: int = 3) -> dict[str, int]:
    out = {}
    for dirpath, dirnames, _ in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if len(rel.parts) > depth:
            dirnames.clear()
            continue
        try:
            for line in (Path(dirpath) / "cpu.stat").read_text().splitlines():
                if line.startswith("usage_usec"):
                    out[str(rel)] = int(line.split()[1])
        except OSError:
            pass
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=float, default=10)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    sink = a.out.open("a", buffering=1) if a.out else None
    last_t, last_ticks, last_cg, last_pid = time.time(), proc_ticks(), cgroup_usage(USER_CG), None
    while True:
        time.sleep(a.every)
        now, ticks, cg = time.time(), proc_ticks(), cgroup_usage(USER_CG)
        dt = now - last_t
        cpu = {pid: (t - last_ticks[pid][0]) / HZ / dt for pid, (t, _) in ticks.items() if pid in last_ticks}
        pids = game_pids()
        pid = max(pids) if pids else None
        row = {
            "t": time.strftime("%F %T"),
            "load": float(Path("/proc/loadavg").read_text().split()[0]),
            "cpu_psi": pressure(Path("/proc/pressure/cpu")).get("some"),
            "mem_psi": pressure(Path("/proc/pressure/memory")).get("some"),
            "game_cpu_psi": pressure(GAME_CG / "cpu.pressure"),
            "game_pid": pid,
        }
        if pid:
            row.update(proc_status(pid))
            row["game_cpu"] = round(sum(cpu.get(p, 0) for p in pids), 2)
        if last_pid and pid != last_pid:
            row["exit"] = True
            if a.out:
                stamp = time.strftime("%Y%m%d-%H%M%S")
                for name, tag in (("Player.log", "cur"), ("Player-prev.log", "prev")):
                    try:
                        shutil.copy2(PLAYER_DIR / name, a.out.parent / f"player-{stamp}-{tag}.log")
                    except OSError:
                        pass
        busy = {k: (v - last_cg.get(k, v)) / 1e6 / dt for k, v in cg.items()}
        row["cgroups"] = {k: round(v, 2) for k, v in sorted(busy.items(), key=lambda kv: -kv[1])[1:6] if v > 0.2}
        top = sorted(cpu.items(), key=lambda kv: -kv[1])[:5]
        row["top"] = [f"{ticks[p][1]}:{c:.2f}" for p, c in top if c > 0.2]
        line = json.dumps(row, ensure_ascii=False)
        print(line, file=sink or None, flush=True)
        last_t, last_ticks, last_cg, last_pid = now, ticks, cg, pid


if __name__ == "__main__":
    main()
