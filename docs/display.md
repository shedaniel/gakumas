# Display and rendering

The game needs an X server with DRI3 and Present, and a real GPU behind it. This page records what works and every dead end found so far, so nobody has to bisect it again.

## What runs now

```
weston (headless, GL renderer on the iGPU)      gk-compositor.service, socket $XDG_RUNTIME_DIR/gk-wl
  └─ Xwayland :101, rootful, 1920x1080          gk-display.service, glamor on /dev/dri/renderD128
       └─ gakumas.exe (DW-Proton, DXVK → Vulkan → ANV on Iris Xe)
       └─ ffmpeg x11grab → h264_vaapi           capture, inside gk-gamehost
```

- Xwayland must be **rootful** (`Xwayland :101 -geometry 1920x1080`). Rootless Xwayland leaves the X root window empty, so `x11grab` captures black.
- The game uses the **GE-Proton10-31 DXVK pair** (`d3d11.dll`, `dxgi.dll`), installed by `tools/setup/dxvk.sh`. They go in the game folder and in `gakumas_Data/Plugins/x86_64/VuplexWebViewChromium`, and the game host sets `WINEDLLOVERRIDES=d3d11=n,b;dxgi=n,b`. Mesa's normal X11 WSI (DRI3) is used.
- The Player.log shows `Renderer: Intel(R) Iris(R) Xe Graphics`. The game uses about one CPU core and reaches the home screen at about 22 fps.
- Links the game opens (FAQ, support, news) go through Wine's winebrowser to `xdg-open`. The game's `PATH` starts with `tools/game-bin`, whose `xdg-open` posts the link to the console instead of starting a browser on the display. Without it, a host Chromium window covers half the game. Opened links are also logged to `data/logs/opened-urls.log`.

## Solved: freeze at "100%" when entering the game

With DW-Proton's own DXVK, the game froze every time it moved from loading into the home screen ("データダウンロード中 100.00%" / NOW LOADING).

- The first time, every thread slept. Later, the main thread spun at 100% CPU in user space, with no syscalls or context switches. The render threads were idle, and the Player.log ended at the scene load.
- The home screen embeds Vuplex web views (Chromium/CEF in `VuplexWebViewChromium`). The gakumas-launcher-fork notes that only the GE-Proton10-31 DXVK build renders Vuplex. DW-Proton's DXVK and upstream DXVK 2.7.1 do not.
- Installing that pair with `tools/setup/dxvk.sh` fixed it. The game reached the home screen on the first try.

To tell a freeze from slow loading, compare thread CPU a few seconds apart: `awk '{print $14+$15}' /proc/<pid>/task/*/stat`. Also check `voluntary_ctxt_switches` in `/proc/<pid>/task/<pid>/status`.

## Fallback: software display

`gk-display-dummy.service` is rootless Xorg with the dummy driver ([xorg-dummy.conf](../ops/xorg-dummy.conf)). It conflicts with `gk-display` and `gk-compositor`, so starting it swaps the display. It has no DRI3, so the game needs software-friendly settings:

```sh
systemctl --user stop gk-gamehost gk-game
systemctl --user start gk-display-dummy
systemctl --user edit gk-gamehost        # add: Environment="GK_GAME_ENV=PROTON_USE_WINED3D=1;MESA_VK_WSI_DEBUG=sw"
systemctl --user start gk-gamehost
```

This runs WineD3D over GLX on llvmpipe. It works, but it uses about 10 of 12 cores and the game draws almost no new frames (0 changes in 20 s during setup). `gk-gamehost` has `Requires=gk-display.service`, so with the dummy display also edit that line or start the gamehost by hand.

## Dead ends, with the reason

| Setup | What happens | Why |
|---|---|---|
| Plain Wine | Game never shows a window | CrackProof's driver is only loaded the way DGPFL's `dgp-proton` + `launch.cmd` does it under Proton |
| Xvfb, DXVK | Game exits about 7 s in, "XIO: fatal IO error 2" | Mesa's Vulkan WSI sends a DRI3 request on Wine's Xlib connection. Xvfb lacks DRI3, libxcb closes the connection with `XCB_CONN_CLOSED_EXT_NOTSUPPORTED` (2), and Xlib's `_XIOError` calls `exit(1)` |
| Xvfb, `MESA_VK_WSI_DEBUG=sw` | Crash c0000094 in `libvulkan_intel.so` | Xvfb's RandR mode has a 0 Hz dot clock, and ANV divides by the refresh rate |
| Xorg dummy, DXVK + `MESA_VK_WSI_DEBUG=sw` | First notice screen renders, then Unity stalls | Main thread waits forever on the graphics thread |
| Xorg dummy, `PROTON_USE_WINED3D=1` | Works, very slow | llvmpipe. See the fallback above |
| GE-Proton DXVK DLLs on Xvfb (no DRI3) | Crash during Unity graphics init | It was the display, not the DLLs. The same DLLs work on Xwayland and are now required |
| DW-Proton's own DXVK on Xwayland | Title works, freezes entering the home screen | Its build does not handle the Vuplex web views. Use the GE-Proton10-31 pair |
| Xorg modesetting/glamor on the real GPU | Cannot start | The user is not in the `video` group and has no `/dev/tty0` access |
| Rootless Xwayland | Game renders, capture is black | The root window has no contents; use rootful |

Other suspects for the 7 s exit were ruled out. They were DRM tokens, Xvfb server reset, GLX/EGL and Wine virtual desktop. GStreamer plugins, the VC++ runtime, network and TLS roots were also cleared.

## Debugging tools and gotchas

- **Player.log** is readable. It is at `<prefix>/pfx/drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas/Player.log`. The game's `logs/app_log_*.log` is encrypted.
- **Launcher output** goes to `data/logs/game.log`. Display logs are `data/logs/weston.log`, and `data/logs/xorg.log` for the dummy display.
- **gdb cannot attach** to the game. CrackProof re-execs and blocks ptrace, and `ptrace_scope` is 1. Use `WINEDEBUG` channels, or an `LD_PRELOAD` shim such as [exitshim.c](../tools/debug/exitshim.c). It interposes `_XIOError` and prints `xcb_connection_has_error`, which is how the DRI3 cause was found.
- **[gamewatch.py](../tools/debug/gamewatch.py)** samples load, CPU/memory pressure and the game's RSS/CPU every N seconds into a JSONL file and marks the sample where the game exits. Use it for exits (see Unexplained exits).
- To list a display's X extensions, use python-xlib. Run `python -c "from Xlib import display; print(display.Display(':101').list_extensions())"`. `xdpyinfo` and `xrandr` are not installed.
- `gakumas.exe` re-execs itself several times on start (CrackProof). Wait for the PID to settle before measuring anything. The game host waits for 6 stable polls.
- In a Bash tool call, `pgrep -f 'cli.py …'` matches its own shell. Use `ps -eo args | grep '[c]li.py'`.
- Stop the game cleanly with `wineserver -k` in the prefix, then `systemctl --user stop gk-game`. The game host's Stop button does both.

## Input

- A tap needs the button held for at least one game frame. A press and release in the same instant are often lost, because Unity reads the button once per frame. The game host holds taps for 60 ms (`Injector.TAP_HOLD`); a tap input can ask for its own `hold`. On P図鑑 the game runs near 60 fps and 30 ms is reliable.
- From sending a tap to the first changed pixel takes about 90–100 ms (including a 60 ms hold). A P図鑑 detail panel then draws over two frames and fades in for another ~100 ms; card and item art textures arrive later still (a pale placeholder until then).
- The mouse wheel scrolls Unity lists by exactly 40 px a notch, with no fling. Notches sent less than ~5 ms apart are sometimes dropped; 12 ms apart is safe.
- Tapping the already-selected P図鑑 tile opens that card's art full size (~300 px) under a 閉じる button. Its header is not recognised as a dialog; `close_dialog` closes any lone 閉じる button.
- The P図鑑 filter (通常 pill) opens a フィルタ sheet whose ticks change what the list shows. Close it with キャンセル.
- Taps during a transition or reward animation are dropped. The agent waits for perception to report a settled screen before each tap.
- XTest key presses (Escape for back) do nothing. The game window never gets keyboard focus on this display. Navigate with on-screen buttons instead.

## Unexplained exits

The game quits by itself, with no message, when the box's CPUs are saturated. It does not exit when the CPUs are free. On 2026-12-08 it ran 21 h without an exit. Then [tools/exam/bench.py](../tools/exam/bench.py) and `tune.py` runs started, with `--jobs` near the core count. Over the next 4.3 h the game exited 17 times, after 34 s to 77 min. The first exit came at 17:35, during the first bench run of the day (17:33:50–17:35:36).

What an exit looks like:

- `gk-gamehost` logs `game exited after Ns` and relaunches 5 s later. Auto-restart covers it, but a battle in progress is lost (`road-clear` logs `the game exited during the run`).
- Some exits come mid-battle and some 30–40 s after launch, while CrackProof re-execs and the game loads. Exits do not need the bot. From 17:35 to 18:22 `gk-actions` logged nothing at all, yet the game exited 8 times while idle at the title or home screen.
- A resumed アイドルへの道 battle (「再開する」) is not the cause, although later exits came 1.5–13 min after a resume. Loading that save logs `Serialization depth limit 10 exceeded at 'Campus.InGame.Card::ExamCardData._fusionChildren'` (from `ExamTowerSaveData`) six times in `Player.log`. That is Unity capping a nested card list, not an error. The game then went on into the battle, and its last log line came 83 s before the exit.
- Caught live with [gamewatch.py](../tools/debug/gamewatch.py) at 21:54:46. In the 30 s before the exit, the load average was 47–51 on 12 cores and box CPU pressure (`/proc/pressure/cpu` some avg10) was 65–67%. The game's own cgroup (`gk-game.service/cpu.pressure`) was some 32–37% and full 11–14%. The game still got 1.5–1.8 cores. RSS was flat at 1.78 GB, swap barely used (under 1 MB) and memory pressure about 0.
- Caught again at 21:58:16 with the bot paused and the game idle on the home screen (`gk-actions` logged nothing). It exited after 196 s, with load 38–43, box CPU pressure 56–59% and game pressure some 22–27%. RSS was flat at 1.40 GB. `Player.log` had stopped at the screen load 3 min earlier.

Ruled out on 2026-12-08:

| Suspect | Evidence |
|---|---|
| OOM, memory growth | No OOM kill. RSS flat at 1.7–1.8 GB through a run. `gk-game.service` peaks 2.3–3.8 GB. Memory PSI ≈ 0 |
| Crash, segfault | `coredumpctl` empty. No `segfault`/`traps` in the kernel log. No Wine crash output in `data/logs/game.log` |
| GPU hang | No `i915 … GPU hang` today. The two on 2026-12-07 (18:25, 18:30) were not near an exit |
| Display | No Xwayland or weston errors (`data/logs/weston.log`). The display was not restarted |
| Network | Wi-Fi (`wlp2s0`) cycles every 6 min 55 s all day, but it is unused (the route is `br0`), and the cycles do not line up with exits. No route change |
| Someone killing it | No `wineserver -k`, `pkill`, gdb or strace by any agent session near the exits (checked every agent Bash command in `~/.claude/projects/*gakumas*/*.jsonl`) |
| Player.log | Not useful. Unity writes only startup lines (about 7 KB) and nothing in the minutes before an exit. `Player-prev.log` holds only the last run anyway |

The mechanism is not proven, because the game cannot be traced (CrackProof). It fits an anti-tamper timing check that reads a slow, starved thread as a debugger and quits. Exits during startup, when CrackProof is most active, fit that too. A test would be to run a saturating bench with and without the mitigation below and count exits.

**Mitigation**: never let CPU-heavy offline work (`tools/exam/bench.py`, `tune.py`, `gbench.py`, `blind.py`, pytest with workers) compete with the game.

- Run it in an idle cgroup: `systemd-run --user --scope -p CPUWeight=idle -- <command>`. Its processes then get a CPU only when nothing else wants one, so the game's threads always run first. `app-t3code.slice` already has `CPUWeight=10` (a runtime drop-in in `/run/user/1000/systemd/user.control/`), and that is not enough: the 21:54 exit happened with it set. To cover every agent session at once: `systemctl --user set-property --runtime app-t3code-agents.slice CPUWeight=idle` (undo with `CPUWeight=` or a reboot). This makes agents slower only while the game and services are busy. **Applied on this box (2026-12-08 21:59) and made permanent** with a drop-in, `~/.config/systemd/user/app-t3code-agents.slice.d/50-cpu-idle.conf` containing `[Slice]` / `CPUWeight=idle`, then `systemctl --user daemon-reload`. Check with `systemctl --user show app-t3code-agents.slice -p CPUWeight`. Watch `data/logs/gamewatch.jsonl` (or the gamehost's 「exited after」 lines) to confirm the exits stop.
- Or keep `--jobs` to at most CPUs − 4 (8 on this box). That leaves room for the game (about 2 cores), perception, capture and Xwayland.
- Neither needs a `gk-display` or `gk-compositor` restart.

Older entries:

- 2026-12-07 20:21, the game quit after 2544 s on the home screen. There was no OOM, no kernel message, and no error at the end of `Player-prev.log`. The window went full-screen black for 5 s until the game host relaunched it to the title screen. Box load at the time is unknown.

To watch for exits, run `python3 -I tools/debug/gamewatch.py --every 10 --out data/logs/gamewatch.jsonl` in the background. It writes one JSON line per sample: load, box and game CPU/memory pressure, the game's RSS, swap, threads and CPU, the busiest cgroups and processes, and `"exit": true` when the game pid goes away. On an exit it also copies `Player.log` and `Player-prev.log` to `data/logs/player-<time>-{cur,prev}.log`, because the next launch overwrites them. It writes nothing else and only reads `/proc`, `/sys/fs/cgroup` and the prefix (`GK_PREFIX`, default `~/.dmmgameplayerfastlauncher/proton-fork`). To list exits: `journalctl --user -u gk-gamehost | grep -E "exited after|launching"`.


### Capture froze while the game ran (2026-12-08)

`/api/frame.jpg` returned byte-identical frames for over half an hour while gakumas.exe kept running (about 200% CPU); the agent tapped a frozen picture and every wait timed out. Restarting `gk-gamehost` (safe: it adopts the game) brought live frames back. To check, fetch the frame twice and compare `md5sum`: an animated screen always differs.
