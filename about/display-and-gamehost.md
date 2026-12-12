# Display & Game Host

*Back to [About overview](README.md). Technical runbooks: [docs/display.md](../docs/display.md), [docs/setup.md](../docs/setup.md).*

The game host supports two backends behind `GK_BACKEND`: the **live Android ADB backend** (`gk-gamehost-adb`, primary) running on a USB-connected phone via `scrcpy-server v5.0.1`, and the **legacy headless X11/DW-Proton stack** (`gk-gamehost`, fallback) running the DMM PC version on an Intel iGPU.

## Primary backend: Android ADB (`gk-gamehost-adb`)

Driving a dedicated Android phone over USB ADB (`server/gk/gamehost/adb.py`) removes Xwayland, Weston, PipeWire, and DW-Proton/CrackProof CPU-starvation exits from the hot path while keeping the exact same canonical `540×960` / `960×540` frame geometry and bus protocol:

```
Android phone (e.g. CPH2723, Android 16, wm size 1080x1920)
  └─ scrcpy-server v5.0.1 (hardware H.264 + Opus audio)
       ├─ H.264 Annex-B ──▶ browser viewers (passthrough)
       ├─ persistent ffmpeg BGR decoder ──▶ 540×960 / 960×540 frame buffer
       │    ├─ /api/frame.jpg & JPEG viewers
       │    └─ $GK_DATA/gamehost-frame.sock (headless Unix-socket Grabber, ~5 ms median)
       ├─ Opus 48 kHz stereo ──▶ browser viewers with sound on
       └─ Control socket ◀── AdbInjector (sub-15 ms taps, zero-fling hold-before-release scrolls)
```

Key design details:

- **Zero-clipping `9:16` framing on tall phones:** On `19.5:9` phones like `CPH2723` (`1216×2640`), Gakumas renders full-screen with UI spanning `y ≈ 135..2580`, so cropping to `9:16` clips top/bottom chrome (`Ver.`, `メニュー`). Setting `GK_ADB_WM_SIZE=1080x1920` + `GK_ADB_CROP=none` lets Unity lay out native `9:16` at 2× canonical resolution with zero clipping (`wm size reset` runs automatically on clean shutdown).
- **Headless Unix-socket `Grabber` (~5 ms median):** `gk-perception` and `gk-actions` fetch lossless BGR frames directly from `$GK_DATA/gamehost-frame.sock` with no X11 dependency (~5 ms median vs ~28 ms over X11).
- **Zero-fling Unity scrolling:** `AdbInjector` coalesces rapid wheel bursts into slow-release touch drags with an 80 ms stationary hold before `ACTION_UP` so Unity `ScrollRect` lists move cleanly without momentum fling.
- **Safe restarts & `#/host` health:** Restarting `gk-gamehost-adb` reconnects `scrcpy-server` without wiping phone state. Live battery, charging, temperature, viewport, audio, and packet/frame counters are exposed in `GET /api/host/status` and rendered in the **Android ADB Device** card on `#/host`.

## Legacy fallback: headless X11 & DW-Proton (`gk-gamehost`)

Switching between the two backends is one command: `tools/switch-backend.sh {adb|x11}`. It is idempotent and has a `--dry-run` mode. It links and enables the right units and stops the other backend. It parks `~/.config/gk/backend.env` as `backend.env.adb` while x11 runs, then waits for a live frame on `:7000`. On 2026-12-12 the phone's battery died, and this command brought the DMM PC game back to its title screen in under a minute, with no re-login. The x11 window is the same `540×960` canvas as the phone, so perception and the agents work unchanged. Scroll distances are the exception: they were tuned on the phone's touch drags. The full audit is in [docs/setup.md](../docs/setup.md) §10.

Running the Windows DMM Unity client with CrackProof anti-tamper on a headless Linux box—with real GPU acceleration, live audio/video streaming, and reliable touch-like input—uses a layered virtual display stack:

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

When the Linux host is busy, Wine can miss audio deadlines before the sound reaches the viewer. On a dedicated box, the [optional PipeWire rule](../docs/setup.md#proton-audio-under-load) gives the game sink about 21 ms per cycle at 48 kHz. This reduced errors considerably on the reference host. Other applications routed through the same graph share that timing.

## Known Proton quirks

The Proton game used to quit silently every few minutes to every few hours. For a while this was blamed on CrackProof reacting to CPU starvation. On 2026-12-12 the real cause was found. The kernel was killing the game with SIGKILL. PipeWire's audio client code inside the game had set the game's realtime-time limit (`RLIMIT_RTTIME`) to 0, because the box has no `rtkit`. The game host now launches the game with `DISABLE_RTKIT=1`, which stops that. The `CPUWeight=idle` slice for agent sessions stays, because it keeps the game smooth. The Android ADB backend (`gk-gamehost-adb`) is still the primary live host. DW-Proton/Xwayland is the fallback for when the phone is unavailable. Details: [docs/display.md](../docs/display.md), Solved: the kernel SIGKILLs the game.
