# Display and rendering

The game needs an X server with DRI3 and Present, and a real GPU behind it. This page records what works and every dead end found so far, so nobody has to bisect it again.

## Bonus turns and wide shield values in the Produce final

In [Wave 76N](waves/wave-76n.md), the physical dial showed 1 on the last scheduled turn and then 3 and 2 during bonus turns. The trace kept the scheduled count at 1. Checking that trace alone suggested a spurious dial change. The large white 元気 value extended beyond both sides of the cyan badge. Enlarging the badge alone still gave just the middle digits of 2,261. Counting glyphs across a wider strip centered on the detected badge recovered all four digits. The rightmost digit sometimes joined the bright background at one threshold, so reverting to the narrow crop on disagreement was unsafe.

## Yen glyph in the Produce stat row

Run `20270101-004030`, event 2026, shows three `/3000` denominators on the class reward animation. OCR read them as `13000`, `/3000` and `￥3000`. The later W7 schedule had already moved the row down and changed the last read to `石3000`. Replaying only the paused schedule missed the original price veto. [Wave 76L](waves/wave-76l.md) checks the archived event and the later read against their own stat and HUD anchors.

## Support selection after rental

In run `20270101-002647`, step 24 (`scene-053.jpg`) and the later paused frame both show six cards and an orange 次へ. Whole-screen OCR omitted the button in both scenes while retaining 育成情報 and 編成詳細. The recorded `next_disabled` covered missing and dim controls, so it could not establish an animation delay. Waiting for the same OCR alone would have missed both reads. The [Wave 76I replay](waves/wave-76i.md) recovered 次へ in both frames by reading the unique orange button separately.

## Training confirmation slide-in

In run `20261231-213404`, step 321 (`scene-660.jpg`), the outgoing picker and incoming confirmation were visible together. OCR joined a partial card title and `カスタマイズ実行確認` into one primary button. The P-point prompt, option and `実行後` were visible before the footer arrived. The frame also showed two card tiles. Treating this as an unknown screen discarded the pending review. The settled frames already passed verification. [Wave 76F](waves/wave-76f.md) waits for those frames without using the overlapping panel as evidence of payment.

## Rental plan checkbox

In run `20261231-212309`, both `scene-044.jpg` and `scene-045.jpg` show a white tick, and both scenes report a secondary `✔` button. Only the square behind it changes from orange (on) to gray (off). The label can be read as `ラ適正`. A full page of `サポート重複` is possible with the filter on. The scrollbar in the first frame still has room below it. Treating either the glyph or an empty set of eligible cards as a state reading failed here. See [Wave 76D](waves/wave-76d.md).

## Merged idol carousel badges

In the 20261231-211025 archive, step 24, the stars and clovers along the bottom of adjacent portraits became one wide text box reading `￥380.F3.080`. A later read of the same row yielded `✨3：0.138680`. Checking only the yen prefix confused the row with a price. Ignoring all yen text at that height also hid genuine price labels in offline replay. [Wave 76C](waves/wave-76c.md) records the shape and control anchors used to distinguish them.

## Overlapping card receipts

In the December 12 Agitato W6 archive, frame `1797083523582` has a blank tile and two matching centered titles. Losing the tile text alone does not make that receipt ambiguous. The second title and the confirmed pick still identify the card. A passive `獲得時` item description can also overlap the card and appear as the gift target even when the classifier reports only `card_popup`. Following that target selected the description in the offline replay. Use the lower corroborated card title for the verified receipt. See [Wave 75G](waves/wave-75g.md).

## P-item reward and console evidence

The archived 20261212-110428 Agitato run, week 5 step 19, records the 仲良しアルバム reward popup at 469 Vocal and 23/36 HP. The 20261212-164107 snapshot lists it in inventory. This proves acquisition only. The leading ？ in the reported description is also how RuleView marks unknown text. Matching it as part of the event name fails, and the displayed unknown fragment omits the master limit. The pinned row `pitem_01-3-362-0` specifies two uses per produce. Support `s_card-3-0122` (こんなお写真もありますわ) grants it via the level 1 event. Level 20 grants +20 Vocal separately, and level 40 upgrades a random skill card. Neither changes the item's own reward.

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
- **[gamewatch.py](../tools/debug/gamewatch.py)** samples load, CPU/memory pressure and the game's RSS/CPU every N seconds into a JSONL file and marks the sample where the game exits. It also logs the game's `RLIMIT_RTTIME` as `rttime`. Use it for exits.
- **[exitlog.c](../tools/debug/exitlog.c)** is an `LD_PRELOAD` shim that logs how each Wine process ends (`exit` code, signals sent, and with `GK_REAPER=1` the kernel's wait status). It is how the SIGKILL was found (see Solved: the kernel SIGKILLs the game).
- To list a display's X extensions, use python-xlib. Run `python -c "from Xlib import display; print(display.Display(':101').list_extensions())"`. `xdpyinfo` and `xrandr` are not installed.
- `gakumas.exe` re-execs itself several times on start (CrackProof). Wait for the PID to settle before measuring anything. The game host waits for 6 stable polls.
- In a Bash tool call, `pgrep -f 'cli.py …'` matches its own shell. Use `ps -eo args | grep '[c]li.py'`.
- **Battle frames never hold still** (2026-12-10). `/api/frame.jpg` was sampled every 0.2 s through a stage 26 battle. It gave a new image about every 0.4–0.5 s, the endpoint's own rate. Consecutive distinct images differed by a mean of 10–90 grey levels. This held over the whole frame, in the hand strip (y 700–860) and inside the open status popup. It held while the game waited for a play, too. The idol and the stage animate behind the cards and the popup. So a frame-difference test cannot tell a settled battle screen from an animating one, and the road agent's waits stay on reads (docs/architecture.md, Battle timing). A second sample at 10 Hz through a stage 26 battle checked the HUD regions the reads use: the turn dial (18,42 50×50), the multiplier, the score row, the 体力 digits, the hand's label strip (y 818–854) and the SKIP button. In 21 windows where the game waited for a play (60 pairs of consecutive distinct images), every region but SKIP changed in every pair, by at least 11 grey levels (the turn dial) up to at least 155 (the label strip). SKIP stayed within JPEG noise in 2 pairs. `tools/agent/hud_still.py capture|check` repeats the check (read-only). The HUD glows and the stage shows through around the cards. So no HUD crop can stand in for a second OCR read either. The memory picker's list is different. It stands still once a scroll ends, and `settle_list` relies on that.
- **Two battle pixels that do hold still** (2026-12-10, third pass). The SKIP button's own text row (x 476–523,
  y 592–611) is the same in every frame while the button shows (75% white, 9% dark; 128 of 128 frames agree with the
  OCR read), unlike the HUD's SKIP read region, which takes in the animated stage at its edge and the 体力 badge above
  the button. A selected card's detail box is a white panel x 68–470 ending at y ≈ 607, its left margin (x 72–81)
  never under text. `road.skip_shown` and `road.tooltip_box` use them (docs/architecture.md, Battle timing, third
  pass); `tools/agent/live_signals.py DIR [--ocr N]` checks both on a capture from `hud_still.py capture`.
- Stop the game cleanly with `wineserver -k` in the prefix, then `systemctl --user stop gk-game`. The game host's Stop button does both.

## Sound

Found on 2026-12-09, before game sound was wired up:

- The user session runs `pipewire` (socket-activated user unit) and nothing else: no WirePlumber, no pipewire-pulse, no PulseAudio. `$XDG_RUNTIME_DIR/pulse` exists but has no socket.
- DW-Proton ships `winepulse.so` and `winealsa.so`, but the game plays through Wine's native PipeWire driver (`node.loop.name = winepipewire`). `pw-cli ls Client` shows clients `wine64-preloader` and `gakumas.exe`, and the game opens two `Stream/Output/Audio` nodes named `gakumas.exe` (`node.autoconnect = true`, `node.latency = 480/48000`).
- Without a session manager those nodes stay `suspended` with **0 output ports**: setting the adapter's PortConfig (dsp mode) is WirePlumber's job. So nothing can link them, and the game ran silent into nowhere. It never cared: the game runs the same with its streams unlinked.
- The box has an HDA card (`/proc/asound/cards`), but the agent user is not in `audio` and the `/dev/snd` ACL only grants the seat user (`lightdm`). WirePlumber therefore sees no ALSA sink, and `gk-game` is the only sink.
- `pw-cli create-node adapter '{ factory.name=support.null-audio-sink … object.linger=true }'` creates a sink inside the daemon that outlives `pw-cli`; without WirePlumber it also has no ports. `pw-cli destroy <id>` removes it.
- Installing `wireplumber` and `pipewire-pulse` needs root. It cannot be done from an agent session (`sudo -n` asks for a password).

Dead ends:

| Tried | Result | Why |
|---|---|---|
| A separate `pipewire -c <conf>` client process with the null sink in `context.objects` | No node appears in the daemon | `context.objects` creates local objects; a client-mode pipewire does not export them. Only modules that make their own streams (pipe-tunnel, loopback) export anything |
| `libpipewire-module-pipe-tunnel` (`tunnel.mode = sink`, FIFO) in such a process | The sink node appears, but with no ports | Same PortConfig problem; it would also need hand-made links to the game's port-less nodes |
| `pw-record` / `pw-cat` | Not installed | Arch ships them in `pipewire-audio`, not `pipewire` |
| ffmpeg PipeWire input | None | ffmpeg has `pulse` and `alsa` inputs only, so recording goes through pipewire-pulse |

On 2026-12-12, crackling under load had two measurable contributors. A local viewer saw gaps up to 241.5 ms, beyond the original 60 ms buffer. PipeWire also reported scheduling errors on both Wine streams before encoding. During eight `pw-top -b` snapshots per setting the two `gakumas.exe` ERR counters rose by 97/101 at 256 frames, 13/14 at 512 and 0/0 at 1024. In two further 13-snapshot windows at 1024 under heavy CPU load they rose by 7/7 and 4/4 respectively, with zero increases on the sink and recorders. These counters indicate scheduling trouble, not a count of audible clicks. The [optional user rule](setup.md#proton-audio-under-load) forces 1024 only while the game sink is active. The measurements used a temporary session-wide override. The rule takes effect at the next PipeWire start.

What runs now is in architecture.md, Streaming, Audio.

Restarting `pipewire` drops every client's connection, the game's included. That was not tried with the game running, and nothing here needs it. Starting WirePlumber or pipewire-pulse does not restart PipeWire.

## Input

- A tap needs the button held for at least one game frame. A press and release in the same instant are often lost, because Unity reads the button once per frame. The game host holds taps for 60 ms (`Injector.TAP_HOLD`); a tap input can ask for its own `hold`. On P図鑑 the game runs near 60 fps and 30 ms is reliable.
- From sending a tap to the first changed pixel takes about 90–100 ms (including a 60 ms hold). A P図鑑 detail panel then draws over two frames and fades in for another ~100 ms; card and item art textures arrive later still (a pale placeholder until then).
- The mouse wheel scrolls Unity lists by exactly 40 px a notch, with no fling. Notches sent less than ~5 ms apart are sometimes dropped; 12 ms apart is safe.
- Tapping the already-selected P図鑑 tile opens that card's art full size (~300 px) under a 閉じる button. Its header is not recognised as a dialog; `close_dialog` closes any lone 閉じる button.
- The P図鑑 filter (通常 pill) opens a フィルタ sheet whose ticks change what the list shows. Close it with キャンセル.
- Taps during a transition or reward animation are dropped. The agent waits for perception to report a settled screen before each tap.
- XTest key presses (Escape for back) do nothing. The game window never gets keyboard focus on this display. Navigate with on-screen buttons instead.

## Solved: the kernel SIGKILLs the game (RLIMIT_RTTIME = 0)

Found 2026-12-12. This is the most likely cause of the "Unexplained exits" below too.

**Symptom.** After the switch back to x11 (`tools/switch-backend.sh x11`, 13:17), the game exited 22 times in 80 min while it sat idle on the title screen. Each run lasted 62–974 s. `gk-gamehost` logged `game exited after Ns` and relaunched it. There was nothing in `Player.log`, `game.log`, the kernel log or coredumpctl, no OOM and no `ram-watchdog` kill. Box CPU pressure was only 17–25 % (load 12–16), far below the 65 % seen on 2026-12-08.

**What the game's process does when it dies.** This was traced with [exitlog.c](../tools/debug/exitlog.c), an `LD_PRELOAD` shim that the game host injects through `GK_GAME_ENV` (see below):

- Every other Wine process ends through libc `exit`/`_exit`, and the shim logs it. The real `gakumas.exe` never does. It vanishes without calling either.
- wineserver's first `kill`/`tgkill` comes *after* the death. It sends SIGQUIT to the game's main thread from its fd-poll path, which is cleanup. So Wine is not the killer.
- `UnityCrashHandler64.exe --attach …` notices the death and exits. It writes no crash report (`%TEMP%` stays empty).
- In the shim's reaper mode (`GK_REAPER=1`), the launcher's `python3` becomes a child subreaper and `waitid`s every orphan. It recorded `gakumas.exe si_code=2(KILLED) status=9`. The game is **SIGKILLed**, and nobody sends it from user space.

**Cause.** `/proc/<game>/limits` shows `Max realtime timeout 0 0 us`, while every other process has `unlimited`. The game's audio goes through Wine's `winepipewire`, which loads PipeWire's client `libpipewire-module-rt`:

- The user cannot get realtime scheduling (`RLIMIT_RTPRIO` 0), so module-rt falls back to the xdg realtime portal.
- `rtkit` is not installed (`pacman -Q rtkit` fails). The portal then answers `RTTimeUSecMax = 0`. Check with `busctl --user get-property org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop org.freedesktop.portal.Realtime RTTimeUSecMax`, which prints `x 0`. Its journal also says `Failed to load RealtimeKit property … not activatable`.
- module-rt clamps `rt.time.soft`/`rt.time.hard` to that value and calls `setrlimit(RLIMIT_RTTIME, {0, 0})` on the whole game process (`rtkit_finish_init` in [module-rt.c at 2f190a15](https://github.com/pipewire/pipewire/blob/2f190a156dbdf050f59dd0ea688b5ae76001a220/src/modules/module-rt.c#L967-L1018)).
- Any PipeWire client shows this, for example `pw-mon & grep 'realtime timeout' /proc/$!/limits` prints `0 0`.
- In the kernel, `check_thread_timers()` compares the RT runtime with `RLIMIT_RTTIME` each time a **per-thread CPU-time timer** of the task expires. With a hard limit of 0, `0 >= 0` holds even for a normal (non-RT) thread, so the kernel sends SIGKILL to the whole process. Nothing logs it.
- [rttime-kill.c](../tools/debug/rttime-kill.c) reproduces it. Run `gcc -o rttime-kill tools/debug/rttime-kill.c && ./rttime-kill 0 thread`. That gives `Killed` (exit 137). `0 none`, `0 process` and `-1 thread` survive.
- Some thread in the game arms such a timer now and then. It may be CrackProof, Unity or a library. Which one is unknown, and `/proc/<pid>/timers` was empty when sampled. That explains the random 1–16 min lifetimes. It may also be why CPU load seemed to matter on 2026-12-08. A busier box may make the timer path run more often. That last point is inferred, not measured.

**Fix.** The game host sets `DISABLE_RTKIT=1` in the game's environment ([game.py](../server/gk/gamehost/game.py), passed through `systemd-run --setenv`). PipeWire then skips the portal/RTKit path, so module-rt fails to load (it has `nofail`) and never touches `RLIMIT_RTTIME`. The game is still a PipeWire client (`pw-cli ls Client` lists `gakumas.exe`), and sound is unaffected. It never got realtime priority anyway. To check a running game, `grep 'realtime timeout' /proc/$(pgrep -f '^Z:.*gakumas.exe /viewer')/limits` must print `unlimited`. [gamewatch.py](../tools/debug/gamewatch.py) also logs it as `"rttime"`. Installing `rtkit` as root would fix it too, because the portal then reports rtkit's real `RTTimeUSecMax`. That was not done, because the agent has no root.

**Before the code fix was deployed**, the same thing was applied live with a runtime drop-in for `gk-gamehost` (`/run/user/1000/systemd/user/gk-gamehost.service.d/90-disable-rtkit.conf`, `Environment="GK_GAME_ENV=DISABLE_RTKIT=1"`, then `daemon-reload` and restart `gk-gamehost`). It is gone after a reboot.

**Result.** Before the fix, the game exited 7 times in 38 min (14:39–15:17) with box CPU pressure peaking at 52 %. With `DISABLE_RTKIT=1`, the game launched at 15:17:34 and ran for 32 min with no exit (gamewatch, 311 samples, one pid). That includes about 15 min at load 35–48, box CPU pressure up to 66 % and game pressure up to 34 %. Those are the 2026-12-08 levels that used to bring exits. The frame stayed live on the title screen.

**How to trace an exit like this again:**

```
gcc -shared -fPIC -O2 -o data/debug/exitlog.so tools/debug/exitlog.c -ldl
# runtime drop-in for gk-gamehost (Service section):
Environment="GK_GAME_ENV=LD_PRELOAD=<repo>/data/debug/exitlog.so;GK_EXITLOG=<repo>/data/debug/exitlog.txt;GK_REAPER=1"
systemctl --user daemon-reload && systemctl --user restart gk-gamehost   # applies from the next launch
```

`exitlog.txt` gets one line per `exit`/`_exit`, every SIGKILL/SIGQUIT/SIGTERM/SIGABRT sent through `kill()` or `syscall(tgkill)` (with a backtrace), and the reaper's `si_code`/`status` for each child. The game re-execs (CrackProof), so its pid in the log is the one `gk-gamehost` reports. CrackProof tolerated the shim. Remove the drop-in when done, because the shim wraps every `syscall()` call.

Dead ends on 2026-12-12:

| Suspect | Evidence |
|---|---|
| CPU starvation (the 2026-12-08 theory) | Exits came with box CPU pressure at 17–25 % and game pressure at 9–12 %. The agents slice was already `CPUWeight=idle` |
| gk-gamehost's watchdog killing it | `game.py` only scans `/proc` for the pid. The reaper shows a SIGKILL that no Wine or gamehost process sent |
| Memory / OOM / `ram-watchdog` (`/usr/local/bin/ram-watchdog.sh`, root, kills the biggest RSS at 95 % RAM) | `MemAvailable` was about 15 GB, and `journalctl -u ram-watchdog` shows no kill since 2026-12-04 |
| Phone session conflicting with the PC | The phone was off `adb devices`. Here the kernel SIGKILLed the game, which a server-side session check cannot do |
| Regression from `switch-backend.sh` relinking units | The units are the same files as before. The RTTIME clamp lives in the game's own PipeWire client and has been present since pipewire and xdg-desktop-portal started on 2026-12-04 |
| Game logs | `Player.log` stops at the title screen. `logs/app_log_*.log` is encrypted (`#A#…`) and has nothing near the exit |

## Unexplained exits (2026-12-08, probably the RLIMIT_RTTIME kill above)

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

## Master data in the client cache

Goal (2026-12-09): read cards, P items and exam rules from the client's own cache instead of [gakumasu-diff](https://github.com/vertesan/gakumasu-diff). **Not feasible offline**: the master tables are on disk but their keys are not. What does work is [tools/exam/mastercache.py](../tools/exam/mastercache.py), which tells which gakumasu-diff commit the client runs (docs/setup.md). Everything below was read from copies; nothing under `/media/gakumas` was written.

Layout, under the install (`/media/gakumas/game`) and the prefix (`<prefix>/pfx/drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas`, `<save>` below):

| Path | What it is |
|---|---|
| `game/octo/pdb/400/<revision>/octocacheevai` | Octo asset catalogue (revision 705100 on 2026-12-07), encrypted. Assets only, no master data |
| `game/octo/v1/400/<0-9>/<hex>/<md5>[.mp3]` | Octo asset cache: 5,666 entries, ~8.7 GB. Directory names are hex of ASCII names: `A…` asset bundles (4,652), `R…` raw resources (1,014) |
| `<save>/<MD5("master")>/<MD5(table)>_<md5>` | **The master DB**: one SQLCipher file per table, 309 files, ~60 MB. Every gakumasu-diff table name hashes to exactly one file and no file is left over |
| `<save>/<MD5("save")>/<MD5("app")>/*`, `…/<MD5("user")>/*` | Client save data (settings, deck filters, the produce exam state). `08 00 00 00 00 00 00 00`, a little-endian uint32 length, then AES-128-CBC ciphertext of JSON |

How the client gets master data (from IL2CPP metadata names and [vertesan/campus](https://github.com/vertesan/campus), AGPL, read only): each launch calls the `MasterGet` API. Its `MasterTagPack`s carry `FileName`, `FileSize`, `DownloadUrl` and `CryptoKey`. `MasterManagerBase` downloads changed tables, `CreateCryptKey` turns `CryptoKey` into a raw SQLCipher key (`PRAGMA key = x'…'`), and each table's rows are protobuf blobs (`select data from <Table>`). The keys live only in that API response and in memory.

Version: the client rewrites only the tables that changed. On 2026-12-09, 267 files dated 2026-12-07 18:10 JST and 42 dated 2026-12-08 12:15 JST. The 42 are exactly the 42 tables gakumasu-diff changed between `928da0de` (2026-11-27) and the pinned `1d29cc81` (2026-12-08 03:04Z), with no extra or missing tables. So the client ran master version `2d0c01b8…` (the commit message) = the pin. The client's own save records `_masterRevisionOnSaved` (a 40-hex id in a different scheme, `4ba8c354…` on 2026-12-08). Row contents could not be compared.

Tried, and why it failed:

| Attempt | Result |
|---|---|
| Static analysis of `GameAssembly.dll` (Cpp2IL 2022.1.0-pre-release.21, metadata v31, Unity 6000.0.77f1) | `.text` is 4 KB on disk and the rest is entropy 8.0: the code is packed (CrackProof) and only decrypted in the running process. Cpp2IL cannot find the code registration. Dumping the running process is off limits |
| Every metadata string literal and identifier (52k + 268k), raw and as MD5 / SHA-256 / MD5-hex, as a raw SQLCipher key on page 1 (expects `10 00 01 01` after decrypting, any reserve size) | No hit. The key is server-issued per table, not a constant |
| The same candidates as the save-file AES key (PKCS#7 padding test on the last block) | **Hit**: the key is the MD5 of a short ASCII string literal in `global-metadata.dat`. The IV differs per file (probably derived from the name), so the first 16 bytes stay garbled. Not kept as a script: no master keys are in there |
| Searching the decrypted save data, Unity PlayerPrefs (`user.reg`, `Software\BANDAI NAMCO Entertainment Inc.\gakumas`) and the rest of the prefix for `CryptoKey` / `DownloadMasterFileInfo` | Not persisted. Only `_masterRevisionOnSaved` and `_clientVersionOnSaved` (3.6.1) |
| Calling `MasterGet` ourselves, or reading the keys off the network or out of memory | Ruled out by policy (no interception, never touch the game process), not tried |

Side finding: the `user` save holds the current produce exam as JSON (deck, turn, play log), which could feed the live agent one day. Nothing reads it yet.

## Android ADB backend (`CPH2723` / `scrcpy-server v5.0.1`)

When `GK_BACKEND=adb`, `gk-gamehost` streams directly from a USB-connected Android device via `scrcpy-server` (`server/gk/gamehost/adb.py`), eliminating Xwayland, Weston, DW-Proton, and CrackProof CPU-starvation exits:

```
Android phone (CPH2723, 1216x2640, Android 16 / SDK 36)
  └─ scrcpy-server v5.0.1 (c2.qti.avc.encoder + c2.android.opus.encoder)
       ├─ H.264 Annex-B ──▶ browser viewers (passthrough, SPS/PPS prepended on IDR)
       ├─ H.264 Annex-B ──▶ persistent ffmpeg bgr24 decoder ──▶ 540×960 / 960×540 BGR buffer
       │                      ├─ /api/frame.jpg (2 fps OpenCV JPEG) & JPEG viewers
       │                      └─ $GK_DATA/gamehost-frame.sock (Unix IPC, ~5 ms median BGR grabs for Grabber)
       ├─ Opus 48 kHz stereo ──▶ browser viewers with audio on
       └─ Control socket ◀── AdbInjector (sub-15 ms touch/key, zero-fling wheel drags)
```

Key hardware & protocol findings verified on `3B163W00GNN00000` (`OnePlus CPH2723`, Android 16):

- **Physical display & cutout:** `1216×2640` (`19.5:9`, taller than `9:16`), density `560` (override `476`), top display cutout `insets=Rect(0, 135 - 0, 0)`, rounded corners radius `154`.
- **ColorOS top-center charging/battery pill (`y < 0.06`):** While USB-charging under `scrcpy`, ColorOS renders a dark top-center status pill (`⚡ 95%` / `96%` / `100%`, sometimes OCR'd as `967%`) in the cutout strip (`y < 0.06`) even over full-screen black-fade loading screens and between-week `notebook` transitions. `server/gk/agent/produce.py` (`_is_loading_or_transition_scene`) ignores status-bar/battery-pill elements at `y < 0.06` (and non-interactive `notebook`/`rotebook` transition art) when checking for blank/loading frames so Android runs do not trip the 4-frame `unknown_streak` stop.
- **Canonical `540×960` / `960×540` normalization (live `CPH2723` finding):**
  - On tall (`>16:9`) phones like `CPH2723` (`1216×2640`), Gakumas renders full-screen across the entire display with interactive UI spanning `y ≈ 135..2580`. Using `GK_ADB_CROP=auto` (centered `1216×2160` crop at `(0, 240)`) **clips top and bottom UI** (`Ver.`, `メニュー`).
  - **Recommended setting for tall (`>16:9`) phones:** `GK_ADB_WM_SIZE=1080x1920` + `GK_ADB_CROP=none`. `AdbDisplay` applies `wm size 1080x1920` on start (and `wm size reset` on clean shutdown), so Unity lays out native `9:16` with **zero clipping** and exact `540×960` (`960×540` landscape) geometry at 2× canonical scale.
  - **ColorOS `InputDispatcherExtImpl` `homegesture_displayid_0` touch dead band under `wm size` (verified on `CPH2723`, Android 16):**
    - With `Physical size: 1216x2640`, `Override size: 1080x1920`, and gestural navigation (`com.android.internal.systemui.navbar.gestural`), `dumpsys input` shows ColorOS's `InputDispatcherExtImpl` placing `homegesture_displayid_0` at `[0, 1855]–[1080, 1920]` in **logical** override coordinates while testing **untransformed physical** touch coordinates against that rect.
    - This creates a horizontal dead band across `x_norm ∈ [0.000, 0.888]`, `y_norm ∈ [0.748, 0.778]` (canonical `540×960` `y ∈ [718, 747]`) where `InputDispatcherExtImpl` intercepts and silently drops `ACTION_DOWN` in `logcat` / input dispatch before it reaches Unity — breaking both `MEMORY 生成` (`y_norm ≈ 0.762`) and every battle card tap/drag when `CARD_Y = 740`.
    - **Fix:** Running `adb shell cmd overlay enable-exclusive com.android.internal.systemui.navbar.threebutton` switches AOSP's navbar overlay (`navigation_mode=0`), **but** on ColorOS (`CPH2723`, Android 16) the vendor secure setting `hide_navigationbar_enable=3` can still keep `homegesture_displayid_0` (`[0, 1855]–[1080, 1920]`) active in `Input DispatcherExt InvalidRegion` even when `threebutton` is already `[x]`. `AdbDisplay.ensure()` now checks both `cmd overlay list android` (`gestural` → `threebutton`) and `settings get secure hide_navigationbar_enable` (non-zero → `0`) whenever `GK_ADB_WM_SIZE` is active (unless `GK_ADB_DISABLE_GESTURE_NAV=0`), and restores both on clean `cleanup()` alongside `wm size reset`. As belt-and-suspenders defense, `server/gk/agent/road.py` shifts `CARD_Y` from `740` → `760` (outside `y ∈ [718, 747]`), and `server/gk/agent/produce.py` (`_memory_generate_tap_points`) aims the circular `MEMORY 生成` button (`y_norm ∈ [0.697, 0.827]`, center `~0.762`) at its upper interior (`~0.729`) first and alternates to its lower interior (`~0.795`) on retry so neither tap lands in `y_norm ∈ [0.744, 0.782]`.
  - **`min_size_alignment=4` is required for exact `540×960`:** `540 % 8 == 4`, so scrcpy's default 8 px alignment rounds `540` to `544` or `536`. `c2.qti.avc.encoder` reports a 2 px hardware requirement and encodes exact **`540×960`** (portrait) and **`960×540`** (landscape; `ScreenCapture.java` transposes `crop` automatically on 90°/270° rotation!).
  - `GK_ADB_CROP=host-auto` remains available for capturing full-screen from scrcpy and cropping on the host while keeping inverse touch mapping exact inside `ViewportTransform`.
- **`scrcpy-server v5.0.1` wire protocol differences vs v2/v3:**
  - `writeVideoHeader()` writes only the 4-byte codec ID (`b"h264"`), NOT 12 bytes (`width`/`height` moved to session-meta packets).
  - Session metadata arrives as a 12-byte packet with bit 63 (`PACKET_FLAG_SESSION = 1 << 63`) set: `(flags_u32, width_u32, height_u32)` with zero trailing payload, repeated on every display resize/rotation.
  - Regular packet headers are 12 bytes (`>QI`): `pts_and_flags` (bit 62 = `CONFIG` SPS/PPS, bit 61 = `KEY_FRAME`) + `packet_size`.
  - Touch control messages (`TYPE_INJECT_TOUCH_EVENT = 2`, 32 bytes `>BBqiiHHHii`) MUST send `(screenWidth, screenHeight)` equal to the active `SESSION_META` video dimensions, and `(x, y)` in video pixel space — scrcpy's `PositionMapper` drops touches with mismatched dimensions and applies the inverse crop/scale transform on-device.
- **Zero-fling wheel translation:** `gk-actions` scrolls Unity lists using rapid `wheel` bursts (`dy = ±1`, 40 px/notch). `AdbInjector` coalesces rapid same-direction bursts (20 ms window), keeps drag endpoints inside `[0.08, 0.92]` so Android 16 system edge gestures never trigger, interpolates `ACTION_MOVE` every 12 ms, and holds stationary for **80 ms** before `ACTION_UP` so Unity's `ScrollRect` sees zero release velocity.
- **FFmpeg low-latency decode gotcha (dead end & fix):**
  - Passing `-fflags nobuffer` to `ffmpeg -f h264 -i pipe:0` causes `avformat_find_stream_info` to discard the first probed IDR keyframe (`27 KB`), leaving the decoder outputting **0 frames** until the next keyframe arrives (`2 s` later).
  - Fix: omit `-fflags nobuffer` and use `-avioflags direct -flags low_delay -probesize 32 -analyzeduration 0 -threads 1 -f h264 -i pipe:0 -fps_mode passthrough -f rawvideo -pix_fmt bgr24 -flush_packets 1 pipe:1` alongside `video_codec_options=i-frame-interval=2,repeat-previous-frame-after=100000` on `scrcpy-server`.
  - Passing `-avioflags direct` with `-f flv` fails (`Packet mismatch / Unable to seek to the next packet`) because the FLV demuxer seeks backwards 4 bytes; raw Annex-B (`-f h264`) works cleanly with `-avioflags direct`.

## Outing choices on X11

With 25 P-points during おでかけ, two 80 P responses still opened reward previews. Repeated taps on 街に出ようかと never confirmed it and triggered the loop stop. Perception reported both unaffordable buttons as `dim` and ライブに行きます as `secondary`. Use the detected button state to exclude dim responses, including during confirmation. The preview alone does not establish availability.

## Lesson downloads on X11

Starting a Vo lesson on 2026-12-12 produced four unclassified frames in a row. The first two showed `J一NO`, `53.00%` with `データダウンロード中`, then `76.50%` with the clipped `データダウロード中`. The final two showed `-NO` and `J-NO`. The old loop hit its four-frame stop. The log preserves text but no element types. Text-only matching misses the clipped spelling and a detected button can also disqualify a real progress screen. The loop now waits through these progress readings without tapping. The fragments alone remain ambiguous and use the normal unknown-screen budget.

## Lesson targets on X11

On 2026-12-12, a stopped download after W12 SELECT led the new run to call the lesson W1 with CLEAR 45 (also the last known HP). After W13 allowance rewards, the next schedule still read W13 and the handoff gave CLEAR 12, although the preceding turn display showed 280. On W16 the Vi schedule label omitted SP. The intro showed 455 and then 「PERFECT上限UP 710→800」, and the result showed +455. The schedule label alone would have selected 395/630. Check the brief intro and cap transition against the master tier. Lesson HP was often unreadable, so use the last known produce stamina when that happens.

## P-drink location and confirmation

The drink row moves between X11 and Android and compacts after a drink is used. Reusing a slot location can select a different drink. Testing the contour detector against four saved X11 lesson frames and one Android lesson frame found both held drinks in each. The Android midterm detail modal obscured the row. The modal itself shows the selected name and 使う or キャンセル, so read those labels before confirming.

The saved lesson and midterm HUDs show bottles, and the Android 初星水 detail shows the name twice (button and text) beside a primary 使う. A background tile cannot identify an open detail. The saved scenes and battle traces inspected on December 12 contain no verified 初星黒酢 or ほっと緑茶 selection sequence. The hand-copy row represents the remaining hand, so its order cannot locate a draw or discard card. Before enabling these drinks, obtain matching captures of the picker before and after selection, including pile labels, scrolling, duplicate names with different modifiers, the enabled confirmation and the resulting same-turn hand or held pile.

### Agitato Challenge and schedule reads (2026-12-12 JST)

The 17:26–18:54 journal had 12 未対応 lines, two per affected handoff. The 19:13–20:01 window added six, including W4 re-entry at turns 4 and 5. All were the exact master descriptions of はつぼし手鏡（紫） and 初星名刺ケース（橙）. The 0.55 match of the cap header to 美鈴からの贈り物 was a separate OCR issue. At 18:00:43 and 18:43:53 the opening status rows and `sim_before` agreed at 集中 7 with 12% and 集中 13 with 15%. The Challenge cap accounts for at most eight of the latter 13. These observations verify the totals, not the origin of every point.

The 18:00 ten-turn midterm was saved as `produce-final-1797066028`. The final preset replaced the correct T3/T5/T7 OCR and invented T9. At 18:43 the actual final had OCR 好調2タン and 集中+46, correctly replaced by 好調2ターン and 集中+4. No event produced a journal warning. Split older traces at final markers, since the 18:43 final shares the lesson file ending in 1797067443. Two early class confirmations in 082537 had week 1 with intervening card rewards. Segment 102424 opened on SELECT at week 2 after a guard stop. A confirmed class can therefore be lost by trusting just the week number or the current segment's last pick.

### Selected 授業 title flicker (2026-12-12)

In Agitato W2 the highlight sometimes erased both 授業 and SELECT from OCR. The only central button left was the explanatory bubble containing を消費 and 選択肢. Its classification as an event choice triggered a blind-confirm guard block. Keeping the schedule context and waiting for SELECT allowed the live run to resume. At 19:24:27 the controller found the white frame enclosing the tile picture above SELECT even though the label was missing. Tapping that picture advanced the existing selection.

### Lesson target after interruption (2026-12-12)

Agitato W4 showed the SP icon on the goal dial even though the schedule label read Viレッスン without SP. OCR took stamina 33 for CLEAR. W4 SP requires 85 to clear and 160 for PERFECT before the equipped +90 bonus. In the interrupted lesson the two numbers 164 and 134 on the dial were the gaps before and after a projected +30 play. A resumed lesson must use the full 250 target when interpreting that display.

### Legend SP lesson counter and preview, December 12

On the held W4 SP frame, the general exam crops read a phantom 1 remaining and treated a HUD numeral as a ranking score. The first trace row was already turn 8, and subsequent hands manufactured turns through 11. The earlier fixed lesson fallback missed the number under 残りターン数. It ran only after an empty exam read. The current reader detects the white goal dial and green stamina heart on each frame. The held frame shows 5 left, turn 4. The selected card shows 21 projected HP including a −2 cost. Deselecting confirmed 23 current HP and 0 shield. The first comparison stopped because it treated 21 as current HP. Clear has been reached. Selecting ステップの基本 changes the Perfect countdown from 164 to a projected 134, a 30-point preview. With a 250 cap, the actual score is 86. See the [offline check](setup.md#check-a-stopped-lesson-offline).

In W7 Dance, the third menu bar on a held 演出計画 frame had 76 bright pixels in a 26 × 4 box. Requiring 75% fill broke the inventory anchor. A 70% threshold retains all three aligned bars, the bag outline and its handle. Several orange parts of the illustration also passed the SELECT colour filter. Only a unique marker in the label band beneath the lifted card qualifies. This utility card showed a single remaining 90 and a preview HP of 17. Wait for deselection to read the actual values.

The orange floor and SELECT marker joined into a single shape on Dance turns 4 and 6. On turn 6 the merged 102 × 49 region failed the shape check. A second HSV range of (9,140,230) to (24,255,255) separated a 62 × 37 marker, six pixels from its OCR centre. A broader first pass remains useful for darker scenes. Applying the same shape checks to both masks rejects the short orange strip seen near a neighbouring card on turn 3.

The archived Week 13 活動支給 frame shows two glowing chests, but OCR saw only the heading, criteria, HP and P. The two reference crops come from the chest locks, identified as white vertical components near a 3:4 aspect with the lid and ribbon around them. Dark-outline matching on the normalized frame also located the gold chest after translation. The test rejects a blank frame and a foreground picker.

The Week 17 selected grid included the preview image as an extra card. The menu showed P 集中+ 40, P 好調+ 40 and パラメータ追加 70. After カスタマイズ, OCR put the three prices below their labels in separate boxes. The selected option added a second card with green パラメータ+6, a bracket and a separate −70 debit while the original balance stayed 270. A primary button colour alone does not identify the selected effect.

The W17 カスタマイズ実行確認 receipt had no 特別指導 heading. The old guard treated the exact P-point instruction as an unverified cost. The captured screen showed a 270P balance above the title, a −70 debit, the effect and 70 fee, then a 270 → 200 balance row. OCR read the cancel icon as メ. The source fixture retains the observed labels, kinds, states and bounding boxes.

In segment 162346, the W12 offer displayed あと5回. The confirmation said プロデュース中にあと5回 and included the limit, rarity, count and notification instructions. The old guard cancelled this request despite a matching count. Replacing that count alone in the archived scene still failed because the remaining lines were unfamiliar. The new guard recognizes that whole template. An unknown price or extra unrecognized text still blocks submission.

The earlier memory photo sequence repeatedly planned 次へ when only photo and storage controls were readable. An advance button can be missed because white-on-orange OCR has low contrast. The new check isolates the orange control beneath a matching heading, enlarges its text, and requires 次へ. The historical final photo pixels were unavailable, so the button detector was checked against synthetic frames, ambiguous pairs and actual transcribed labels.

W7 and W9 map scenes returned zero drink tiles despite visible icons. Matching the row immediately left of the detected inventory controls gave 初星水 on W7 and 初星水 plus 初星ホエイプロテイン on W9. On the W7 inventory popup a full-frame drink match falsely returned 初星黒酢. The toolbar requirement rejects that candidate. A partial map read cannot erase other known slots.

At midterm turn 4, a stage edge joined the first water bottle’s outline. Its contour measured 53 × 66, beyond the silhouette check. A circle search in the detected toolbar band recovered the rim even with the attached edge. Normal P図鑑 matching still verifies the drink. The empty cup has a distinct straw and outline. Normalized greyscale template matches of at least 0.66 count toward a complete row only when the three positions have the expected order and spacing. The Week 4 empty capture scored 0.70–0.82 for the three cups.

A W7 hand crop grouped two labels and a cost inside a narrower control. Its first computed segment ran backwards by 113 pixels. This reversed the hand order and put the right card beyond its visible edge. Returning the measured raw labels recovered centres at 190 and 352, close to the measured strip centres at 188.5 and 351.5. The same repair corrected another capture with a negative width of 52 pixels.

The W7 duplicate 眠気 title strips were both measured as RGB (79,77,86), the same colour as the single 眠気 labels in the W4 captures. Their dark background was classified as a dim button even though the art stayed bright. The full-scene label centres were about 76.5 and 200. The composite text parser estimated 129 and 243, near overlapping card edges. A T9 midterm play was confirmed by its trace and next score. No matching T9 screenshot is available.

W7 map OCR read the small SP badge above Vocal as 金. Looking for that text by itself would confuse unrelated labels. The badge’s white border, blue-purple upper half and pink lower half distinguish it from ordinary tile art. The same map placed 21.4% in a tall icon box and the other percentages in short text boxes. Their bounding boxes overlap within each row even though their centres differ.

On December 12 at 18:43:40 JST the final setup logged turn 11 as Da. The 18:49:33 action read Da 924%, then 18:49:41 read Vi 924%. Rejecting the number for Vi still allowed its colour label to overwrite Da. The only multiplier matching 924% was Da, also the scheduled type. Keeping it restores the original Vo/Da/Vi counts of 3/4/5.

The next W4 screen (19:53 JST) showed 4 turns remaining. Text OCR consistently omitted that white 4. Comparing its isolated shape with the existing in-game digit templates gave 0.901 for 4 and 0.172 for the runner-up. The anchored reader recovered turn 5, HP 21, shield 0 and 143 points (250 less 107 remaining). Use the same offline check with `data/produce/reviews/20261212-105104-t5.jpg`.

### Offer and training dialogs (2026-12-12)

The W16 reroll guard audit in 092213 shows スキルカード再抽選確認, キャンセル, 再抽選する and 獲得可能なスキルカードの候補を再抽選しますか？. The old setup classifier matched 獲得可能 and cancelled a memory picker. The W2 replay in 102424 shows 31/36 and 70 alongside the same header. Those are HUD values. A matching free count on the confirmation was not recorded, so this evidence alone cannot authorize a reroll.

W17 with 445 P exited to まだカスタマイズ可能なスキルカードがあります. The old log lacks the actual grid. On the archived 35_tokubetsu_shido frame, bare grid detection found zero cells while icon detection and catalogue matching identified eight upgraded cards. Evaluating those eight as a complete deck removed ten hidden cards in an 18-card replay. The filtered grid now preserves the rest of the deck and a blank first read with sufficient P cannot trigger exit.

The battle inventory shows separate 手札, 山札, 捨札 and 除外 headers. The bottom スキルカード tab gives the overall count. Recorded grid frames `bpile.png` and `bpile2.png` show 16 total, split 4 / 12 / 0 / 0. The grid toggle is sometimes read as 品 and sometimes has no OCR element. Locating the white capsule above the item tab found both. On nine recorded HUD frames the bag detector located the inventory beside three menu bars, including a vertical shift between screens. The earlier W18 recording had no raw pages or zone counts, so the 17/26 shortfall cannot be apportioned to scroll limits, recognition failures or exclusion.

### Unselected HUD and stat rewards (2026-12-12)

Deselecting ステップの基本 in W4 left five turns, 23 HP and 164 to PERFECT. The selected 21 HP was a forecast too. Segment 105104 rejected the old T11 trace and rebuilt at T4/8 with 86 points. Segment 105918 resumed at T5 with 143 points, then reached PERFECT 261 with 17 HP. The fade briefly resembled scenario selection. The following banner showed Vo 469 + 64 = 533, Da 190 + 66 = 256, Vi 346 + 165 = 511. At 20:04:31 the controller advanced via the observed Da line after comparing those totals.

The W5 transition at 20:05:09 used a legacy animation point. Both the animation and static HUD points have been removed. A header without a visible gift, animation without a button or screen without a positive target may now stop for lack of evidence. Keep the last frame and scene to improve recognition.

### Isolated baseline and shutdown record (2026-12-12 JST)

One Agitato Legend slot 20 run started at 19:15:06. The segment IDs under `data/produce/runs/` use UTC. Setup 101342 was followed by 101537, 102424, 104807, 105104, 105918 and 110428. From 19:47:35 the controller used an isolated Rust build from 1c46176 plus the class classification change, Python through 65737e9 plus the lesson recovery changes, and the 804c79c turn reader from 19:59. These segments used `GK_OFFER_REROLL=0` and do not validate the new deck ranker. Each temporary user service override was cleared immediately after starting the idle controller. Automation stopped at 20:05:35 on W5 相談 with 330 P and 23 HP. The standard idle actions service returned at 20:07:59 with no temporary environment or drop-in. The game and display were left running.

The held W4 SP frame and unselected W4 captures have the same bag and goal layout. Only the held one shows a white detail panel and orange SELECT badge. The DMM exam capture and two Road HUDs have a dark turn dial with a white numeral. The middle of the dial opens the turn schedule. The empty first lesson has no active status diamond. The status and schedule popup captures have their own close button heights. A fixed position would miss one of them. Use the offline battle control check in the setup guide after a layout or backend change. Missing ranking borders leave score unknown.

### W17 removal picker replay

Replaying `data/shots/produce/48_week17_delete_pick.jpg` with the icon detector and catalogue reproduced two invalid reads in a センス run. The icon identified as 待ち望んだ瞬間 scored 0.459 and belongs to アノマリー. Its visible cost was 2 while the master entry costs 4. The icon identified as 成長痛+ scored 0.466 and belongs to ロジック. No replacement identities were assumed. The original 20-tile test retains both observations. Only the 18 plan-compatible readings can populate its recovered deck.

The 16-deal direct final ranker assigned a gain of 1,179 to removing the spurious アノマリー card. Fresh 64- and 128-deal samples still preferred removing it, at +1,191 ± 133 and +1,014 ± 83 respectively. More samples cannot repair an invalid card identity. Regression coverage lives in `server/tests/agent/test_produce.py` under `test_week17_delete_pick_syncs_visible_deck_and_confirms_bottom_delete`.

### W5 shop before game shutdown (2026-12-12 JST)

After the idle controller reload at 20:46:50, the W5 shop still matched the 20:05 capture. No input, active session, queued action, stream, dialog or download was present when Game Host Stop was requested. At 20:55:30 the game process was gone, host state stopped and the console reachable. Display, compositor, gateway and controller remained up. Stop clears the host's running request and leaves the future crash-restart preference intact.

The preserved shop and friend captures are `data/produce/reviews/20261212-110428-{shop,friend,prestop}.jpg`. The W4 reward read 533/260/559 during the +30 Vi animation and the W5 schedule recorded 589 Vi. Two card artwork numbers read 38 and 11. They are not prices. Price tags sit underneath each detected tile. The saved images verify the two joined sale readings 100→70 and 50→35. The captured HP is 23/36.

The step-4 setup fixture shows 25.0 / 28.5 / 18.0% beneath separate Vo, Da and Vi values. The previous support picker can still show different rates or a merged preview (such as 28.5%+8.518.0%). Reading earlier setup steps as final growth is unreliable. The live reader requires the full confirmed row twice.

### Agitato shop confirmations

Both `20261212-reopen-w5_delete_modal.json` and `20261212-w13delete.json` in `data/produce/reviews/` show a P-point deletion prompt with no detected dialog element. OCR mixes background tile names with the preview and confirmation title. The W5 primary control reads `削除 LUU`. The displayed 330 → 230 and 420 → 320 are proposed charges. The subsequent shop balances remained 330 and 420 respectively.

In 163243 steps 8–9 the planned tile labels were 至高のエンタメ and ポーズの基本. The history cannot establish what the icons actually depicted. Steps 10–12 name タイミングの基本, including the upgrade receipt. The next shop read was 220 P after 320 P. The later 成功への道筋 reward at step 25 followed shop exit at 110 P. The saved deck still lacked its upgrade. See the [offline replay](setup.md#replay-the-w5-and-w13-shop-decisions-offline).

### Shop evidence across versions

The linked January 2026 W8 and W17 screenshots in the [Mao ledger](../about/hajime-mao-ledger.md) and the December 12 Agitato W5 shop show four drinks and four cards. Sale labels include 50→35, 75→52, 100→70 and 110→77 across those images. The controlled replay takes the displayed sale amount directly. The earlier W17 pair shows another shelf and a spent refresh indicator. The guide describes throwing drinks away at W8. The images alone do not establish refresh cost, disposal cost, whether an immediately discarded drink triggers acquisition, or the rule for generating future stock. The December master sets the normal drink capacity to three. The four-drink maximum and the stamina recovery field in ProduceSetting do not authorize a fourth slot or a shop refresh.

### W17 schedule transitions

The 20261212-092213 JSON history records 特别指導 as `consult` at step 107, SELECT at 108 and a new 相談 proposal at 109, all at 445 P. Guard entries 68–72 show the final countdown, the training hub exit and a warning about remaining customizable cards. The 20261210-185004 and 235505 histories also show 相談 → SELECT → 相談 at steps 47–49. A lingering schedule after confirmation is poor evidence for a new choice. These logs save individual action boxes and short summaries. Combining 107 and 109 tests parsing in either order but cannot establish that both titles were readable on one frame. A remembered P balance or a detached SELECT badge is insufficient to authorize a new decision.

### January Legend video evidence

[愛幸P’s recording](../about/hajime-video-ledger.md) cuts from a different memory preview into play. The opening stats and growth on the schedule agree with the winning run's growth rates. Reading the lesson counter during the growth animation undercounts the reward. The settled three-line reward reproduces all 15 gains with per-subject flooring. The final award changed from 120 per stat in the January data to 160 by May 16, which accounts for a 252-point difference in evaluation on a first-place finish.

### Agitato memory timing and overlapping ability reads

The December 12 memory details label the produce card 開始時に獲得 or 中間試験/1次オーディション後に獲得. Matching names alone confuses #54 and #172, both シュプレヒコール+. In #81 the first ability immediately below アビリティ appears again after scrolling with a different OCR spelling. The next two abilities stay in order. Counting the first line twice adds a likely spurious 15 Dance and misses the visible Vi lesson-end heal. In #4 the Da SP 60% Focus +2 spans multiple OCR elements and is missing from the resolved list. Compare the [raw and resolved evidence](../about/agitato-memory-review.md) before attributing an opening discrepancy to account bonuses. Neither the matching card names nor the starting totals identify equipped IDs directly.

### 特別指導 grid on 12 December 2026

At 23:39 JST the W9 grid showed 410P, six bright upgraded tiles and two shaded cards. Scene labels omitted every + and emitted only two generic badges. Trusting labels or badge counts lost options. The JPEG's bright tiles have near-white highlights and a small red cross with a gold lower stroke near the right edge of each detected square. The shaded pair peaks around half brightness, including an upgraded signature. Use tile-relative colour and component evidence, retaining the signature in the deck only. The partially clipped next row supplies no action targets. In run `20261212-143532*`, step 35 logged a null minimum and no evaluated cards. The journal records exit at 23:39:10 and confirmation at 23:39:14. This capture contains no actual option picker or payment confirmation.

## Post-midterm reward and lesson recovery on X11

On 13 December the first Agitato ranking showed 36,833 and first place with the orange 次へ omitted by whole-screen OCR. A single orange pill below ログ is an advance target only when a separate read of the pill says 次へ. The three メモリー効果 screens showed a named card tile below the heading. The P-item reward title was itself a rainbow primary button, and rejecting every primary label left the result visible indefinitely.

In W12 a play was selected at score 60 while the previous hit was still animating. Two later reads had the same hand, six turns, 23 HP and 128 points (190 minus 62 remaining). Recompute that decision on the settled score. An unchanged state with no preview can instead exclude the unavailable action for that hand. The inventory title also alternated between 所持スキルカード and 所持スキルカド. Recheck fresh panel evidence before switching and require a newer matching list read after the switch.

### Week 6 class card and passive rewards

In segment 135100 two different captures showed the same enabled 受け取る. Both previously confirmed 楽観的+ and counted it twice in replay. The next capture showed the title both below the tile and on a blue description strip. Parsing that strip as an event left the choice unresolved. The second reveal lost the tile name. The last frame before the stop showed conditional スキルカード獲得時 bonuses and no card offer. Treating those bonuses as a picker exhausted the no-action limit after three earlier waits. Loading and the Week 7 schedule were captured later. [Offline procedure](setup.md#replay-three-reward-transitions).

### Week 16 lesson drink banner

The archived `20261212-w16post` and `w16post2` observations show アイスコーヒー, 集中+3 and a clipped 獲得Pポ. Replaying the banner alone produced no action. In segment 165708, step 8 had already acknowledged 獲得Pポイント. Checking each capture separately hid a duplicate tap. Restoring the linked segment and delivering both in order now produces one guarded acknowledgment. The points input survives in the action log and guard audit only. The earlier lesson screenshot in the separate control has a different HUD and uses a virtual delivery time. [Offline checks](setup.md#check-unattended-produce-readiness).

### Week-12 score and temporary upgrades

When a lifted card would reach PERFECT, the large goal number becomes zero and the smaller number is the pre-play remainder. In the recorded case, a covered goal label made the same 64 remaining look like 126 points (190 clear minus 64) while lifting and 336 (400 Perfect minus 64) after lowering. The controller compares the remaining amount and unchanged turn before trusting fresh unselected readings. A split title on the raised card can corroborate a temporary upgrade only with a matching full tooltip, that card’s base in the deck, the geometric selection marker and SELECT, and exact flanking text fragments with the upgrade suffix. That temporary variant belongs only to the battle.

## Week 15 class dialogue

In the December 12 Agitato segment 164107, step 24 offered お金を『取る』から, 立つ鳥跡を濁さずから and Lastly（最後に）から. Three unmatched rows logged zero. The first answer's microphone was read as 日 and then 县. The guard audit at step 25 shows −8. Step 29 offered 始まりの合図, エキサイト and パンプアップ, step 31 awarded 始まりの合図+, and step 39 shows Vocal rising from 1161 to 1361. The reviews and shots archives lack the W15 preview pair. The receipt and subsequent HUD verify the chosen branch. Changes to other stats and HP include separate item effects.

The wordplay points to リーリヤ's トリ, story `p_story-event-001_kllj_school_009`. In the pinned ProduceStoryGroup and ProduceStepEventDetail tables, group `p_story-event-001_school_009` has four センス variants for the final phase. Only `event-detail-school-001-produce_006-plan1-final-02` combines Vocal +200 with a 好調 card selection. In that variant the second answer gives Dance +200 and a 集中 card selection for 8 HP. The third gives Visual +200, costs no HP, changes a non-trouble card into a different 集中 card and adds 眠気. These last two answers are inferred from the ordered suggestions. Neither was previewed in the archive. The 眠気 grant appears in `produceCardId` separately from the description and effect list. The phrase トラブルカード以外 describes replacement eligibility.

Segment 092213 step 66 has the same labels. Step 69 offered 準備運動, 天真爛漫 and 飛躍+, consistent with the 集中 selection in variants 05 and 08. Reusing the previous answer map would give incorrect rewards. Compare the current previews every time. The [offline audit](setup.md#event-preview-checks) reconstructs the two cases.

### Week 17 training counters and price evidence

In the Agitato review series `20261212-w17{custom,picker,selected,debit}.jpg`, the grid says カスタマイズ可能スキルカード あと2枚 and shows two distinct 楽観的+ tiles. The picker says 合計あと3回, with あと3回, あと3回 and あと1回 over the options. The 70 P selection still shows the same counters. Its confirmation lists one effect, パラメータ+6, and 270 → 200 P. The preview alone proves neither settlement nor the ability to queue edits. The scenario export gives 2 for both card-count fields. The extractor also defaults both to 2 if absent, so the visible 枚 matters. The master card cap is 3. Prices of 40, 40, 70 for successive levels of each buff and 70 once for added score are master forecasts beyond what the first menu displays. Never infer a second editable copy or a repeat control from the projected balance alone.

Both `20261212-w17after.jpg` and `20261212-w17second.jpg` show 楽観的+をカスタマイズしました and a single green level marker. Segment 174250 records one パラメータ追加. The animation still shows the old 270 and projected −70 behind it. This confirms the first customization only. Its obscured controls cannot establish the next balance, card count or repeat availability.

### Agitato consultation and training receipts

W13 segment 163243 exposed a 100 P error. The shop suggested 成功への道筋, the picker changed candidates, and タイミングの基本 received the paid upgrade instead. The later free conversion of 成功への道筋 is a separate event. The recommendation and debit need identity checks across screens. Cancelling only the modal was insufficient because the previous card remained selected.

W17 segments 170708, 171526, 171938 and 172349 show four separate stages. The selected 楽観的+ opens an effect picker. Selecting パラメータ追加 displays a 70 P debit and +6 on the result. The first 実行する opens カスタマイズ実行確認 with 270 → 200 and an independent second 実行する. This screen alone is evidence of a proposal. The former generic caution guard returned blind_confirm because it could not identify this training transaction. A button label match alone cannot establish the currency or selected effect.

### Settled Week 17 picker after the 70 P addition

`20261212-w17post.jpg` finally shows 200 P, a green level 1 on 楽観的+, the retained パラメータ+6, 合計あと2回, and both 40 P buffs with あと3回. パラメータ追加 is dim and marked カスタマイズ上限. This proves another edit is offered on the same copy. The individual counters exceed the total allowance, so the tighter limit governs. The inactive 実行する is not a debit dialog. OCR joined the dim option with its price and read a left arrow before the score effect. This frame does not show the grid's remaining card allowance or the next confirmation's actual OCR layout.

### Week 17 short option label

The real 200 → 160 P confirmation in `20261212-w17plus.json` shows 好調+ as plain text above 40 and the P symbol as its own text element beside the HUD balance. The longer 70 P パラメータ追加 had been classified as a button. Replacing its text in a test fixture did not reproduce this segmentation. Both dialogs show a separate primary 実行する. The 40 P proposal retains パラメータ+6 and 集中+1, with 好調5ターン. The proposal alone cannot establish a successful edit.

### W17 successful training overlay and next effect

Agitato 174250 showed 楽観的+をカスタマイズしました on top of the previous menu. The visible number was still 270 with −70, and the glow intermittently hid the effect label. Requiring a second reading of that hidden label caused a false stop. After acknowledging the success line in 174541 the game showed 200 P, the same card with パラメータ+6, 合計あと2回, and カスタマイズ上限 for the one-use effect. This confirms the three-level limit belongs to the selected card. In 175022 the next proposed charge showed 200 → 160, 好調5ターン, conditional 集中+1 and the retained +6. OCR returned 好調+ as plain text inside the receipt. Requiring an active button there failed. Only the execution control must be active.

### Matching trained cards to a hand

The W17 preview and debit show an added green パラメータ+6 on 楽観的+. The title remains identical to the other 楽観的+. The training position does not establish the hand order after a shuffle. The controller uses the detected detail panel and SELECT marker for a fresh effect read, and rejects unread lines below the supposed last plain effect. The W17 captures verify the purchase layout. An in-battle tooltip containing this specific addition has yet to be confirmed on the live game.

### Retained effect after W17 level two

Segment 180502 confirmed 楽観的+ 好調+ for 40 P and returned to 160 P. The same effect remained highlighted automatically. The game showed the current five turns and a six-turn result together with a 40 P effect price. The −40 HUD projection had disappeared. Segment 180739 opened a review with fee 40 and 160 → 120, still without a signed projection. The review text kept conditional 集中+1 and パラメータ+6. This behavior explains why the first two purchases alone could not establish a reliable rule for retained effects.

### 存在感+ payment in the second training slot

In segment 183019 the proposed 40 P edit leaves 80 P from 120. The field 好調消費0ターン disappears, while a white zero appears in the lower-right corner of the result card. Scene OCR omitted that digit and read the small blue icon beside 集中+5 as M. The 重複不可 line was still visible after スキルカード使用数追加+1. Neither an empty cost line nor a stray numeric reading on another tile proves a zero cost.

### The remaining card and an omitted zero

In W17 segment 181929 the first customized card reached its third level and remained above the list, dimmed. The menu showed 120 P and one other card allowed. Eight full tiles were present. The top preview was not a ninth candidate. The grid had reordered since the previous selection. Segment 182346 selected 存在感+. The preview and signed 40 P review remove 好調消費1ターン without printing the zero-valued replacement. The digit 0 is instead visible on the artwork, while 集中+5, the extra play and 重複不可 remain. Other OCR fragments included 31 on the art and M over a stat icon. A test on 39 tiles from 11 images detected only the two expected zeroes. The review template correlation was 0.993 and the previous one-turn card gave 0.403.

### Legend assessment and battle percentages

The 184231 Agitato run's pre-exam card shows Vo 1,488 → 916%, Da 1,390 → 977%, Vi 1,896 → 1,321%. Its transition OCR was empty. Two local reads of the retained image agreed. Battle HUD Vi is 1,982%, precisely ceil(1.5 × 1,321). The schedule in trace 1797101489 confirms all three 1,374%, 1,466%, 1,982%. The earlier schedule Vi of 1,866 instead predicts 1,964%. The 15% challenge buff is a further scoring effect. The first hand's ステップの基本 shows 337 points, matching ceil(ceil((6 + 8 Focus) × 1.15) × 19.82).

### W18 transition timing

On the Agitato final, the inventory verification timed out on a stale 12-turn HUD. The next independent read showed the complete 26-card grid. The schedule overlay also briefly hid all HUD fields after closing. Matching the same hand, 36 HP, zero score and 12 remaining turns required longer than the old five short polls. A five-second preselection drink timeout occurred before any input. The controller subsequently rechecked both drinks and confirmed only 厳選初星マキアート at that stage.


Two temporary final-exam enhancements had a visible upgraded tooltip despite truncated tile labels. Turn 5's ひと呼吸+ retained its base name on the tile. Turn 6's 思考の基本+ had no tile text and its selection label read SELEC. The colored enhancement badge overlapped the name strip. Exact master effect lines and selection geometry allowed the controller to re-evaluate these slots without upgrading the campaign deck.

The Agitato W18 opening showed coffee to the right of the macchiato. After the macchiato was consumed, coffee moved to the leftmost slot. The saved turn-three status overlay obscures the toolbar anchor, so a blank detection there cannot establish empty inventory. In `20261212-drinkobs-10554.json`, the title is アイスコーヒー and the corresponding tile is アイスコーヒ一. Both normalize to the same title. The scene shows 集中+3 and an enabled 使う. The earlier canceled turn-one detail was not retained, so the missing field at that instant remains unknown.

### Lingering Produce screens

A fresh read of the same Home button could previously send three entry taps before the loop detector intervened. A missing setup label, repeated receipt or ranking could instead hit the four-read no-action limit. The [delayed screen checks](setup.md#repeat-the-seeded-campaign-drills) introduce these faults deliberately. They exercise the recognized screen again after it settles, without granting another input on a lingering control. The clean and corrupted readings share the same underlying capture and do not establish live timing.

### Agitato setup and ending replay

On the archived W18 sequence, frame 11601 offers photo selection and 11602 requests confirmation. Neither proves memory generation. The first completion evidence is メモリー生成完了 on 11620, followed by the card detail on 11621. A repeated summary may show 次 or 次へ. After one authorized exit the controller now waits read-only for Home, which must have a later timestamp, no dialog, a Produce control, and Missions or Presents. The original recording stops at the summary. The following Home and the degraded reads in the [sparse replay](setup.md#run-the-sparse-campaign-replay) are explicit test inputs. An injected missing start control on the setup template exposed a fixed-point fallback. It was removed, and a repeated start screen now waits without resubmitting.

### Agitato delayed-read checks

The second campaign had five journal entries saying “the battle did not come back to a play in time”. W4 T5 lacked a turn digit, W10 T2 had a noisy hand, W10 T4 showed a status panel, W14 T2 had no recognized cards despite three visible labels and W18 T11 was unable to corroborate its hand during training verification. The final shield showed 12 while a clipped read yielded 2. On both T11 frames, the detected region contains two digits. Using the complete reading recovers 12 without padding a one-digit value. A later attempt saw two cards after 大胆不敵+ but tried to lift 楽観的+ at the previous three-card location. A fresh read of both visible titles corrected the displacement. See [offline tests and captures](setup.md#replay-delayed-battle-observations). The tests simulate fresh deliveries. They cannot verify future capture latency.

### Final hand observations

A temporary training-copy preview on T11 triggered a 10-second settle failure even after the HUD returned. In the next read the shield varied between 2 and 12 while both archived frames contained two full digits. After 大胆不敵+ moved the cards, the old three-slot location could miss a remaining tile. Reacquiring the complete two-slot row confirmed the trained 楽観的+. On T12 the other copy was verified as ordinary before 存在感+. The latter added one play and drew no new cards. Its score settled at 77,125. The narrow crop could return nothing even when the separate full frame read this score in the correct column.


The final retry prompted with a nominal ticket description, a free-use badge and 239 → 239 holdings, despite the request already being marked free. The game states that skill-card draw order and rival actions are rerolled. The initial exam opened on Visual, the retry on Dance. A stale ranking appeared briefly while the retry was connecting. The retried exam started with 36 HP and both drinks restored.

The retry also revealed two separate recognition cases. A five-card hand could hide the entire OCR tile while retaining a visible title prefix, effect lines and selection marker. This suffices to correct a candidate for reranking only. The status overlay could have two diagonal-cross candidates because a text glyph resembled the close control. With several weak candidates only a single high-coverage white disc and two complete diagonals can resolve the tie. An ambiguous pair still receives no input.


On retry turn 9 the hand contained an original 眠気 and generated copies. The generated card lacked the plan and rarity annotations while the title, cost, rules, single-use flag and all other fields matched. Treating raw object inequality as a training difference created a false stop.

### December 13 day change during the final result

At 05:00 JST, after the retry's last play, 日付変更 appeared over the 75,210 HUD before the ranking. The on-screen control was ×タイトルへ. TAP TO START blinked and was sometimes read with a decorative +. The title also displayed the version and publisher marks. The bilingual login-bonus heading was a verified way to advance. The reopening dialog still showed [Agitato]葛城リーリヤ, 初 Legend, week 18 of 18 and 1488 / 1390 / 1896. Reopening yielded the completed retry ranking, with no new exam. The landscape ending scene returned empty OCR for a prolonged interval. No empty-screen taps were needed.

The game showed **S and 13,607**. The grade was a large emblem and its text was missing from OCR. The saved run therefore retains a null rank field. The final summary's orange 次へ button was read as 次 next to プロデース履歴. Repeatedly waiting for the complete word did not improve that reading. Verified summary recognition and button geometry completed the exit. The final segment is `20261212-201257-初-legend-葛城リーリヤ_Agitato_`. The original records were preserved.

### Second Agitato campaign reward and lesson evidence

In the December 12 UTC archive, segment 101537 guard 13 shows the W1 trouble reward. The W10 trace 1797087333 opening has one 眠気 in 17 cards. Starting with a permanent copy as well as granting one for the class gives an extra card. Segment 155535 guards 1–3 show the three delayed memory cards before 160120’s item choice. Segment 164107 guards 15–17 show the W15 class picker with separate カード除去 and 受け取る. The W4 images 1797073489706 and 1797073494213 in `data/produce/reviews/20261212-101537-offers` show the same distinction. Neither removal nor the canceled redraw is a free decline.

The W14 result in 164107 guard 3 reads 1156 / 751 / 1688, consistent with 106 / 109 / 436 after growth. The score estimate alone cannot establish a Perfect. The [18-week replay](../about/agitato-simulator.md) separates these readings from the sensitivity to undated support events and to treating 絶好調 as 好調. The latter overpredicts W3 Visual by 32 on the reconstructed deck.

### Lesson resume after an extra play

In the Week 12 SP lesson the grid showed two cards in hand, thirteen in the draw pile and 22 total. The opening inventory had 21. Replaying the five observed plays accounts for a generated trouble card and places five cards in discard and two in exclusion. The replay predicted 134 points and the visible countdown gave 128. This mismatch makes the predicted score unsuitable for resuming play. The controller checks the original inventory separately from the current score and reads statuses after closing the grid.

In the Week 14 timeout trace a temporary second upgrade rendered 楽観的++ in the hand and lifted title. The next HUD shows the shield decreasing from two to one. The ordinary + rule in the older mirror would consume both points. The timeout replay checks the actual observed charge and hand change. It does not claim full simulation parity for temporary enhancements.

### W11 outing receipt check

The Agitato 20261212-091931 continuation shows `30/45 25` in the first guard summary for ライブに行きます, then 眠気, then `45/45 | 25`, a drink reward and a card-change picker. The surrounding campaign history establishes W11. This resumed segment alone incorrectly labels the week as 1. Both pinned late Sense menus support that unpaid path. These summaries do not identify which replacement family was offered. The pinned suggestion grants 眠気 separately from the change text, so reading the description alone would miss a card.

### Moving hands in the offline stress replay

The W4, W10 T2/T4, W14 and W18 timeout archives supplied five original hands for the movement test. Injected successive one-bucket shifts caused the old reader to return after the fourth still-moving observation on all five fixtures. The check now waits through continued motion, conflicting variants or changes in resources. Verified stationary partial reads can still recover a missing label. These perturbations test possible failure paths and do not establish their live frequency.

### Agitato midterm draw discrepancy

The T2 image `data/produce/reviews/20261212-reopen-w10t2.jpg` shows the player in sixth with zero points, 25 HP and 11 shield. The full-screen OCR omitted the player score. Both the last T1 decision and the T2 continuation in trace 1797087333 recorded zero. The T1 lift read 一発勝負, with the shorter alias 発勝負 in the hand. The following observed draw explains the 597-point simulation difference in the [worked replay](../about/produce-agent.md#finding-simulator-disagreements-after-a-run). A separate W18 reading fell from 63,984 to 77. The replay treats it as an unreliable transition.

### Setup boost ambiguity

The user confirmed that white checkmarks inside neutral gray boxes beside 使う mean OFF. Both historical captures `data/shots/produce/06_step4_confirm.jpg` and `06b_step4_unchecked.jpg` show that state. Neither their filenames nor the unchanged pre-start inventory of 54 each proves this on its own. The two OCR labels alone omit the state.

For monitored setup, `server/gk/agent/boost_evidence.py` anchors the search to both OCR boxes, finds distinct aligned light square components, and verifies both inner color and white checkmark shape against `server/gk/agent/refs/setup/boost-gray.png` from `data/shots/screens/pr-reg-4b.png`. The subdirectory avoids global icon discovery. The original two setup frames passed and four intervening modal captures were rejected. Colored negatives are synthetic. No live selected-state capture was available. This check neither taps nor changes either control.

The slot 20 memory picker can close after a tile preview instead of waiting for a separate 決定. In the December 13 setup a later stale tile press landed on the Challenge explanation. The controller must require the picker page and list anchors again after each preview, before continuing its search. This is independent of matching and validating a memory's title.

### Selected memory tiles

A memory tile with orange corner brackets can close the picker when tapped again. In the December 13 monitored setup, a preselected tile was accepted before the requested memory was verified. The picker now reads the orange ring against the current whole tile and skips it. Archived 20261213-sup-after.jpg detects one selected tile out of six. The 110514 scene-026 image ranks 存在感+ first and also detects it as selected.

### Delayed Produce image receipts

In segment 110136 on December 13, several unlinked PNGs had modification times just after observations missing their image links. This timing is consistent with delayed writes but does not prove individual frame identity. The 75 ms deadline could expire while the encoder continued in the background. Replaying the archived AP setup with a 130 ms injected delay reproduced the condition. Full mode now waits up to 600 ms for the same request. The supervised AP check still requires the exact scene timestamp and image digest. Never pair old PNGs by filename order or modification time.

During the December 13 Dance setup the bright orange Next on the idol page was missing from the full OCR, but readable from the detected button. The memory-rental prompt showed the same failure. The empty friend rental cell showed a white plus even while OCR classified the background as dim. The corrected setup recorded 100 → 80 AP with both gray boost controls off and both inventories at 54.

In week 1, a confirmed whey receipt appeared above a dialogue, causing an event-choice classification. Its exact title, effect, prior confirmation and current inventory resolved the receipt. A school preview concatenated its second and third lines in reverse order; without layout-grounded parsing, the controller leaves the unreadable choice unresolved and waits rather than permuting fragments. In week 2 a support reward and two skill selections all used similar rainbow banners. Both the tile caption and the lower banner can look like buttons. Only the title below the whole tile is an acknowledgment target.

On December 13, segment 114313 step 58 showed スリリング already in the deck. The title strip looked like a primary control and 授業終了時 suggested a P-item reveal. Waiting for a canonical item name stalled this passive screen. The effect line was visible. Step 15 shows that 選択時 inside a passive effect describes a trigger, while 選択してください asks for a choice.

The December 13 W8 shop receipt (114945 scene 176) grouped 視線の基本 and its effects into a single secondary button. Searching text alone missed the title. A matching tile above the question belongs to the faded picker and cannot establish the debit target.

December 13 W9 segment 115841 showed レッスン中1回 below エキサイト+ effects. The master stores this restriction separately from the effects. Counting the restriction as an extra effect incorrectly rejected the selected card.
The December 13 W9 picker (120342) read パラメー 40 タ+ as one control. An exact label reconstructed around its single matching price is valid in that option column. A conflicting price still blocks the review.
W9 120505 recognized the static settings hint as 「メニュ>設定」からいつでも変更できます。 The typed Rust guard recognizes this exact static footnote. The unchanged Rust check still rejects a wrong projected balance.
Segment 120658 classified the P icon as a secondary control sharing the HUD background. Its detected column abuts the signed amount, contains the balance baseline and ends above the payment heading. A displaced control is rejected.
On the second card in W9 (122850), OCR merged 重複不可レッスン中1回. The menu accepts this exact pair as restrictions outside the printed effects.
The same preview in 123101 read 一発勝負+ as -発勝負+. Only this exact title spelling is normalized. Both the selected and preview card tiles must still agree.
The long effect description in 123300 extends below its artwork. The original level check now reads through the detected combined restriction line before the next preview.
In 123424 the orange generation icon read as û between 位置に and 生成. The comparison normalizes only this complete phrase and requires the full ordered effects.
The W9 一発勝負+ receipt (123527) wrapped 生成 onto the next line and merged its two restriction labels. The controller joins these specific adjacent text fragments and splits the two words for both receipt checks. The detected tile alias 発勝負 requires the full matching 一発勝負+ title.
A full-HP drink warning in 124035 prefixed Pドリンク詳細 with a middle dot on the dim detail sheet. Both spellings identify the detail only when the drink name is independently matched.
The W10 124853 card inventory took more than ten seconds to produce a fresh OCR read after switching to list mode. The controller now allows thirty seconds for a new matching list without a second toggle.

A checked decline control without named drink tiles does not identify which drink is offered. The cropped `47_pdrink_3pick_full.jpg` OCR case now waits for named tiles with either a full or empty inventory. It cannot justify a blind first-slot selection or an automatic decline.
W10 T1 segment 125245 printed 大胆不敵++ after temporary reinforcement. Full-frame exam slot alignment now uses the same known + variant as the card strip when ++ has no independent rule. A base-card disagreement still blocks alignment.
Segment 125819 rejected stale SKIP reads for five seconds after playing a card. The fresh-scene wait now permits twenty seconds, still requiring one enabled SKIP with no dialog.
W10 Legend comparison in 130306 failed after a fresh observation. Detector tile order can vary on an unchanged screen. The controller compares the sorted set of unique canonical card names, then uses fresh tile positions. A missing or different offer still invalidates the comparison.

W10 segment 133205 showed 最高傑作 twice on a single card reveal despite an unnamed tile. Both visible names and the restriction line below them identify the reveal.

The title on the card in 134618 was itself classified as a secondary button. Its width relative to the detected tile distinguishes it from the wider repeated title beneath the card.

On the first map after midterm in 134757, whole-frame reads alternated between missing Dance and 450. Both missed Vocal. Re-reading each missing column above the detected caps using growth-row spacing recovered 440, 450 and 1404 on both frames.

In 135807 the full map read Dance as 150 instead of 450. A value below the previously observed stat now triggers the same anchored OCR check as a missing number. The saved pre- and post-comparison frames both yielded 440, 450 and 1404.

In [Wave 76K](waves/wave-76k.md), saved 20261231 schedule frames showed the same extra digit across repeated reads. In run 000427 the Dance icon box read `1689` over a visible 689, and in 004249 the Vocal text box read `1903` over 190. Rereading above the detected cap labels recovered the displayed numbers on all five affected images. In 231434 the recorder omitted the W16 schedule, so the exact glyph behind the tracked 1808 is unknown. The last class result shows 808 and the next map shows 926. Repeated full-frame agreement alone is insufficient for such a jump.

Supply segment 141712 kept a dim 受け取る behind the 烏龍茶 receipt. The following dance bonus briefly exposed the previous drink choices. The controller checks the confirmed inventory and effect text before acknowledging the receipt and waits through the bonus.

In 144110 the card reveal showed 大声援+ twice and then displayed the preceding offers behind a support stat bonus. A single card with two identical matching titles and a preceding confirmed acquisition is one receipt. The controller waits through the subsequent bonus instead of running another comparison.

In the W12 lift ending 1797174397488134743 the trained エキサイト+ tooltip read 好調2夕. Both enlarged crops anchored to the detected fragment recovered 好調2ターン. Conflicting digits or missing agreement still prevent using that copy.

W12 segment 150522 showed 開始する between schedule confirmation and the brief reappearance of the same lesson without its SP badge. The controller checks the exact confirmation action, week and timestamps and preserves the original SP selection.

In W12 segment 151026 the dim 最高傑作 vanished from alternating hand reads. Higher contrast on the detected hand row recovered the missing title on three saved frames. The controller requires agreeing consecutive reads before resuming decisions.

W12 segment 151548 showed 眠気 at the start of a four-card hand. The strip detector shifted every center right. If the strips disagree, the controller can instead use a complete row of distinct full-frame title positions matching all rack identities. The local regression uses the 20261213-151548-w12 image in produce/reviews.

On resuming W12 the limited deck biased the reader toward an upgrade absent from both printed labels. For mismatched strip centers, matching base identities and two exact OCR readings can locate the printed variant for a separate lifted-card verification. The regression now checks both the full catalogue and the recorded 1797174374 deck.

After the W12 perfect lesson, 152543 split アイスコーヒー into アイスコー and ヒ. The receipt requires adjacent fragments, the exact 集中+3 effect and the preceding points receipt in the same week.

In W14 segment 153057 the 初星スペシャル青汁 effect wrapped across two lines and the drink pictogram sometimes prefixed the title. Matching the entire effect in vertical order and the prior points receipt prevents a stray tile behind the reveal from triggering a new campaign comparison.

Segment 155923 additionally rendered the card creation pictogram as û in 札に生成. The split-effect check normalizes only that phrase before comparing all characters against the master.

W15 segment 160341 returned the separate −8 stamina badge as part of the class tooltip. The reader excludes that dim badge only when it sits on the selected answer and the remaining preview matches a master effect with exactly that stamina cost.

The W16 hand in 161225 produced a second ring-and-heart pair inside the cards. Candidate dials must fit the associated hand row on screen before the uniqueness check. The saved W16 frame then gives four remaining turns.

Segment 162330 merged two adjacent card titles into one box. Enlarging the detected rack at two scales separated the words. The reader checks the same base identities and requires an independent matching full-frame read before using any title positions.

The raw 162953 HUD included an extra rainbow badge that made the number of OCR boxes equal the number of hand cards despite the merged title. A multiword box can now trigger the independent enlarged row check even with matching counts.

The W16 post-lesson receipt in 163347 rendered the drink icon as 近. Verify the remaining exact drink title and matching 体力回復6 after the recorded points acknowledgment.

W17 segment 172035 showed a bottom inventory strip classified as an empty dialog below the exchange button. The shelf preview also revealed an upgrade missing from the original title. Read four independently located prices and the plus badges on their own tiles. Reject an overlapping dialog or any discrepancy in balance or selected slot.

On final exam T1 segment 173935 the card row was visible in both recorded unselected frames after a preview but missing on the next capture. The controller may reobserve the row before a lift. A drag still requires a fresh named card read and the lift still needs title verification before play.

The final result in segment 174435 omitted 合格. A visible 3rd marker aligned with the idol name, points and log control agreed with the completed trace and all four visible rival totals. The original inventory scan merged two identical starting cards, while multiple full HUD reads and the linked continuation independently accounted for both.

On the Agitato final retry (trace 1797184681, turn 4), the surviving エキサイト+ has a second blue plus in the hand. Both hand OCR and the lifted-title journal reported エキサイト++. Treating this as a different card removed it before ranking. The suffix alone cannot distinguish copies. Require the full master edit in the lifted preview. The archived turn-four hand has no tooltip, so the effect check uses the earlier saved lesson preview with the suffix replayed.

The December 13 Agitato final retry (trace 1797184681) showed three cards in hand, 19 in 山札, zero in 捨札 and four 基本 in 除外. The live mirror had flattened all 26 into the draw pool after skipping start effects. The verified scan already reflects the item, so replaying all start effects would risk applying other bonuses twice.

In 175615 T4 the right edge of 至高のエンタメ showed a dash and the 鳴り止まない拍手 icon included part of the artwork. Use the unique matching rack variant for the former and require the latter to overlap the row and match its own tile. Preserve the separate title and effect checks before play.

At 180915 the local reader emitted icons instead of tile annotations for two overlapping labels. A same-row neighboring control now corroborates icon width, spacing and baseline. A missing upgrade mark on 至高のエンタメ can resolve only to the sole matching deck variant, with the exact ordered rack still required. The actual saved T4 frame and retry deck reproduce the collision and the corrected binding.

The 182013 T4 lifts for エキサイト++ display スコア+13 instead of the permanent +10. Only the complete printed +13, 絶好調6ターン and 好調2ターン combination with the exact training receipt identifies that copy. This fixes preview identification only. The permanent custom rules still value the unmodified score component at 10.

At final T9 the ordinary エキサイト+ had a centered icon box straddling the preview top seam, and 4ターン read as 4タン. The controller accepts only a matching title over that seam and still checks every effect and the blank tail. Tests cover both the ordinary T9 and the customized T4 copies.

At T9 the neighboring middle labels were recognized as plain text instead of buttons. They now corroborate an extended icon only when their lower edge agrees and spacing matches a card width, with the same complete rack check.

### December 13 final exam reconciliation

The retry trace ending in 1797184681 contains separate OCR boxes for the digits in
`2 3ターン`, `2 2ターン` and `2 1ターン`. Searching for the last number before タ
reduced them to 3, 2 and 1. Join adjacent digits before the unit and reparse the
saved line on replay. Known titles anchor the popup column. Conflicting pages
invalidate a reading. After the opening, the mirror already includes card costs,
gains and turn ticks. For an established nonzero counter, a discrepancy larger
than one needs a unique matching caption in the HUD and popup. A whole-column
OCR pass returned no text on either closing frame. Read enlarged captions
separately relative to the detected dial on the frame before the popup.

The two closing HUDs are in the December 13 evidence segments starting at 174435
(hud-072.png) and 183731 (hud-025.png). With the prior actions replayed, the first
shows 集中 67 and 好調 65. 最高傑作 spends five turns and takes 146,795 to 207,892.
The second shows 77 and 102 and takes 282,232 to 388,906. The trace alone lacks
some observed counters. The regression supplies the transcribed closing rows and
checks them against the archived images before applying the card.

At a verified opening, install the stage at turn zero and run the engine's first
turn once, preserving freshness and trigger counters. Restore scanned piles and
observed HP. The retry starts with 集中 13, 元気 2 and 36 HP. 静かな意志+ leaves 34 HP.
A mid-battle scan uses persistent Challenge effects and replay when available.
Never infer a missing opening duplicate from generated cards in a later inventory.

A lifted card whose location drifted needs a matching battle HUD and a detected
dismissal target before deselection. Two stable mismatches exclude the title for
that decision. More than four mismatches in one turn stop recovery. For drinks,
a refusal before 使う allows replanning. Once 使う is attempted, require a complete
toolbar showing the expected remaining copies and verify changed status counters
before publishing the trial state. An unresolved spend stops the controller.

### Step-4 boost heading flicker

In monitored setup segment `20261214-155511` (`4.開始確認`), full-frame PP-OCR read `獲得量上昇` on `scene-081.png` (`seq 217`), then misread the same box on the next frame (`seq 219`, over the animated 3D background) as `獲得量止昇`. Because `fresh_recorded_setup` only checked timestamp, image digest, and run ID on the very next frame, `supervised.start_hold` saw `獲得量止昇` and stopped cleanly with `"boost item panel not verified"`. `fresh_recorded_setup` now keeps waiting within its 20 s timeout while on `final_setup` until an observation also satisfies `supervised.boost_heading` (`獲得量上昇` + `アイテム` or `獲得量上昇アイテム`, no dialog), preserving strict exact-heading and gray-tick boost verification in `start_hold` without aliasing misread kanji.

### Dimmed event button kana-size flicker

In Week 1 segment `20261214-160357`, after previewing choice 0 (`飲み物買っておきました` → `特定のPドリンクを選択して獲得`), PP-OCR read the newly dimmed choice 1 button (`今日のレッスンメニューです`) as `今日のレッスンメニユーです` (`ユ` vs `ュ`). Because `crates/gk-produce/src/event.rs` compared `prev.labels != review.labels` with exact string equality, it flagged `"Event or selection changed unexpectedly"` before saving choice 0's tooltip. `event::label` now folds Japanese small kana (`ァィゥェォッャュョヮヵヶ` and hiragana equivalents) to full-size kana solely for event-continuity matching, while keeping full-text effect/tooltip parsing and distinct-label mismatch checks intact.

### Week 1 terminal cold-start challenge items and growth OCR

In Week 1 `drink_pick` (`20261214-164612`), no in-battle P-item inventory scan has happened yet (`state.items` only holds the idol's starting item `天性の才能`), and `step4_confirm` growth percentages sometimes carried a single leading arrow-icon glyph (`公28.9%`, `A20.1%`) alongside `[Agitato]`. `terminal.setup_for` now accepts empty pre-battle Challenge lists only when the campaign's `start_produce` step verified `challenge_empty_slots == 0` (while still rejecting any observed Challenge item mismatch), `terminal.comparison_inputs` omits `growth_pct` until `growth_reading` is observed so `terminal.rs` falls back to `formation::restore_setup`'s exact loadout rates, and `growth.observation` allows `[card_name]` and at most one leading icon glyph on `%` readings while preserving alignment and rate bounds.

### Event button left-icon prefix drift

In Week 1 class `event_choice` (`20261214-165414`, `seq 88`–`106`), PP-OCR read the colored subject pictogram to the left of `負けないアイドルにする` as `ß` before tapping option 0, then dropped it (`負けないアイドルにする`) or read it as `』` (`』負けないアイドルにする`) on the dimmed button afterward. `crates/gk-produce/src/event.rs` now trims `日`/`县`/`亀`/`」`/`』`/`ß` in `event::label` and uses `common_label_suffix` (`rem <= 2` differing leading glyphs on either side, trailing suffix `>= 4` chars covering at least half of the longer label) to verify continuity and converge `review.labels` to the icon-free suffix while preserving per-menu distinctness and rejecting shorter or content-changed labels.

### Multi-line event tooltip row ordering

In Week 1 class `event_choice` (`20261214-172603`, `seq 36`, `scene-008.png`), the preview bubble for option `[2]` (`ケアを万全に`) wraps across three lines (`ビジュアル上昇+100` / `トラブルカード以外のスキルカードを選択し` / `て異なる集中関係のスキルカードにチェンジ`). Because the third line began 1 px to the left of the second line, `vision._segments` — which previously sorted all enclosed text fragments strictly by horizontal `x` — emitted line 3 before line 2, splitting `"を選択して"` cleanly out of order and causing `parse_event_choices` (`cy = 0.4365 < 0.46`, no tooltip marker) to drop the bubble.

- `server/gk/agent/vision.py` now uses `order_reading_rows` inside `_segments` to cluster enclosed fragments by visual row (`row_tol = 0.6` line height) and sort left-to-right within each row, joining multi-row containers in reading order instead of horizontal column splitting.
- Because the live `gk-ocr` helper runs separately over `GK_OCR_URL`, `server/gk/agent/produce.py` also adds `_reread_event_tooltip`: when `_scout_live_scene` hits `event_choice` with `wait_event_effects`, no `planned_tap`, `parsed.selected_choice` set, and a unique wide tooltip `button` above the options (`state != "primary"`, `bx < 0.25`, `bw >= 0.45`, `bh >= 0.07`, `0.32 <= cy <= 0.54`, effect keyword present), it captures one frame and re-reads the cropped box (padded by 24 px `BORDER_REPLICATE`, sorting returned `text`/`button` lines with `vision.order_reading_rows(..., row_tol=0.5)`) at `scale=1` first and, if `planned_tap` remains unset, retries once on the same frame at `scale=2` (`cv2.INTER_CUBIC` upscale before padding).
- This `scale=1` -> `scale=2` fallback resolves Week 3 `おでかけ` (`20261214-193349`, `seq 33`): even though `"を選択して"` still appeared in the scrambled rows so `choice_tooltips` was already non-empty (and a `scale=1` crop dropped characters into `"を選択て"` / `"スキルド"`), the 2x padded crop cleanly read all three lines (`p_s_e_s-event-detail-produce_006-activity-early-plan1-get_lesson_buff`, `score=48.0`) while offline `scout_scene` preserves strict rejection on pre-scrambled or garbled fragments.
- When an `event_choice` tooltip wraps to four lines (`20261214-194115`, `seq 28`/`seq 32`), the flat bubble exceeds `vision._button_sized` (`area > 0.12 * W * H` and `rh > 4 * h + 30`) so perception emits four ungrouped `text` elements above `min_choice_top` instead of a `button`. `parse_event_choices` (`crates/gk-produce/src/screen.rs`) now runs `assemble_loose_event_tooltip` whenever `tooltip_indices` is initially empty on a uniquely selected menu, clustering non-badge `text` lines between HUD `/3000`/`13000` caps (`y >= 0.32`) and `min_choice_top - 0.015` into visual reading rows joined by `" "` when tooltip markers or effect keywords match, and `_reread_event_tooltip` (`server/gk/agent/produce.py`) falls back to the padded union box of those loose `text` lines across the `scale=1`/`2` retry loop when no wide tooltip `button` is present.

### Top-bar stamina slash misread on `week_schedule`

In Week 3 `week_schedule` (`20261214-173638`, `seq 385`, `scene-104.png`), PP-OCR read the green-outlined top stamina pill `35/45` (`[0.4093, 0.0365, 0.1926, 0.0323]`, directly above `110`) as `35145`. Because `parse_week_status` saw `stamina=None` while `update_from_week` kept Week 2's carried `stamina=40`, `terminal.activity` ran a 60 s W3→W18 comparison with `stamina=40`; when `seq 389` (`scene-105.png`) read `35/45` after calculation, the post-simulation `fresh=True` cache check aborted with `"campaign inputs changed during calculation"`.

- `server/gk/agent/produce.py` (`_reread_week_stamina` via shared `_reread_crop_text`) now upscales the single top-center stamina candidate (`2×`/`3×` cubic with 24 px `BORDER_REPLICATE` padding) and re-parses when `ws.stamina` or `ws.max_stamina` is `None`.
- Both `produce.py` (`scout_scene` weekly `outing`/`allowance`/`consult`/`rest` branch) and `server/gk/agent/activity_schedule.py` (`plan`) now enforce `growth.incomplete_schedule_hud` (requiring `ws.p_points`, `ws.stamina`, `ws.max_stamina`, empty `stats_suspect`, and `growth.corroborated_stats` whenever stats or validated growth are present), holding cleanly (`wait_activity`) instead of running terminal simulations on stale carried-over HUD values. `server/gk/agent/terminal.py` also logs `trial.week`/`trial.total_weeks` during simulation progress updates.

### Confirmed `week_schedule` closing transition fade-out

After `confirm_selected` taps a pre-midterm schedule tile (`20261214-180236`, `seq 20`/`seq 22`), the closing `week_schedule` plays a ~2 s confirmation animation (`seq 26`, `scene-006.png`) where the `SELECT` badge has disappeared and the unselected tile is blurred/fading (`活動支絲`). Because `produce_play` only waited `SETTLE_MODERATE_S = 0.80`, the next capture saw `week_schedule` again, re-ran `terminal.activity`, and failed post-calculation when `おでかけ` finished opening (`素敵なお仕事` P-item popup, `seq 30`). `ProduceState.week_confirm_pending` (transient, unserialized) now records confirmed pre-midterm `week_schedule` dispatches in `produce_play` and holds subsequent same-week `week_schedule` frames as `wait_activity` (`waiting for confirmed schedule action to open`) until a non-schedule/non-unknown screen or a newer week arrives.

### Right-corner static option badges on `おでかけ` `event_choice`

In Week 3 `おでかけ` (`20261214-181349`, `seq 42`), each choice pill carries a small top-right corner badge (`P -80` at `[0.7926, 0.5000, 0.1352, 0.0354]` `dim`, `トラブル追加` at `[0.7333, 0.6615, 0.1944, 0.0281]`). When wrapped as a `button`, `crates/gk-produce/src/screen.rs` (`parse_event_choices`) misclassified `P -80` under `has_left_aligned_pill && b[0] >= 0.25` as `choice_tooltips[0]`, tripping `event.rs` (`Preview without selected answer`) before any option was selected. `parse_event_choices` now holds non-primary narrow right-edge badges (`0.44 <= cy <= 0.78`, `x >= 0.58`, `w <= 0.35`, `h <= 0.055`) aside and only forwards a numeric cost pill (`-N` / `P-N`) aligned with `selected_choice` so `_separate_class_cost` in `produce.py` can still verify exact `stamina_cost` / `p_point_cost` against masterdata (while excluding unselected-row pills and non-numeric `トラブル追加` badges).

### Shared digit-strict OCR similarity (`screen::ocr_similar` / `ocr_close_label`)

Ad-hoc small-kana tables and hardcoded leading-icon character trim lists in `crates/gk-produce/src/event.rs` and string-literal pairs (`活動支給`, `特別指導`/`特别指導`) in `screen.rs::classify_week_option` are replaced by two shared, digit-strict helpers in `screen.rs` backed by `resolve::fold_key`: `ocr_similar` (exact ASCII digits, exact folded match for `< 5`-char strings, 1–2 character Levenshtein tolerance for longer choice labels) and `ocr_close_label` (exact digits + 1-edit tolerance for whole `>= 4`-char schedule tiles such as `活動支絲` → `活動支給`, while rejecting non-tile titles like `特別指導開始確認` and keeping short 2-char buttons/numeric counters exact). Preview continuity in `event.rs` uses zero-edit `resolve::fold_key` equality so kana/width drift continues without masking semantic edits such as `集中` ↔ `好調`.

- In Python, `server/gk/agent/supply.py` (`effect_matches`, used by `supply.drink_effects` / `_lesson_drink_receipt` and `training._preview_matches`) now replaces its single-character Latin diacritic regex with digit-, sign-, uppercase-ASCII-, and CJK-kanji-strict bounded Levenshtein similarity (`d <= 1` for `<= 8` chars, `d <= 2` and `SequenceMatcher` ratio `>= 0.80` for `>= 9` chars), resolving dropped katakana OCR variants such as Week 4 post-lesson drink reveal `20261214-204631` (`スキルカド使用数追加+1` / `スキルド使用数追加+1` → `スキルカード使用数追加+1`) while strictly rejecting digit (`集中+4`), sign (`-10`), rarity (`SR` vs `SSR`), and kanji (`手札に追加` vs `手札に生成`) changes. In `produce.py` (`produce_play`), when `opening == "unknown"` on an interrupted non-`dry_run` resume with a recent reward input (`_last_reward_input`), up to 3 fresh `r.scene` frames (`timeout=5`) are polled before aborting on an unverified receipt, absorbing 1-frame multi-character transient PP-OCR drops such as `20261214-205550` `seq 6` (`スカド使用数追加+1`).
- In `produce.py` (`_reward_line` / `_matches_banner_title`), the hardcoded `.lstrip("©Ⓟ☆★")` filter on primary item/card reveal strips is replaced with general 1–2 char leading-icon prefix tolerance plus `supply.effect_matches` similarity, resolving pouch-icon OCR prefixes such as Week 7 `20261214-215538` `seq 90` (`äとうちょーのきろく` → `とうちょーのきろく`) while rejecting mismatched items, action suffixes, and `+` changes.

### 05:00 JST daily rollover mid-run recovery

At 05:00 JST (`20261214-200157`, `seq 43`/`seq 47`), the daily reset dialog (`日付変更` / `日付が変わりました。`) interrupted Week 3 `おでかけ` immediately after `confirm_choice` (`似合いそうですね`). PP-OCRv5 read the secondary return button as katakana `タイトルヘ` instead of hiragana `タイトルへ`, and `server/gk/agent/day_reset.py` previously accepted only W18 `failed` final-exam checkpoints (`interrupted_battle=True`, wiping `drinks`). `day_reset.interruption` now normalizes katakana `ヘ` → `へ` on the reset button label, `day_reset.midrun_evidence` and `day_reset.recover` authorize mid-run `stopped` non-battle checkpoints (`interrupted_battle=False`, preserving drinks) through up to four login-bonus dismissals back to `プロデュース再開` or an in-Produce map/reward screen, and offline tests in `server/tests/agent/test_day_reset.py` lock both recovery and the `lesson_or_exam` safety block.

### Upgraded single-card reveal popups and split week-counter HUD

On Week 4 entry (`20261214-200911`), two live OCR layouts surfaced together:

- **Split top-left week counter (`seq 311`):** PP-OCRv5 emitted the top-left pill `中間まで` / `6週` as separate vertical `text` elements with `45/45` between them in flat reading order. `parse_week_status` in `crates/gk-produce/src/screen.rs` now falls back to a spatially sorted top-left (`cx < 0.30`, `cy < 0.16`) join for `中間` / `最終`, and `produce.py` (`scout_scene`) heals `st.week` when non-schedule in-Produce screens observe `ws_hud.week == st.week + 1`.
- **Upgraded single-card reveal popup (`seq 343` / `seq 351`):** Support card `小悪魔になっちゃえ♪` rewarded `なりきりデビル+`, where the centered starburst `tile` omitted `+` (`なりきりデビル`) while the label (detected as `text` in `seq 351` or `secondary` `button` in `seq 343`) and rainbow `primary` banner both read `なりきりデビル+`. `inspect_produce_screen` now collapses `unique_cands` by `base_card_name`, `parse_event_choices` excludes buttons matching a centered reveal tile's `base_card_name`, `produce.py` (`_reward_line`) honors `parsed["acquired_card"]` across both `text` and non-primary `button` title labels, and `popup_reward` defers `st.add_card` until `planned_tap` is set so repeated wait frames never add duplicate cards.
- **Unnamed starburst card reveal over dimmed `受け取る` (`20261214-210228` `seq 39` / `seq 42`):** When confirming `アドリブ+` on `card_pick`, the post-confirm golden-starburst overlay can emit an empty `tile.text == ""` above the dimmed `受け取る` button while PP-OCR drifts between `団アドリブ+` and `田アドリブ+` below it. In `produce.py` (`scout_scene`), when `tile.text` is empty on a dimmed-`受け取る` single-tile frame with no `"選んでください"` prompt, `produce.py` matches the centered zoomed reveal geometry (`tile.box[2] >= 0.65 * confirm_el.box[2]`, aligned above dimmed `受け取る`) with a title between `tile.centre[1]` and `confirm_el.box[1]`, no distinct second candidate in `cp.candidates`, and `legend_reward.is_receipt`, returning `popup_reward` (`receipt_only=True`) without calling `terminal`.
- **Wrapped 2-line support trigger banners over fading offers (`20261214-211251` `seq 14` / `scene-001.png`):** Two-line support-ability trigger banners drawn over fading `card_pick` or `drink_pick` backgrounds can have their two lines concatenated in reversed reading order by perception (`得時、ビジュアル上昇+2 アクティブスキルカード獲`), splitting the contiguous `"スキルカード獲得時"` / `"Pドリンク獲得時"` cue across the wrap boundary. `produce.py` (`scout_scene`) and `supply.py` (`drink_transition`) now match `"スキルカード獲得時"` / `"Pドリンク獲得時"` across circular self-concatenation `t + t`, holding `wait_reward_transition` cleanly until the next screen finishes opening.
- **Post-`授業` card reveal banner emitted as `text` (`20261214-211836` `seq 294`):** When confirming a post-`授業` R card such as `深呼吸`, the blue/white gradient title banner below the card tile can be emitted by perception as `kind="text"` (`y=0.668`) rather than `kind="button" state="secondary"`. Both `crates/gk-produce/src/screen.rs` (`class_card_receipt`) and `server/gk/agent/produce.py` (`scout_scene`) now accept aligned `text` or `secondary` `button` title banners below the single confirmed card tile when both upper and lower card labels agree, resolving `acquired_card` cleanly and advancing `receipt_only=True`.
- **Top-left `授業` pill whiteboard-icon OCR noise shadowing `class_card_receipt` (`20270101-032652` W2 steps 129–132, Wave 76U):** Inside the top-left `授業` activity badge (`button`, `secondary`), OCR frequently merges the purple classroom-whiteboard icon below the label as 1–2 trailing icon glyphs (`授業 三`, `授業 。三`, `授業 0三`). When a confirmed post-`授業` card reveal appears under the fading `【高難易度】授業終了時、` Challenge P-item banner with an icon-prefixed secondary card title strip (e.g. `button: "因 励まし"`), exact `clean_text == "授業"` missed both Rust `class_card_receipt` and `PopupRewardHandler`'s `pitem_popup` fallback, stalling `planned_tap=None`. `server/gk/agent/handlers/popup_reward.py` (`_is_class_header_label`, `_has_class_header_button`) now recognizes the top-left `授業` pill with 1–2 trailing non-kana icon tokens strictly via anchor-relative geometry (above/left of the single centered card tile and aligned left of `審査基準` when present) and reuses `_resolve_card_from_banner_text` + `_matches_banner_title` for the lower card banner while keeping every `confirm_card` + deck-increment + guard check fail-closed.

### Battle drink bar empty-cup matching & pre-lesson resume

- **Translucent empty drink slots over bright floor (`20261214-220213` `hud-019..021`, `step 6`):** In `server/gk/agent/road.py` (`complete_drink_bar`), raw grayscale `cv2.TM_CCOEFF_NORMED >= 0.66` on `refs/inventory/empty-drink.png` dropped to `0.372..0.484` at slot 1 `(110, 900)` when Reiriya's sleeve or sunlit classroom floor sat behind the translucent empty cup outline, failing `reconcile_drink` after spending the second `初星ホエイプロテイン`. Combining raw correlation (`>= 0.66`) with Sobel-XY gradient orientation correlation (`0.5 * (rx + ry) >= 0.45`) recognizes bright-background empty cups (`0.515..0.930`) while staying `<= 0.239` across all P図鑑 drink icons and keeping all leftward-compaction and uniform-spacing invariants intact.
- **Pre-lesson support-item popups across battle handoff (`20261214-215538` → `20261214-220213` → `20261214-221638`):** When a pre-lesson `とうちょーのきろく` support popup (`popup_reward`) or closing `week_schedule` frame separates `Da.レッスン` confirmation (`SELECT`) from battle entry across segment boundaries, `produce.py` (`_pre_lesson_transition`, `_confirmed_lesson`, `_resume_stopped_lesson`) now walks over same-week passive transitions and pre-lesson `popup_reward` dismissals back to the confirmed schedule pick so `resume_lesson` authorizes interrupted lesson recovery. When chaining across an earlier segment whose `last_battle_spec` lacked `turn_type` (`None` vs `"da"`), `_resume_stopped_lesson` tolerates an unset intermediate `turn_type` while still rejecting mismatched stat subjects (`"vo"` vs `"da"`) against the confirmed schedule action.
- **Week 7 lesson T3 turn-counter margin & enlarged `++` hand alignment (`20261214-221638` `scene-040`, `scene-041`, stopped T3 frame):**
  - Lesson turn-counter template correlation in `server/gk/agent/lesson_hud.py` (`lesson_turn`) scored `'6'` at `0.795` (runner-up `'3'` at `0.456`, margin `+0.340`) on the stopped T3 frame and `'3'` at `0.775` (margin `+0.271` on `20261213-151548-w12.jpg`), just below the `0.80` cutoff. `lesson_turn` now accepts `(score >= 0.80 and margin >= 0.15) or (score >= 0.74 and margin >= 0.25)` while preserving conflict rejection against OCR.
  - On 1x composite `got["hand"]`, temporary in-battle reinforcement dropped `++` from `鳴り止まない拍手++` (reading `鳴り止まない拍手` / `鳴止まない拍手`) and widened card boxes (`存在感+` centered at `504.98` vs band `432.5`). Because `len(hand) == 3` with no spaces, `_read_lesson_hud` skipped the 2x/3x enlarged fallback even when initial `aligned_hand_labels` and `visible_exam_slots` both returned `[]`. `road.py` (`_canonical_hand_card`, `_read_lesson_hud`) and `exam_observation.py` (`isolated_labels`) now run the enlarged 3x/2x hand fallback whenever initial alignment fails, cross-check full-frame `view` against enlarged readings via `aligned_hand_labels`, normalize `++` to its playable `+` rule variant across two-pass agreement checks, and filter title-band elements (`cy >= top + 0.35 * height`) when validating `exact_slots`.
- **Week 7 lesson T6 hand dakuten/kana OCR similarity & pre-drink empty-hand retry (`20261214-223948` `scene-056`, `scene-058`, `scene-060`, stopped T6 frame):**
  - On T6 (`アドリブ+`, `ステージングの基本`), full-frame `view` and 1x `got["hand"]` read `アドリプ+` (handakuten `プ` vs `ブ`) and `スジングの基本`, causing exact `rules_canonical` lookups in `aligned_hand_labels`/`visible_exam_slots`/`isolated_labels`/`lesson_label_x` to fail even when `3x` enlarged crops read exact titles, and `split_labels("アドリプ+", deck)` chopped off `プ+` via a 3-char exact prefix match (`アドリブ`). `play_ranked_drink` also withheld `stale=True` on attempt 0 when only `current["hand"]` was empty (`battle changed after search (['hand'])`).
  - `exam_observation.canonical_card` now provides a shared Japanese dakuten/small-kana fold + bounded similarity matcher (`>= 0.80` score, strict `+` upgrade equality, `>= 0.06` runner-up margin) used by `isolated_labels`, `road.read_hand`, `lesson_label_x`, `visible_exam_slots`, and `aligned_hand_labels` (`read_hand` checks `canonical_card` against the deck before `split_labels` while leaving `split_labels` and `best_name` unchanged), `_read_lesson_hud` probes `(3, 2)` scale order so clean `3x` boxes establish `exact_slots=True`, and `play_ranked_drink` uses its existing 3-attempt retry when only `hand` is empty.
- **Week 9 `week_schedule` `特別指導` description tooltip on `SELECT` (`20261214-225554` `seq 483`, `scene-089.png`):** Tapping `特別指導` on `week_schedule` renders `SELECT` beneath the informational bubble `スキルカードをカスタマイズできます。 Pポイントを消費し、強化済みの`. That tooltip matched `guard.rs`'s broad `カスタマイズ` + `消費` + `Pポイント` training-payment check, revoking `in_consult_shop` and blocking `SELECT` as `"unverified training payment or wrong confirmation"`. `crates/gk-produce/src/guard.rs` (`is_schedule_training_tooltip`) now exempts only that passive non-dialog schedule preview (`カスタマイズできます` with schedule cues and no dialog, confirmation/execution wording, or confirm/cancel buttons), leaving every training confirmation prompt (`カスタマイズ実行確認` / `カスタマイズ確認` / `実行する` / `キャンセル`) and all currency/danger checks strict.
- **Week 9 `特別指導` `アドリブ+` compiler gap & 2-tap unselected-grid resume (`20261214-232212` `step 5..8`):**
  - On the live Week 9 `特別指導` card grid (`アドリブ+`, `P=370`, `あと2枚`), `crates/gk-produce/src/training.rs` (`training::compile`) rejected `LessonAdd` (`パラメータ+`), `集中+2`, and other standard `grow`/added lines/flags, causing `SimState::priced_edits` (`crates/gk-produce/src/campaign.rs`) to drop `アドリブ+`'s `[1,0,0]` (`40P`) and `[0,0,1]` (`70P`) edits while `terminal.deck_actions` sent them, failing with `"terminal: unsupported edit or price"`. `training::compile` now supports `LessonAdd`, `LessonCountAdd`, `StaminaConsumptionDownTurnAdd`, `ReviewAdd`, `AggressiveAdd`, `FullPowerPointAdd`, `ParameterBuffMultiplePerTurnAdd`, `LessonDependBlockAdd` / `LessonDependExamReviewAdd` / `LessonDependExamCardPlayAggressiveAdd`, `InitialAdd` (including leading `"レッスン開始時手札に入る"`), `PlayMovePositionTypeChange`, all `Cost*Reduce` commands, exact `variant.flags` syncing, recursive multi-effect `grow` across `If`/`Delayed`/`StageStart`/`Trigger` (all 23 multi-effect cards in `master/customs.json` grow every matching rule by `+delta`), and strict full-line parsing for exact `ScorePct`, `Stance`, `Delayed` preserve, `集中+N`, `好調Nターン`, `絶好調Nターン`, `好印象+N`, `やる気+N`, `全力値+N`, `消費体力減少Nターン`, `スキルカード使用数追加+N`, `パラメータ+N`, `元気+N`, and `手札をすべてレッスン中強化` while still returning `None` on unknown/suffixed rules or `EffectChange`. `CustomCardCatalog::rule_for_picks` (`crates/gk-produce/src/sim.rs`) also tries non-cumulative `training::compile` on the target `variant` first so multi-level picks such as `アドリブ+` `[2,0,0]` (`9 + 22 = 31`, not `9 + 6 + 22`) match master values everywhere.
  - When resuming a campaign paused on the initial unselected Week 9 `特別指導` grid (`screen="consult"`, dimmed `カスタマイズ`, zero same-week `consult` taps, `tokubetsu_customize_count == 0`, `カスタマイズ可能 ... あと2枚`), `training_debit.confirmed_visit` (`server/gk/agent/training_debit.py`) previously failed because Week 9 `week_schedule` used two taps (`special_guidance` then `confirm_selected` on `特別指導`) and `produce.py` (`produce_play` / `_restore_training_menu`) required `カスタマイズメニュー` or an active `select_custom_card` chain. Both now verify the 2-tap `special_guidance` → `confirm_selected` (`特別指導`) schedule chain cleanly and restore onto an unspent initial `特別指導` grid (`is_tokubetsu_shido`, not `is_custom_picker`/`is_customize_confirm`, dimmed `カスタマイズ`, matching `p_points`, no dialogs/dangers/execution controls) while still rejecting tampered/unattested mid-selection states and blocking interrupted `相談` shops.
- **Blue stat-pictogram OCR noise on `ひと呼吸+` `カスタマイズメニュー` (`20261215-004049` `step 2..5`, `scene 32`):** After selecting `ひと呼吸+` (`集中+ Lv1`), PP-OCRv5 emitted the small blue Good stat icon immediately left of `好調4ターン` (`[0.389, 0.176]`) as a separate `text` element `😂` (`[0.343, 0.176, 0.059, 0.024]`). Because `training.plan_menu` (`server/gk/agent/training.py`) compared raw joined strings instead of calling `_preview_matches`, it stalled with `wait_training_grid ("training menu effect level unverified")`. `training.is_stat_pictogram` now identifies tiny (`1–2` char, `w < 0.35 * tile_w`, `h < 0.30 * tile_h`) non-alphanumeric/non-Japanese pictograms aligned immediately left of a Japanese effect line (alongside `cost_icon=True` `'M'` before `'集中+'`), `training.plan_menu` reuses `_preview_matches`, and `training_debit.receipt_lines` strips aligned stat pictograms before debit verification and Rust `guard_check_training`.
- **Reconciled-deck sync, `chosen == 0` option lock & terminal debit auth (`20261215-004049` → `20261215-010046`):** In `20261215-004049` `step 1`, `_plan_tokubetsu_shido` detected `無自覚チャーム+` into `cfg["deck"]` via `_picker_eval_state_cfg` before passing un-updated `state=st` (`無自覚チャーム`) to `_rank_training` / `terminal.deck_actions`, then persisted `state.deck = list(receipt["deck"])` after tapping `ひと呼吸`. When `20261215-010046` resumed with `無自覚チャーム+` persisted, `_restore_training_menu` had locked `tokubetsu_target_option = "集中+"` on `chosen == 0` (`select_custom_card`), whereas the reconciled deck ranked `元気追加` (`+415.80`) above `集中+ Lv1` (`+341.08`), triggering `"training menu evaluation changed"`. `_plan_tokubetsu_shido` now evaluates `terminal` on a shallow copy with `eval_state.deck = list(cfg["deck"])`, `_restore_training_menu` clears `tokubetsu_target_option = None` when `chosen == 0` (locking only once an option picker/preview is open), and `training_debit.authorize` filters affordable steps and passes `state=state` plus `run.campaign_estimates` cache when `state.terminal_version` is enabled instead of falling back to legacy W10-only `produce_pick.rank_customs`.
- **W9 `カスタマイズ実行確認` grouped debit, passive drink belt & artwork badge (`20261215-011346` `seq 33..44`):** On `ひと呼吸+` (`元気追加`, `70P`, `370 -> 300`), the live confirmation modal exhibited four layout details that blocked both Python `training_debit` and Rust `training_receipt`: (1) the top-left debit pill was grouped as a single secondary button `-70 P` rather than separate `-70` and `P` elements (`training_debit.verify`/`collect`, `training.py`, and `training_receipt.rs::verified` now accept `-<cost>P` when paired with strict duplicate/P-suffix rejection); (2) the persistent bottom-left P-drink strip emitted `tile 'フレッシュビネガー'` with `tile_class="drink"` (`y >= confirm.y`, below `confirm`), causing `training_debit.receipt_lines` to skip effect splitting and Rust to fail before `ProduceGuard.check_training` forwarded `tile_class` via `py_any_to_scene` (`receipt_lines` now filters `tile_class == "card"` and Rust permits `<= 3` bottom-belt `drink` tiles); (3) the blue `+9` Genki badge inside the upper half of `tile 'ひと呼吸'` (`y + h <= ty + 0.60 * th`) was OCR'd as `'9'`, adding a third non-arrow number (`[370, 70, 9]`) — Rust now excludes small upper-tile artwork digits while keeping the bottom-right `zero_tile` cost corner strictly protected; and (4) `TrainingDebit::expected` previously rejected `ひと呼吸+` `[0,1,0]` because `[1,1,0]` shares rendered text lines (`コスト値-` only reduces stamina `7 -> 5`), so the variant-collision check now exempts same-line siblings differing only on stamina/cost fields, while `_restore_training_menu` validates the active picker/confirm cycle (`steps[1:]`) separately from `select_custom_card`'s tentative pre-reconcile option.
- **Event-loop starvation during cold `training_debit.authorize` & dropped-tap recovery (`20261215-014653` / `10:47:32`):** Resuming onto W9 `カスタマイズ実行確認` with an empty estimate cache ran ~3 min of synchronous `training_debit.authorize` CPU simulation directly on `gk-actions`'s asyncio event loop thread, starving `websockets` heartbeats so `gk-gateway` dropped `actions` at ~37 s; when `authorize` finished and dispatched `tap 「実行する」` onto the closed bus, `Actions.send` returned `False` (`dropped == 1` in `events.jsonl`), mutating `20261215-014653` (`p_points = 300`, `custom_cards` populated) while leaving the live screen untouched (`370 -> 300`). `training_debit.authorize_async` now runs `authorize` inside `asyncio.to_thread` with 10 s `run.step` heartbeats and initializes `run.campaign_estimates` on resume, `actions.Run._sent` raises `Failed` whenever `delivered is False` so undelivered taps never mutate run state, and `produce._rollback_dropped_training_tap` safely rolls back in-memory debit mutations during `_restore_training_menu` only when the full evidence log (`seq == 1..N`, `0` `sent` events, `dropped == 1`, exact `run_sha256`), parent `p_points`, and both live modal views (`[before, before - cost]`) independently agree.
- **3.6.1 → 3.7.1 mandatory update interruption, Title slash OCR & post-reopen debit sync (`20261215-015744` / `11:00:29 JST`):** When `20261215-015744` tapped `実行する` (`ひと呼吸+`, `元気追加`, `70P`), the server rejected the debit at `11:00 JST` with `アップデート` (`新しいバージョンがあります / DMM GAME PLAYERからアップデートを行ってください`), leaving `370P` unspent while `20261215-015744.json` recorded `p_points = 300`, `custom_cards = {"ひと呼吸+": ...}` (`custom_receipts = {}`). After updating via DGPFL to `Ver.3.7.1`, Title OCR emitted `'TAP TO START/ +'`: `day_reset.step` now strips `/` from Title ornament trimming and `day_reset.recover` accepts `is_title` on verified mid-run stopped non-battle checkpoints (allowing longer 30 s waits for post-update downloads/setup and recognizing a direct return to `特別指導`), while `produce._reconcile_unreceipted_training_after_reopen` safely rolls back unreceipted `confirm_customize` debits after reopen only when `parent` evidence (`seq == 1..N`, `run_sha256`, `step 0` checkpoint `p_points` and `tokubetsu_customize_count`) matches the live `特別指導` grid (`p_points == state.p_points + cost`, matching remaining count, dimmed `カスタマイズ`).
- **Home `プロデュース中 <N>週目` button & `"プロデュース"` fallback rule (`20261215-015744` / `20261215-031314` / `20261215-031625` / `20261215-031842` resume):** When an active campaign returns to Home, the secondary button includes the week suffix (`プロデュース中 9週目`), while left-banner OCR noise can read bare `"プロデュース"` or `"H.I.F..."` (which previously tripped Rust `scenario_select` before Home's `ホ一` fallback when `ホ一` dropped `"ホーム"`). `produce.py` (`inspect_produce_screen` Home-widget override over `scenario_select`/`unknown` when `>= 3` Home markers + bottom `プロデュース` button appear without scenario-carousel chrome, `_is_reopen_label`, `_campaign_reopen`, `_campaign_week_matches` including `N/M週目`, `_reconcile_unreceipted_training_after_reopen`, `produce_play`) and `training_debit.confirmed_visit` now match `プロデュース中(?:\d+週目)?` alongside `"プロデュース再開"`/`"再開する"`, `scout_scene` (`lobby`) matches `プロデュース中(?:\d+週目)?` first and only falls back to bare `"プロデュース"` when `not st.campaign_parent`, `produce_play` tolerates transient `lobby` / `wait_start` settling frames on reopen, `_is_loading_or_transition_scene` recognizes the `<Step1> <Step2> <Step3>` Produce loading splash (`_is_produce_loading_stepper`), `training_debit.transition_wait` yields on pre-entry/reopen screens so prior-segment `confirm_customize` entries never hijack Home as `"consult"`, and `_reconcile_unreceipted_training_after_reopen` walks past zero-tap/reopen-only retry wrappers in `campaign_sources` (including directly inside `_restore_training_menu` when resuming onto `特別指導` after a reopen tap, and popping trailing same-week no-tap/reopen/`consult` frames from `prior_history`) to verify the owning segment's `step 0` checkpoint.
- **Merged top-HUD `'45/45 370'` pill (`20261215-032140` Step 2) & `chosen == 1` picker option lock (`20261215-034105`):** When perception groups the top-center stamina + P-point pill into a single `button` (`'45/45 370'`), Rust `parse_week_status` and `parse_consult_shop` see `stamina=None, p_points=None`, failing `terminal.scout`'s post-calculation `fresh` check (`"campaign offer changed during calculation"`). `produce._split_hud_stamina_pp` now appends split `text` elements (`stamina`, `p_points`) after `v.elements` inside `parse_week_status` and `parse_consult_screen`, preserving all original element indices while restoring `stamina`/`max_stamina`/`p_points`. Additionally, `_restore_training_menu` previously locked `tokubetsu_target_option` at `chosen >= 1` (`tap_customize`, before any option row is tapped) even though live `tap_customize` leaves `tokubetsu_target_option = None`; when grid vs picker `Effort::Balanced` evaluations picked different top options (`集中+ Lv1` vs `元気追加`), resuming at `chosen == 1` stalled with `"training ranking changed"`. `_restore_training_menu` now binds `tokubetsu_target_option` only at `chosen >= 2` (`select_custom_option` / `tap_customize_confirm`).
- **Leading P-coin icon glyph (`? 元気追加`) on selected `特別指導` option button (`20261215-034740` Step 2..5):** When selecting an option row in `カスタマイズメニュー` turns the button solid cyan, PP-OCRv5 can read the white P-coin badge inside the button as a leading `?` (`'? 元気追加'`, or `P`/`℗`/`©`/`®`), failing `training._picker`'s `"training price or label not corroborated"` check (`0` of `50` `master/customs.json` labels begin with ASCII/symbols). `training._strip_option_icon` now strips leading `[P?℗©®]+` in `option_label`, `plan_menu`, and `_picker`.
- **1x OCR-dropped `→` arrow, shield glyph `'C'`, fee `'P'` & `'メ二ュー'` on `カスタマイズ実行確認` (`20261215-035234` Step 2..5):** When PP-OCRv5 splits the `370 → 300` row seam across two wide buttons (`[0.0741..0.5593]` and `[0.5593..0.9260]`), the tiny `18×16` `→` glyph scores `~0.48–0.51` on 1x frames and drops out (`_incomplete_debit`), whereas a 2× padded crop across the aligned `[before..after]` balance row reads `370`, `→` (`0.864`), `300` cleanly; additionally, PP-OCRv5 read the blue Genki shield icon left of `'元気+9'` as `'C'`, the P-coin icon left of `'70'` as `'P'`, and the settings note as `'「メ二ュー>設定」からいつでも変更できます。'`. `training_debit.enrich_view` (invoked on resume, inside `continue_review`, and before `plan`/guard checks when `_incomplete_debit` holds) re-reads that row at 2× via `run.service.reader` and inserts the verified `→` element only when single matching `[left, "→", right]` readings appear in left-to-right order; `training.is_stat_pictogram` handles round shield-icon glyphs (`C`/`O`/`Q`/`G`/`D`/`U`) aligned left of Japanese effect rows (keeping `'P'` and `'M'` strict); and `training_debit.receipt_lines` normalizes the exact `メニュー` settings note and strips the single option-fee `P` glyph between `PROMPT` and `実行後` immediately left of the numeric fee while preserving all HUD currency checks.
- **Dimmed background `'基'` (`審査基準`) peek-through on `カスタマイズ実行確認` (`20261215-040322` Step 5):** On the second W9 customization confirmation (`40P`, `ひと呼吸+` `集中+`), PP-OCRv5 emitted the partially visible top-right background `"審査基準"` button fragment `button secondary '基'` at `[0.7241, 0.0344]` above `カスタマイズ実行確認` (`y=0.1417`), triggering `training_receipt::verified` rejection. `training_debit.receipt_lines` now drops strictly top-right (`x >= 0.70`, `y + h <= header.y`) `secondary` button fragments composed of `1..4` characters from `"審査基準審查"` while preserving all HUD, balance, and danger checks.
- **General `M` stat-icon tolerance & mid-label P-coin glyph (`スキルカード強化 P 追加 70`) on `存在感+` (`20261215-041047` Step 10..13):** On `存在感+`'s `カスタマイズメニュー`, PP-OCRv5 emitted `'M'` (`0.0685×0.0354`) left of `'集中+5'` and wrapped `'スキルカード強化追加'` with the P-coin glyph in the middle (`'スキルカード強化 P 追加 70'`). `training.is_stat_pictogram` now tolerates `'M'` left of `'集中+'` on any preview (`<= 0.38 * tile_w × 0.36 * tile_h`, matching `plan_menu` and `receipt_lines` as well as `zero_cost`), and `_strip_option_icon` strips `[P?℗©®]+` anywhere in an option label while `price_matches` accepts trailing numeric prices on merged option buttons.
- **Wrapped option pill (`スキルカード強化` / `追加`) & kana drop (`好調消費1タン`) on `カスタマイズ実行確認` (`20261215-042708` Step 4..7):** On `存在感+`'s confirmation modal, PP-OCRv5 split the cyan option pill `'スキルカード強化追加'` across two `text` rows (`'スキルカード強化'` and `'追加'`) and dropped `'ー'` from `'好調消費1ターン'` (`'好調消費1タン'`). `training_debit.receipt_lines` now merges consecutive option-row `text` fragments between `PROMPT` and the numeric fee when their joined normalized string matches an option of the catalogued card, and normalizes single-fragment effect OCR drops (`supply.effect_matches` matching a unique variant line of that card, rejecting digit changes like `0ターン` vs `1ターン`).
- **Single-tag `重複不可` restriction line below long preview (`存在感+` maxed menu, `20261215-043309` Step 3..6):** On cards carrying `"unique"` without `"once"` (`重複不可` only, no `レッスン中1回`), the fourth effect row (`手札をすべてレッスン中強化` at `cy = 0.2661`) sits below the card tile (`0.2500`) above `"重複不可"` (`cy = 0.2954`). `training._picker` previously checked only `"重複不可レッスン中1回"` when extending `bottom`, truncating the fourth line and failing `"training original level changed"`. It now checks `("重複不可", "レッスン中1回", "重複不可レッスン中1回")` and extends `bottom` to `max(e.centre[1])`.
- **Bottom-strip held P-drinks on single-reward popups (`深呼吸を強化しました`, `20261215-043654` Step 7..10):** On passive reward/upgrade popups, held P-drinks in the bottom-left HUD strip (`tile_class == "drink"`, `y >= 0.88`, `w < 0.14`, `h < 0.10`) also count in `v.all("tile")`, pushing `len(v.all("tile")) > 1` so `_reward_line` returned `None`. `produce._popup_tiles` now excludes those bottom-bar drink icons inside `_reward_line`.
- **In-battle `+` upgraded hand cards and `SELECT`-occluded tooltip recovery (`存在感+` -> `大胆不敵+`, `20261215-044206` Step 20):** When a card like `存在感+` (`手札をすべてレッスン中強化`) upgrades un-upgraded deck cards mid-battle into `大胆不敵+` / `ステップの基本+`, `road.read_hand` previously kept only `++` overrides and sent `+` variants into `split_labels`, stripping `+` back to the deck base name. It now retains explicit `whole.endswith("+")` matches when the base card is in `by_key`; additionally `exam_resume.preview` accepts tooltip titles vertically overlapping `[top, top+0.10*w]` (`< top+0.12*w`) and `road._checked_selection` accepts dual-OCR agreement (`select_card` + full-frame tooltip title + `selected_card(frame, x)`) for `+` variants of `meant` even when `SELECT` covers the strip label.
- **Merged `/3000` stat-ring icons and growth `%` prefix glyphs (`week_schedule` Week 11, `20261215-045509` Step 33):** When the detector emits a Vo/Da/Vi ring `icon` with text `"/3000"` (`[0.424, 0.464, 0.135, 0.122]`) alongside standalone `text "734"`, Rust `parse_week_status` drops `da`, flickering across the 50s `terminal` sim into `"campaign offer changed during calculation"`. `produce._split_hud_stat_ring_denoms` now converts `/cap` ring `icon` detections into synthetic `text` denominator elements before Rust parsing, and `growth.corroborated_stats` accepts leading icon glyphs like `"六20.1%"` / `"人28.9%"`.
- **Lesson `CLEARまで` dial target (`155` vs `3ターン後`) and stale week after `休む` (`W11 -> W12 Vo.レッスン`, `20261215-050544` Step 18):** When Week 12's `最終まで 6 週` button drops `'6'` (`最終まで 週`) after Week 11 `休む` + `setup_modal` (`休み確認`), `state.week` stays `11`, and Rust `parse_battle_hud` returns `clear_score = 3.0` (from `'3ターン後'`) instead of `'155'` inside the `CLEARまで` dial `button`, leaving `battle_spec` without `clear_score`/`perfect_score`. `produce.parse_battle_hud` now recovers aligned multi-digit integers (`>= 20`) under `CLEARまで`/`PERFECTまで` via `_lesson_dial_target`, and `_effective_lesson_week` (shared by `_lesson_context` and `_resume_stopped_lesson`) advances 1 stale week across `休む` + `setup_modal` as well as `confirm_selected` + `popup_reward`.
- **Post-lesson `dim` `獲得Pポイント` banner and truncated drink reveal (`アイスコー` -> `アイスコーヒー`, `20261215-051250` Step 9..12):** Post-lesson reward summary cards can mark `獲得Pポイント` as `button state="dim"` so `_reward_line` skipped it; `_reward_line` now falls back to `dim` buttons only for explicit passive receipt markers when no enabled target matched. On the ensuing P-drink reveal, `supply.drink_titles` now matches unambiguous `>= 4`-char canonical drink prefixes (`アイスコー` -> `アイスコーヒー`), and `produce._lesson_drink_receipt` accepts a same-week `stat_gain` dismissal (`Da.が74上昇した!`) when `獲得Pポイント` transitioned without a tap.
- **Clipped stat-ring suffix `73`/`73000` (`973`) in `week_schedule` & post-sim check (`20261215-051936` Step 19):** When full-frame OCR clips a yellow Vi ring `973` -> `73` (and `/3000` -> `73000`), `growth.missing_map_stats` re-read `973` at 3x/4x crop, yet `produce._scout_live_scene` parsed the unpatched `View`, setting `stats_suspect` so `incomplete_schedule_hud` flickered and aborted `terminal.scout`. `growth.apply_map_stats` now injects the recovered stat + `/cap` into the `View` (`missing_map_stats` also widens the left crop and accepts `>= 2` agreeing `>= prior` values alongside `73000`/`%` icon prefixes), and `terminal.scout` retries up to 6 fresh frames on transient `wait_*` HUD reads before failing.
- **P-coin icon glyph jitter in `terminal.scout` & untouched `相談` entry resume (`20261215-052554` Step 5):** After a 200s `相談` simulation, the exact same button shifted OCR label from `'削除 100'` to `'削除 ©100'`, tripping `checked["planned_tap"]["label"] != report["planned_tap"]["label"]`. `terminal.scout` now strips P-coin glyphs/whitespace and checks co-located `point <= 0.03`, and `produce_play` safely resumes an untouched `相談` shelf (`交換する` `dim`, `p_points` unchanged, last week tap was entering `相談`) across two fresh frames.
- **Post-exchange `相談` drink reveal overlay (`厳選初星マキアート`, `20261215-053530` Step 7..8):** After confirming a P-drink exchange (`confirm_exchange` `buy_drink`), the centered drink reveal overlay dims `終了`/`強化`/`削除`/`交換する` over the background shelf, and Rust `cs.exit_el` can match `'以降、ターン終了時、'` (`state=''`) inside the effect line so `consult` simulated shifting background tiles (`campaign inputs changed during calculation`). `produce._consult_exit_button` now checks the bottom-right `button` (`y >= 0.75`), `supply.drink_effects` drops inline 1-letter icon glyphs (`M`) between effect fragments, `produce._consult_drink_receipt` acknowledges the verified reveal (`0.45 <= cy <= 0.78`), dimmed shelves wait (`wait_shop`), and `produce_play` resumes verified post-exchange drink reveals cleanly.
- **Tiny bottom-edge `card` tile artifact on single-reward popups (`鳴り止まない拍手を強化しました`, `20261215-055147` Step 6..9):** A `0.033x0.023` bottom-edge artifact at `y=0.9677` tagged `tile_class="card"` bypassed the `drink`-only filter in `produce._popup_tiles`, pushing `len(popup_tiles) > 1`. `_popup_tiles` now excludes all small bottom-margin tiles (`y >= 0.88`, `w < 0.14`, `h < 0.10`) and sub-`0.06x0.04` artifacts regardless of `tile_class`.
- **SSR card reveal misclassified as `card_pick` via background `獲得ガイド` (`スタンドプレー+`, `20261215-055733` Step 25..28):** After `confirm_card` (`受け取る`), an SSR card reveal shows the dimmed `獲得ガイド` button (`y=0.326`) and a wide gold `primary` title banner (`スタンドプレー+`) with no `受け取る`/`再抽選`/`選択` controls, causing Rust to return `card_pick` and reject the already-added card. `card_pick` in `produce.py` now recognizes a verified `confirm_card` single-tile reveal via `_last_reward_input` + `legend_reward.overlay_roles` and dismisses it as `class_card_receipt`.
- **Slash misread `'33745'` (`33/45`) in top-HUD stamina on `card_pick` (`20261215-060651` Step 33):** When OCR reads `'33/45'` as `'33745'` (`/` -> `7`/`1`), `parse_week_status` drops stamina on `card_pick` and triggers `"campaign inputs changed during calculation"` when `'33/45'` recovers post-sim. `produce._split_hud_stamina_pp` now normalizes `(\d{1,2})[17Il|](\d{2})` (`30 <= cap <= 85`) in the top stamina pill, `_reread_week_stamina` also covers `card_pick`/`drink_pick`, and `terminal.scout` retries up to 6 fresh frames on transient `"campaign inputs changed"` glitches.
- **Balanced-effort racing early-stop on Week 17 `final_visit` (`20261215-061544` Step 10..13):** Under `GK_TERMINAL_EFFORT=balanced`, `terminal.evaluate` uses sequential racing and stopped early at 16/64 seeds (`相談` `+1748.9 ± 412.2` over save), triggering `final_visit.indexed_forecast`'s exact `len(r["grades"]) != 64` check (`"incomplete venue comparison"`). `final_visit.indexed_forecast` now validates `>= 2` grades and a non-eliminated winner, ranks survivors by `mean_grade`, and computes paired differences and SE over the shared prefix length `min(len(winner["grades"]), len(row["grades"]))`.
- **Week 17 `SELECT` badge alignment & unconfirmed 1st-tap resume (`20261215-062727` Step 3..5):** After tapping `相談`, detector/OCR frames can emit narrow `text '相談'` (`w=0.0796`) below wider `SELECT` (`w=0.1167`), or drop `state` on pulsing `SELECT`, tripping `final_visit.plan`'s strict point-in-box / `badge.state != "dim"` guard (`"unverified schedule badge"`), while `campaign_state` omits transient `final_visit_pick` across stops. `final_visit.plan` now deduplicates co-located `SELECT`/`SELEC`/`SELEC1`/`選択中` detections, matches horizontal interval overlap with vertical proximity below active options, and recovers a single verified unconfirmed W17 first tap from `campaign_parent`/`campaign_sources` via `_recover_prior_pick`.
- **Ver.3.7.1 `相談` card preview toggle `button 'カスタマイズ確認'` (`20261215-063126` Step 4..5 & `20261215-065826` Step 14):** Selecting a customizable card on `相談` now renders `強化確認` and/or `カスタマイズ確認` (`button` or `text`, e.g. lone `text 'カスタマイズ確認'` at `[0.074, 0.266]` on already-upgraded `+` cards like `一発勝負+`) beneath the selected card tile, tripping `crates/gk-produce/src/guard.rs`'s `text.contains("カスタマイズ確認")` training-modal check (`GUARD BLOCKED [blind_confirm]: unverified training payment or wrong confirmation`). `guard.rs` now exempts only that verified `in_consult_shop` preview toggle (`button` or left-panel `text` at `x < 0.35, 0.24 <= y <= 0.36`) when free of any `dialog` customization title, `カスタマイズ実行確認`, `消費`, `実行する`, or `カスタマイズする` modal cues, preserving all training debit guards.
- **Post-exchange `相談` card reveal overlay & owned `unique` shelf guard (`20261215-065349` Step 5..6):** After confirming `buy_card` (`魅惑の視線`, `重複不可`), the centered card reveal overlay (large center tile `w >= 0.22`, wide primary banner button, and effect lines below without `交換する`/`強化`/`削除`) covered the shop so `parse_consult_screen` misparsed `魅惑の視線` as a `140P` offer while `terminal.shop` rejected the already-owned `unique` card (`"future deck: illegal or unaffordable option"`). `produce._consult_purchase_receipt` now acknowledges verified `buy_card` reveals (alongside `buy_drink`), `produce_play` resumes verified post-exchange overlays even when `交換する` is hidden, and `terminal.shop` skips `unique` cards already in `state.deck`.
- **`相談` 3/3 drink limit (`Pドリンク所持上限`) & `? 100`/`icon` price pill normalization (`20261215-072139` Step 1):** When holding 3/3 P-drinks, selecting a shop drink shows `Pドリンク所持上限` with `交換する` dimmed (`相談` cannot swap held drinks), yet `terminal.shop` ranked phantom `replace_slot` drink buys (`+1817`), while P-coin prefixes (`? 100`, `? 110`) and `icon`/`text` price pills caused `parse_consult_screen` to flicker between live prices (`100`/`110`) and base-DB fallbacks (`80`/`85`), tripping `"campaign inputs changed during calculation"`. `terminal.shop` and `produce` now exclude `buy_drink` in `相談` when `len(drinks) >= 3` or `Pドリンク所持上限` appears, `produce._normalize_consult_prices` stabilizes shop price pills before parsing, and `produce_play` safely resumes a verified 3/3-drink `Pドリンク所持上限` preview selection.
- **Exam turn dial shimmer & post-drink status settle (`20261215-072615` Step 21, `ビタミンドリンク`):** During Final Exam Turn 1, animated shimmer across the dark blue remaining-turn dial broke the strict HSV disc mask into fragments (`area/(w*h) = 0.21..0.30 < 0.35`), causing `battle_targets.dial` and `battle_targets.status` to return `None` (`exam_regions` dropped frames and `road.reconcile_drink` skipped `poke` and failed `"ビタミンドリンク: unresolved 好調 after 使う"` on a single empty frame). `battle_targets.dial` now falls back to `MORPH_CLOSE` + shimmer-tolerant HSV bounds while keeping strict geometry and white-numeral verification, and `road._read_statuses`/`reconcile_drink` retry up to 3 frames on settling animations.
- **Pre-scrolled status popup via lower status diamond / recycled `ScrollRect` (`20261218-001833` `hud-097`, T4 `好調`):** Tapping status diamond #K on the battle HUD pre-scrolls the status popup directly to #K, and Unity's recycled `ScrollRect` can open at the prior scroll offset as round `×` appears. When Slot 0 (`好調`) scored slightly below a lower diamond (`y=286` vs `y≈195`), `battle_targets.status` picked the lower diamond and missed `好調`. `battle_targets.status` now selects the max-scoring hit within the topmost diamond band (`top_y + 0.5 * side`), and `road._read_statuses` scrolls `-30` notches to top at `scroll_at` (with ADB/X11 settle waits) before calling `read_popup_texts(..., 6, scroll_at, to_end=True)`.
- **Occluded `リトライ` button behind `【C End】` `早送り` pill on transient `通信エラー` (`_resolve_retryable_comm_error_btn`):** When `【C End】` sits behind a transient `通信エラー` dialog, the underlying orange `早送り` pill overlaps the bottom-right orange `リトライ` pill in `vision.py` and omits `リトライ` from `/api/scene`. `produce._resolve_retryable_comm_error_btn` checks `_is_retryable_comm_error_view` (excluding fatal/maintenance/date/update dialogs), derives the symmetric right-hand candidate box from `(v.dialog, title_btn)`, verifies orange primary fill (`>= 0.50`), and confirms `リトライ`/`再試行` via white-ink binarized `ocr_only` verification (`reader(canvas, ocr_only=True)`, falling back to raw crop) before tapping.
- **Merged hand strip `アドリプ++` & tooltip `アドリブ++` normalization (`20261215-073514` T4):** When 2x/3x `ocr_regions` merged `'楽観的魅惑のパフォアドリプ++'` on Final Exam T4, a 3-char clipped prefix `'アドリ'` (`1.00`) for `'アドリブ'` outscored full `'アドリブ+'` (`0.80` due to `プ`/`ブ` + `++`), causing `read_hand` to flicker between `'アドリブ'` and `'アドリブ+'`, while the lifted tooltip read `'アドリブ++'` (`preview` -> `None`). `road.split_labels` now collapses `++` -> `+`, scores dakuten/handakuten base-kana similarity with a `-0.02` preference against clipped prefixes, and `exam_resume.tooltip_titles` / `road` card-title checks fold trailing `++` -> `+`.
- **Unified OCR normalization & fuzzy matcher (`server/gk/agent/ocr_norm.py`):** Consolidated scattered per-glyph live-run band-aids into one shared module (`strip_icon_glyphs`, `fold_jp_ocr`, `fold_dakuten`, `collapse_double_plus`, `match_canonical`, `is_aligned_icon_glyph`, `parse_pct_with_icon`). `match_canonical` enforces exact digit/sign sequences (`exact_digits=True`), preserves `+` suffix distinction by default, requires `>= 0.80` similarity and a `>= 0.08` lead over the runner-up, and is never used for payment totals, balances, or danger dialogs. Replaced duplicated `[P?℗©®]+`, `'M'` / `("C","O","Q","G","D","U")` stat-icon allowlists (`training.py`), exact `'メ二ュー'` / `'好調消費1タン'` / `'審査基準審查'` char-set workarounds (`training_debit.py`, where background peek-through is now filtered generally as non-numeric/non-currency/non-danger `secondary` chrome strictly above `header_el`), inline `'M'` and `>= 4`-char drink prefix hacks (`supply.py`), repeated `%` icon-prefix regexes (`growth.py`), and duplicated `_dakuten_base` / `++` helpers (`road.py`, `exam_resume.py`).
- **Reroll-confirm modal bounds & `メ二ュー` OCR slip (`20261214-211836` W5 `seq 107`, `20261214-225554` W7 `seq 358`):** On the free `スキルカード再抽選確認` modal, dimmed background HUD chrome outside the white modal card (top-bar stray glyph `m`, blurred `獲得ガイド` fragment `州イ`, and bottom-left held P-drink tile `フレッシュビネガー` peeking out below the straddling `X キャンセル` / `再抽選する` button midpoint) and PP-OCR's CJK `二` slip in `「メ二ュー>設定」からいつでも変更できます。` (and `メ二ュ` in `20261213-153057` `seq 34`) previously triggered `unexpected` in `crates/gk-produce/src/guard.rs` (`check_card_reroll_confirm`). `check_card_reroll_confirm` now scans the entire screen unconditionally for `classify_danger`, unexpected `dialog` elements, and `REROLL_COST_CUES` (with standalone `AP` matching via `matches_standalone_ap_re`, exempting only the exact `スキルカード再抽選確認` title), derives scale-invariant modal bounds dynamically from the detected title + `キャンセル`/`再抽選する` anchors (conservatively treating boxless items or scenes with boxless anchors as inside the modal), ignores non-dangerous/non-cost-cue/non-dialog chrome clearly outside those modal bounds, and folds CJK/katakana OCR confusions (`二`↔`ニ`, `口`↔`ロ`, `力`↔`カ`, `夕`↔`タ`, `工`↔`エ`, `一`↔`ー`, `へ`/`ヘ`) strictly on optional static `details` prose while preserving exact title, button, and `あとN回` count verification.

### Waves 14C–15 live OCR & layout findings

- **Missing `digit-9.png` on Turn 2 of 10-turn exams & dropped `+` hand OCR (`d3db8aed`):** On Turn 2 of a 10-turn midterm (`残りターン数 9`), `server/gk/agent/refs/card/` lacked `digit-9.png`, so glyph fallback could not read `9` when OCR missed the dial. Added `server/gk/agent/refs/card/digit-9.png`, and updated `exam_observation.isolated_labels` and `road.visible_exam_slots` to resolve an OCR reading that drops a trailing `+` when the unupgraded base card is absent from the deck.
- **Orange `0 +1` extra-turn suffix from `私がスター` (`699c2328`):** When `私がスター` grants an extra turn on a lesson, the `残りターン数` dial renders an orange `+1` suffix to the right of the main `0` digit (`0 +1`), which text OCR dropped or misread as `0`. `server/gk/agent/lesson_hud.py` (`_is_plus_glyph`, `_lesson_extra_turns`) now scans `1.55×w` right of the turn dial in orange HSV space (`H ∈ [8, 32], S > 100, V > 150`), verifies the `+` cross silhouette, and matches the trailing digit glyph(s) against `DIGITS` so extra turns are added to the remaining turn count.
- **Tall `成長効果` tooltip aspect ratio up to `1.25×w` (`db8fd465`):** Cards carrying a `成長効果` footer render a taller white preview panel (`h` up to `~1.25×w`) that exceeded `battle_targets.tooltip`'s old `0.9×w` height cutoff and covered the default stage deselect point. `battle_targets.tooltip` now accepts `0.23 * w < h < 1.25 * w`, and `road._stage_deselect` places the deselect tap safely between the top HUD and the detected tooltip (or in the right margin if no vertical gap remains).
- **40-char wrapped Logic `好印象` `授業` `'ジ'` line (`70f81aad`):** A 40-character Logic `好印象` `授業` tooltip wrapped its final katakana character `'ジ'` onto a standalone trailing line; `crates/gk-produce/src/screen.rs` (`assemble_loose_event_tooltip`) previously discarded all 1-character `text` boxes, truncating `'チェンジ'` into `'チェン'`. It now preserves single Japanese characters (`\u{3040}..\u{30FF}` / `\u{4E00}..\u{9FFF}`) during loose tooltip assembly, and `pick.rs` normalizes `トラプル`→`トラブル`, `チエンジ`→`チェンジ`, and `Tトラブル追加` suffixes.
- **Dropped single-digit `P 0` & combined `最終まで 週` badges (`0a6926e6`, `e5fa12c5`, `a8300313`):** Full-frame PP-OCR frequently drops single-digit `0` on the top-bar P-point pill (`P 0`) and drops the single digit inside a merged `最終まで 週` / `中間まで 週` banner box. `produce._reread_week_p_points` now re-reads a 2×/3× padded crop derived from the stamina anchor on schedule, picker, `相談`, and `特別指導` screens (`training.exhausted_grid` also permits `cs.p_points is None` when `st.p_points == 0` and `あと0枚` is exhausted), while `produce._reread_week_banner` splits and re-reads the lower 60% of a combined `hdr.box` when `週` is merged into the header without a separate `週` element.
- **Logic (`好印象`) battle simulator mirror findings from Live Run #11 (`葛城リーリヤ【白線】`, Wave 36D):**
  - **Bug L1 (`好調` vs `好印象` scoring):** Live Final Att 1 (`1798097094.jsonl`) and Att 2 (`1798097747.jsonl`) prove that neither `%好印象` (`Effect::ScorePct { res: ValueSource::Impression, .. }`) nor end-of-turn `好印象` ticks receive `好調` (`1.5×`), `絶好調`, `集中`, or `熱意` (while still receiving `パラメータ上昇量増加` and EoT `好印象強化`). `crates/gk-exam/src/engine.rs` now passes `(0.0, 0.0, 0.0)` for `(focus_mult, good_mult, enth_mult)` on both `好印象` scoring paths while leaving `Score` and non-Impression `ScorePct` (`Genki`/`Good`/etc.) unchanged.
  - **Bug L2 (SP lessons have no T4 gimmick):** Across both `白線` and `Agitato` live lesson traces, `produce_006` T4 gimmicks (`p_exam_gimmick-produce_006-<fam>-normal`) fire only on **normal** lessons (`clear_score` `60/90/155/245/395`) and never on **SP** lessons (`85/120/190/280/455`). `crates/gk-produce/src/master.rs::lesson_spec` now attaches `by_family[fam].gimmicks` only when `!sp`.
  - **Bug L3A (pre-effect card `Effect::If` evaluation) & L3B (`gain_impression +50%` verification):** Live Midterm (`1798093110.jsonl` `星屑センセーション+` at `imp=3`), Lesson 4 (`1798094464.jsonl` `励まし+` at `mot=4`), and `思い出し笑い+` at `imp=0` prove that top-level `Effect::If` conditions on a card evaluate against the state *before* the card's own effects run (after costs and `Use` triggers), matching `playEffects` triggers and stance-shift conditional cards (`夏風の通り道`, `噛み合わないプライド`, `涙の思い出`, `せーのでぱくっ！`). `engine.rs::run_effects_inner` now snapshots top-level card `Effect::If` predicates into a `u64` bitmask before executing the card's effects. Meanwhile, `gain_impression +50%` rounding and EoT trigger scaling in `engine.rs` already match live (`0 / 164,273` on Final Att 1 T1–T13); the `+27` live `imp` surplus on Final Att 2 T6–T9 came from `輝くキミへ+` carrying the undetected `持続効果+` custom (`以降、スキルカード使用時、好印象の50%分パラメータ上昇・好印象+1`).

### Wave 75F — Effect keywords inside card names

In offline replay, a detected card tile titled 情熱ターン disappeared from the
reward candidates because the description filter rejected any occurrence of
ターン. The farm selector then saw only the other card. A detector-classified
card tile with an exact catalog title can now retain that keyword. Ordinary
effect text, partial matches and drink tiles remain excluded. Memory A title
extraction similarly checks exact rule names before filtering effect lines.
These are synthetic replay findings. There was no live game interaction.

### Produce SKIP plate and faded labels

The bag-relative SKIP OCR rectangle includes moving stage pixels below the button. Measuring white and dark shares over the whole rectangle lost visible buttons and admitted some backgrounds. Measure the upper 58% between 6% and 88% of the rectangle width for settle polling. During card selection the letters can remain legible to OCR while the face fades and the ink loses contrast. The [Wave 75H replay](waves/wave-75h.md) counts these as misses. An absent bag gives no plate.

### Produce setup icons on archived frames (Wave 75J)

In the archived H.I.F. and N.I.A. selectors, the previous-scenario chevron sits at a different height from the old ADB calibration. In the Hajime RPM lobby the switch appears as two separate white strokes. OCR can miss all three icons. Full-frame connected components and scale-normalized stroke templates recovered them at 0.75×, 1×, 1.5× and 2×. Matching a chevron by shape alone also found a small text fragment, so the detector checks component size relative to frame width and rejects multiple matches. The [setup tests](../server/tests/agent/test_setup_targets.py) exercise moved, resized, absent and duplicated controls offline.

### Produce exam schedule during bonus turns (2027-01-01)

The W18 final popup in [Wave 76O](waves/wave-76o.md) displayed 現在14ターン目 and one later ダンス row. The dial showed two, while the original schedule had 12 turns and recent trace rows had held the counter at one. Inferring the current turn by subtracting two from the original schedule would place the run on T11. The popup and the independently replayed 15-turn state both place it on T14. The live badge read 2,261. Keeping the old shield prediction would preserve the effect of clipped badge reads from T10 onward.

### Four-digit shield mask over warm sunset backgrounds (Wave 76P)

When a 4-digit shield (`2261`) extends past the cyan gauge over a warm golden sunset sky (`R ≈ 205`, `B ≈ 130`), thresholding only the Red channel (`> 195`) bridges the rightmost digit into the border-connected background. That caused `_shield_digit_counts` to disagree across levels (`[3, 4]` → `_SHIELD_COUNT_CONFLICT`) on `/tmp/live_paused10.jpg` and W18 frames `hud-256`/`258`/`264`, and caused `ocr_regions` (`reg[5] == 2`) to drop the border-connected digit. Using shared achromatic `min(B, G, R)` masking (`_shield_bright_mask`) rejects both the cyan bar and warm stage lighting while preserving fail-closed rejection on genuine achromatic ambiguity.

### Blurred top-HUD P-point misread behind `特別指導終了確認` (Wave 76V)

When `特別指導終了確認` opens over the `特別指導` grid (`/tmp/live_paused15.jpg`, `/tmp/live_paused15_scene.json`), Unity blurs the full background including the top-center `P 430` HUD. PP-OCR can either drop the blurred counter (`p_points=None`) or misread digits (`430` → `630`, `kind="text"`, `score=0.705`), while the unblurred exit-confirmation modal displays zero P-point text. Shared `training.exit_confirm_balance_ok` (reused by `produce.scout_scene` and `produce._restore_training_menu`) ignores mismatching `cs.p_points` only when no explicit `Pポイント`/`Ppt` text appears anywhere on screen and every matching token is non-state `kind="text"` strictly above the modal header, above any card tiles, and in the upper half above the header—keeping `state.p_points` intact and failing closed on explicit or foreground balance mismatches.

### `相談` post-purchase skill-card reveal classified as `popup_reward (card_popup)` (Wave 76W)

After confirming a `相談` `buy_card` exchange (`confirm_exchange`, e.g., `冒険心+` at W17 in `/tmp/live_paused16.jpg` / `/tmp/live_paused16_scene.json`), the translucent golden reveal overlay leaves the `相談` top preview (`カスタマイズ確認` text + preview tile) and background shelf tiles visible behind the centered reveal tile and wide primary banner (`+ 冒険心+`). When Rust `inspect_produce_screen` classifies this overlay directly as `popup_reward (card_popup)` (instead of `event_choice` or a shadowed `pitem_popup`), `produce.inspect_produce_screen` now promotes non-announcement `相談` `card_popup` overlays matching `_consult_card_receipt_layout` to `consult (card_receipt)` (so both live `scout_scene` and two-frame `produce_play` `resume_campaign` verify and dismiss via `_consult_purchase_receipt`), while `PopupRewardHandler` also delegates verified consult purchase receipts and skips `wait_shop_transition` in `_is_buy_card_receipt`.

### Cross-kind tile template mismatch on glowing `相談` card reveal (Wave 76X)

During the W17 `相談` post-exchange `リスタート+` reveal (`/tmp/live_paused17.jpg`, `/tmp/live_paused17_scene.json`, `scene-018.jpg`–`scene-023.jpg`), the tile detector accurately classifies the large centered card (`class: "card"`, `detected: 0.984`), but the bright white reveal rays cause the cross-catalog icon template matcher to emit a low-confidence cross-kind match (`ref: {"kind": "drink", "id": 4}`, `text: "ルイボスティ一"`, `score: 0.555`; similarly a checked-off shop card tile matched `ref: {"kind": "item", "id": 112}`). `produce._tile_card_text` ignores cross-kind `ref.kind != "card"` labels on `class="card"` tiles inside `_card_receipt_overlay_layout` so the card's own nameplate, banner, and effect lines verify the receipt while same-kind wrong-card tiles, no-ref unrecognized labels, and conflicting nameplates remain fail-closed; `scout_scene` also gates unverified `consult` card receipt overlays via `_consult_card_receipt_layout` so they wait safely instead of falling through to `終了`.

### Lesson `CLEARまで` dial shadowed by trailing HP `text` in `/api/scene` (Wave 76Z)

In `/api/scene`, `button` elements precede `text` elements. On a lesson HUD (`/tmp/live_paused18.jpg`, `/tmp/live_paused18_scene.json`), the circular dial target (`"60"`) is emitted as `kind="button"`, while `"CLEARまで"` and the top-right stamina HP (`"32"`) are emitted as `kind="text"`. Whenever `"3ターン後"` is absent between them, concatenating element texts in list order produces `"... CLEARまで 32 ..."`, causing Rust `parse_battle_hud`'s `find_lesson_target_score` to match HP `32.0` (`>= 20.0`), skipping the geometry-anchored dial recovery (`60.0`), slipping inside `_run_battle_handoff`'s `[0.5x, 1.5x]` clamp for W4 (`clear_score=60`), and corrupting `last_battle_spec["clear_score"]=32`. Inside `road._read_lesson_hud`, reading `left=60 > target=32` then leaves `hud["score"]=None`, causing `wait_ready` and `observe_late_hud` to fail closed. `produce._resolve_lesson_dial_score` (shared by `parse_battle_hud` and `inspect_produce_screen`) now resolves standalone `CLEARまで`/`PERFECTまで` labels strictly via anchor-relative `_lesson_dial_target` (returning `60.0`, or `None` when the dial number is missing so masterdata fills the exact tier), and `road.observe_late_hud` distinguishes missing scalar fields (`incomplete HUD (missing score)`) from `incomplete or selected hand` without weakening fail-closed checks.

### Circular stat-icon intrusion in `week_schedule` local stat crops (Wave 77B)

On `week_schedule` (`/tmp/live_paused20.jpg`, `/tmp/live_paused20_scene.json`), each `[icon + stat]` group is centered above `/3000` and the growth-rate pill, so 3-digit stats shift their colored circular icon (Vo pink mic, Da blue shoe, Vi yellow face) rightward relative to 4-digit stats. A fixed `xs[i] - 0.26 * gap` left bound therefore sliced through the Vo/Da icons on 3-digit rows, causing local multi-scale OCR to prepend a spurious leading digit (`646` → `1646`, `503` → `5503`) and trigger `StatFilter`'s jump guard (`incomplete week_schedule HUD`). In addition, when remote OCR absorbed two of the three `/3000` labels into `kind="icon"` boxes (Steps 47 and 53), only one `kind="text"` cap remained. `growth._detect_stat_icon` and `_stat_crop_box` now locate the axis-colored circular icon within each anchor-derived column strip, starting the crop past `icon_right + 1` and clamping before `next_icon_left - 2` (adapting to 2-, 3-, and 4-digit rows with zero hardcoded coordinates), while `missing_map_stats` also permits a single vertically aligned `text` cap and gates recovered values through `StatFilter.exceeds_jump_limit`.

### Lesson `残りターン数 0 +3` anti-aliased orange halo rows & multi-extra-turn resume (Wave 77C)

When a lesson enters added turns with `残りターン数 0 +3` (`/tmp/live_paused21.jpg`, W12 `Vo.レッスン` T9), the bright orange `+3` subscript (`V_peak=255`, `S_core=184..207`) includes 1px dim anti-aliased top/bottom fringe rows (`S ≈ 107..111`, `V ≈ 189..194`) that cross the orange HSV mask (`S > 100, V > 150`), stretching the digit's vertical bounding box from 13px to 15px and dropping `TM_CCOEFF_NORMED` against `cards.DIGITS["3"]` from `0.830` (margin `0.191`) to `0.619` (margin `0.147`). `lesson_hud._match_extra_digit` falls back to trimming outer rows whose peak orange energy (`S * V`) is `< 0.60 * peak` while keeping the strict `_match_digit(..., min_score=.65, min_margin=.20)` gate, and `lesson_turn_extra` reports `(1, N)` so `turns_left=1` preserves the added-turn dial contract while `road._added_turn_target` (shared by `restore_state_snapshot` and `resume_mirror`) advances a `turn_over=True` T8 snapshot into T9 (`turns_left=3`) and `play_battle` preserves `total = m.s.turn + (turns_left or 1) - 1 = 9 < max_turns = 11`.

### Lesson `0 +N` chroma-bled `+2` and extra-turn `max_turns` / turn-end advance (Wave 77D)

On 4:2:0 JPEG-encoded lesson frames (`hud-010.jpg`, `hud-011.jpg`, `残りターン数 0 +2`), chroma subsampling bleeds `S ≈ 110` orange into the top hollow of `2` while keeping the bottom fringe at `S ≈ 132` (`0.66 * peak`), defeating both raw and row-trimmed matching (`0.609 < 0.65`). `lesson_hud._match_extra_digit` now falls back to a per-pixel `S * V >= 0.60 * peak` core mask cropped to its tight bounding box under the same strict `_match_digit(..., min_score=.65, min_margin=.20)` gate. In `road.py`, `_align_lesson_extra_turns` / `_extend_max_turns` align `m.s.max_turns >= m.s.turn + extra_turns - 1` whenever a lesson rebuilds from verified HUD or restores a `max_turns == turn` snapshot at `0 +N`, and `_lesson_turn_end_advanced` recognizes `0 +N → 0 +(N - 1)` decrements while failing closed on stuck `+N → +N` even when `m.s.max_turns > total`.

### `Pドリンク所持上限` 5-row spurious placeholder & clipped `"D"` sliver (Wave 77E)

When a tall 5-line received drink (`特製ハツボシエキス`) pushes `手持ちのドリンク` down and held Row 1 (`センブリソーダ`, 6 lines, `y=0.527..0.693`, midpoint `cy=0.610`) falls `>= 0.055` below Rust's `0.54` fallback Y while held Row 3 (`初星スペシャル青汁`) is scroll-clipped so only a 12 px card sliver peeks above the modal bottom margin (`button("D", box=[0.0741, 0.8208, 0.85, 0.0125])`, `/tmp/live_paused23.{jpg,json}`), Rust `parse_drink_offers` emits 5 rows (`[recv, empty@0.54, held0, held1, sliver("D")@0.827]`). Previously `_bind_overflow_rows` only rebuilt from tiles when all 4 drink tiles were visible (`len(modal_tiles) == limit + 1`), wiping `dp.overflow_rows = []` (`wait_drink: incomplete overflow identities`). `_bind_overflow_rows` now identifies thin full-width trailing sliver buttons (`_is_clipped_overflow_sliver_button`, height `<= 0.55 * last_tile_h`, no Japanese effect text), excludes tile-interior OCR noise (`_inside_modal_tile_button`, e.g. `"ğ"`), verifies 1-to-1 vertical overlap between non-sliver held row bands (`_overflow_held_row_bands`) and the `limit - 1` visible held tiles, rebuilds the 4 rows with Row 3 textless so `_resolve_overflow_names(..., held_drinks=st.drinks)` reconciles the sole missing held drink from `state.drinks`, and generalizes the pixel-verified clipped-checkbox pigeonhole deduction across consistent `(あとN個選択, 残す primary/dim)` states so multi-step swaps (`deselect visible -> select received -> confirm 残す`) verify cleanly without ever tapping off-screen Row 3.

### `Pドリンク所持上限` full-body scroll viewport & `clipped_leading` state (Wave 77F)

On `/tmp/live_paused24.jpg`, the `Pドリンク所持上限` modal's right-side scrollbar spans the full content body between the top divider below `保持しておくドリンクを選んでください。` (`y ≈ 0.212`) and the bottom margin above `残す` (`y ≈ 0.835`), meaning `受け取ったドリンク` and `手持ちのドリンク` scroll together inside one `ScrollRect`. When swapping out a bottom-clipped held drink (e.g. slot 2 `初星スペシャル青汁`), `_overflow_list_swipe` derives a bounded vertical drag (`15%..85%` of `[held_hdr.bottom, min(footer.top, max_held_tile.bottom)]` at `x = footer.cx`, clear of icons and checkboxes) inside `手持ちのドリンク` (working whether a build scrolls only the held list or the full body), capped at `OVERFLOW_DRINK_MAX_CONSECUTIVE_SCROLLS = 3` (`OVERFLOW_DRINK_MAX_TOTAL_SCROLLS = 6`). After scrolling down pushes `受け取ったドリンク` above the top fold (`recv_hdr is None`), `_bind_overflow_rows` reconstructs the scrolled-down modal (`clipped_leading`, Row 0 textless with any partial `recv_tile` cross-checked against remembered `overflow_context`, all 3 held tiles visible below `手持ちのドリンク`) and verifies checkbox states via generalized single-boundary-row (`{0, limit}`) frame pigeonhole deduction so the controller can uncheck the revealed held drink, scroll back up to reveal Row 0, select the incoming drink, and confirm `残す`.

### Post-`再挑戦` battle intro, passive `N回発動済み` badge, and standalone `残りターン` dial (Wave 77G)

After confirming W18 final retry (`再挑戦` → `決定`, `20270101-095402` steps 121–130, `scene-246.jpg`–`scene-250.jpg`, `/tmp/live_paused25.{jpg,json}`), three display/transition artifacts occur before Turn-1 `SKIP` + 3-card hand settle:
1. Battle-start passive P-item toasts (e.g. `初星名刺ケース（白）`, `scene-247.jpg`/`scene-248.jpg`) render a blue `5回発動済み` pill that the detector classifies as `button(state="primary")`; `PopupRewardHandler._has_actionable_primary_button` ignores exact `^\d+回発動済み$` pills while keeping all actionable primary buttons fail-closed.
2. Battle-intro and Turn-1 deal frames (`scene-249.jpg`, `scene-250.jpg`, step 130 `1st | 伝われ~~~っ！ | + | 残りターン | Znd`) are `unknown` until `SKIP` appears; `_pending_final_retry_entry` inside `_pending_campaign_battle_entry` routes these confirmed post-retry frames through the bounded 54-frame `in-produce transition` budget (matching Attempt 1) and lets `resume_campaign` enter W18 Attempt 2 Turn 1 cleanly while unconfirmed/unrelated unknown screens still hit the 4-frame limit.
3. On Turn-1 exam frames where `"残りターン"` is a standalone top-left text box and `"12"` is a separate text box below it (`/tmp/live_paused25_scene.json`), flat element-order text concatenation can place `"4th"` immediately after `"残りターン"` if `"2nd"`/`"3rd"` drop out; `_resolve_battle_turns_left` resolves standalone `残りターン` headers strictly from the pure 1–2 digit dial text horizontally overlapping and immediately beneath the label (`turns_left=12`).
