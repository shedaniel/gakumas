# Display & Game Host

*Back to [About overview](README.md). Technical runbooks: [docs/display.md](../docs/display.md), [docs/setup.md](../docs/setup.md).*

Running a Windows DMM Unity game with CrackProof anti-tamper on a headless Linux box—with real GPU acceleration, live audio/video streaming, and reliable touch-like input—requires a carefully layered display and supervision stack.

## The virtual display stack

*Gakuen Idolmaster* needs an X11 server with hardware **DRI3** and **Present** extensions backed by a real GPU. Software displays like `Xvfb` or `xf86-video-dummy` either crash Mesa's Vulkan WSI during startup or fall back to llvmpipe, burning 10 CPU cores while rendering zero frames.

The working stack runs entirely in user space under systemd:

```
weston --backend=headless --renderer=gl        (gk-compositor, socket gk-wl)
  └─ Xwayland :101 -geometry 1920x1080         (gk-display, rootful glamor on /dev/dri/renderD128)
       ├─ gakumas.exe                          (gk-game, DW-Proton → DXVK → Vulkan ANV on Iris Xe)
       └─ ffmpeg x11grab → VAAPI encoder       (inside gk-gamehost)
```

Two details make this stack work:

- **Rootful Xwayland:** Rootless Xwayland leaves the X root window empty, so `x11grab` captures pure black. Running Xwayland rootful gives `ffmpeg` and `gk-perception` a real composited framebuffer.
- **GE-Proton10-31 DXVK DLLs:** The game's home screen embeds Chromium-based Vuplex web views. DW-Proton's bundled DXVK and upstream DXVK freeze at 100% loading when entering the home screen; swapping in the pinned GE-Proton10-31 `d3d11.dll` / `dxgi.dll` pair resolves the freeze and runs smoothly on Intel Iris Xe (~22 fps on the home screen, ~1 CPU core).

## Supervising the game (`gk-game` & `gk-gamehost`)

The game is launched through DMMGamePlayerFastLauncher (`dgp-proton` wrapper) inside its own transient systemd unit, **`gk-game`**, rather than as a child process of `gk-gamehost`. That separation is intentional:

- Restarting `gk-gamehost` is **safe**—it discovers and adopts the running `gakumas.exe` window without interrupting a battle or download.
- Restarting `gk-display` or `gk-compositor` **kills the game**, since its X11 display disappears.

`gk-gamehost` (`server/gk/gamehost/`) handles four responsibilities:

1. **Lifecycle & auto-restart:** Launches, adopts, cleanly stops (`wineserver -k`), and auto-restarts the game with backoff if it exits unexpectedly. Because CrackProof re-execs `gakumas.exe` several times at launch, the host waits for the PID to stabilize before attaching capture.
2. **Per-viewer video capture:** Locates the game window region and spawns one `ffmpeg` `x11grab` → Intel VAAPI encoder (`h264_vaapi`, `hevc_vaapi`, or `vp9_vaapi`, plus a low-rate JPEG snapshot stream for `/api/frame.jpg`) per browser viewer. Low-latency VDENC flags (`-async_depth 1 -low_power 1`) keep capture-to-packet median latency at **6.7 ms** for H.264.
3. **Game audio over PipeWire:** DW-Proton outputs through Wine's native PipeWire driver. `gk-gamehost` creates a lingering `gk-game` PipeWire null sink (linked automatically by WirePlumber) and encodes `gk-game.monitor` to 64 kbps low-delay Opus when a viewer unmutes—costing zero CPU when everyone is muted.
4. **Input injection:** Translates normalized `(0..1)` coordinates from the console or agent into XTest pointer events on a dedicated thread (median RPC-to-X pointer latency **0.8 ms**). Because Unity polls mouse state once per frame, every tap holds the button for 60 ms by default; mouse wheel events scroll Unity lists by an exact 40 px per notch with no fling.

## Known Proton quirks & what comes next

Under heavy box-wide CPU load, CrackProof's anti-tamper timing checks occasionally interpret a starved thread as a debugger and exit the game silently. Mitigating this required isolating offline benchmarks and agent sessions into `CPUWeight=idle` cgroups so the game always gets first claim on CPU cores. Even so, long unattended runs still see occasional Proton exits—which is why [Milestone 2](roadmap.md) moves the primary host onto a dedicated Android phone over ADB (`scrcpy`), retiring DW-Proton and Xwayland from the hot path.
