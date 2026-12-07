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

- 2026-12-07 20:21, the game quit by itself after about 1 h 47 min on the home screen. There was no OOM, no kernel message, and no error at the end of `Player-prev.log`. The window went full-screen black for 5 s until the game host relaunched it to the title screen. Auto-restart covers this. Log the time here if it happens again, to look for a pattern such as a fixed session length.

