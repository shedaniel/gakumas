# Setup from scratch

These steps take a bare headless Arch box with an Intel iGPU to a running game and a console on `:7000`. Every step was run on the reference box. Steps marked **user** need the person who owns the DMM account or root.

The code lives in the private repo `github.com/shedaniel/gakumas`. Clone it to `~/.t3/projects/gakumas`, the path the unit files expect (§6 covers other paths). `<repo>` below means that clone.

**Offline policy audit.** From the repository root run `python3 tools/check_policy_tags.py` with standard Python 3. It compares active markers in `crates/*/src/**/*.rs` and `server/gk/**/*.py` with [the decision policy](decision-policy.md#replacement-checklist). Use `rg -F 'POLICY[BATTLE-06]' crates server/gk docs/decision-policy.md` to trace an example. Repeated sites can share an ID. Malformed markers or an ID present on only one side fail the check. It cannot find an unmarked choice or verify the reasoning. No build, game or service is needed.

Paths below use the reference layout. Big data sits on a second disk and is symlinked back:

| Path used by the code | Real location | What |
|---|---|---|
| `~/games/gakumas` | `/media/gakumas/game` | Game files (`gakumas.exe`, v3.6.1+) |
| `~/.dmmgameplayerfastlauncher` | `/media/gakumas/dgpfl` | Launcher data: token, DW-Proton, Proton prefixes |
| `<repo>/data` | `/media/gakumas/data` | Logs (`data/logs/`), later recordings and labels |
| `<repo>/DMMGamePlayerFastLauncher` | (in repo, git-ignored) | Launcher clone |

On one disk, use plain directories at the left-hand paths. To move later, stop everything, `mv` the directory, and `ln -s` it back. The game finds its files through DMM's own config, so a move does not need a reinstall.

## 1. Packages (**user**, root)

```sh
pacman -S --needed vulkan-intel lib32-vulkan-intel vulkan-icd-loader lib32-vulkan-icd-loader \
  mesa lib32-mesa libva-intel-driver intel-media-driver \
  xorg-xwayland weston xorg-server xf86-video-dummy \
  ffmpeg gst-libav gst-plugins-good gst-plugins-bad gst-plugins-ugly lib32-gst-plugins-base \
  winetricks cabextract lib32-freetype2 imagemagick chromium \
  pipewire wireplumber pipewire-pulse
```

- multilib must be enabled in `/etc/pacman.conf` for the `lib32-*` packages.
- `intel-media-driver` provides VAAPI H.264 encoding (`/dev/dri/renderD128`). Without it, the stream falls back to JPEG.
- `wireplumber` and `pipewire-pulse` carry the game's sound to the console (architecture.md, Streaming, Audio). DW-Proton plays through PipeWire, but without a session manager its streams get no ports and are never linked, and ffmpeg records PipeWire only through pipewire-pulse. Without them everything else works and the console's speaker shows no sound. Their user units are enabled in §6.
- `rtkit` is not installed, and the box does not need it. Without it, the xdg realtime portal reports `RTTimeUSecMax = 0`, and PipeWire's client module-rt in the game sets `RLIMIT_RTTIME` to 0. The kernel then SIGKILLs the game every few minutes. `gk-gamehost` prevents this by launching the game with `DISABLE_RTKIT=1` (display.md, Solved: the kernel SIGKILLs the game). If you launch the game any other way, set that variable yourself.
- `xorg-server` with `xf86-video-dummy` is only needed for the software fallback display (see [display.md](display.md)).
- Also install `uv` for Python, `pnpm` and Node for the web UI, `rust` (`cargo`) and `clang` for the compiled Rust exam search extension (with `mold` linking via `tools/setup/rust_fast_build.sh`), and `gh` to fetch DW-Proton.
- The user must be able to open `/dev/dri/renderD128`. It is world-accessible on Arch. Check with `ls -l /dev/dri`.

## 2. Launcher (DGPFL) and DW-Proton

```sh
cd <repo>
git clone --depth 1 https://github.com/fa0311/DMMGamePlayerFastLauncher.git
(cd DMMGamePlayerFastLauncher && uv sync --no-default-groups)

mkdir -p ~/.dmmgameplayerfastlauncher && cd ~/.dmmgameplayerfastlauncher
gh release download dwproton-11.0-18 -R dawn-winery/dwproton-mirror \
  -p 'dwproton-11.0-18-x86_64.tar.xz' -p 'dwproton-11.0-18-x86_64.sha512sum'
sha512sum -c dwproton-11.0-18-x86_64.sha512sum && tar xf dwproton-11.0-18-x86_64.tar.xz
```

- The reference clone is at commit `fe42d3d` ("feat/proton-launch"). Its `docker/proton/dgp-proton` wrapper is what makes CrackProof games start under Proton.
- Plain Wine does not start the game. Use DW-Proton, plus the DXVK pair from step 5.

All launcher commands run from the clone directory with:

```sh
cd <repo>/DMMGamePlayerFastLauncher
export DGP_PROTON=~/.dmmgameplayerfastlauncher/dwproton-11.0-18-x86_64
export DGP_LAUNCH_PREFIX=$PWD/docker/proton/dgp-proton
```

The CLI is `uv run --no-sync python DMMGamePlayerFastLauncher/cli.py <cmd>`.

## 3. Login (**user**)

The box has no browser display, so the login uses a pasted code:

1. Run `uv run --no-sync python ../tools/login_url.py` and give the URL to the user.
2. The user opens it on their own machine, logs in, and pastes back the final `…/login/success?code=…` URL.
3. Run `uv run --no-sync python ../tools/login_code.py '<that URL>'`. It prints `result_code: 100` on success and writes `~/.dmmgameplayerfastlauncher/token.json`.

Credentials never pass through the agent. Only the one-time code does. The box's IP is in Japan, so no VPN is needed. Elsewhere, DMM needs a JP exit.

## 4. Install the game

A display must be running for the installer windows, so start the services in step 6 first (`systemctl --user start gk-display`) or use any X server.

```sh
DISPLAY=:101 uv run --no-sync python DMMGamePlayerFastLauncher/cli.py add gakumas
DISPLAY=:101 uv run --no-sync python DMMGamePlayerFastLauncher/cli.py install gakumas --agree
```

This downloads about 10 GB into `~/games/gakumas`.

## 5. Proton prefix

The game runs in `~/.dmmgameplayerfastlauncher/proton-fork` (the default in [config.py](../server/gk/config.py)), not in the launcher's default `proton` prefix:

```sh
DISPLAY=:101 tools/setup/prefix.sh
```

The script runs `wineboot`, then `winetricks corefonts powershell`, then the game's own `VC_redist.x64.exe`. `winetricks vcrun2022` aborts in its 32-bit step, and WebView2's installer hangs under Wine. The game does not need either.

The first launch is slower, because `launch.cmd` captures CrackProof's `usrdrv*.sys` driver into `C:\dgpfl-drivers` and registers it as a service.

Then install the DXVK pair that the in-game web views need. Without it, the game freezes entering the home screen:

```sh
tools/setup/dxvk.sh
```

It downloads `d3d11.dll` and `dxgi.dll` from gakumas-launcher-fork (pinned commit, GE-Proton10-31 build) and checks their SHA-256. It copies them into the game folder and its `VuplexWebViewChromium` folder. Run it again after a game update replaces those folders.

## 6. Services

```sh
cd <repo>/server && uv sync
cd <repo> && cargo build --release -p gk-py   # optional: builds target/release/libgk_py.so (23–33× faster exam search & memsets)
cd <repo>/web && pnpm install && pnpm build
ln -s <repo>/ops/gk-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gk-gateway gk-gamehost gk-perception gk-actions
systemctl --user enable --now wireplumber pipewire-pulse.socket   # game sound
loginctl enable-linger $USER        # **user**: keeps user units running without a login session
```

`gk-gamehost` pulls in `gk-display`, which pulls in `gk-compositor`. It then launches the game in the transient unit `gk-game`. The first viewer to turn sound on makes the game host create the PipeWire null sink `gk-game` (`pw-cli create-node`, lingering in the PipeWire daemon); WirePlumber then routes the game into it. Nothing to configure by hand. [architecture.md](architecture.md) has what each unit does.

`uv sync` also installs perception's packages: numpy, OpenCV (headless), RapidOCR, ONNX Runtime and OpenVINO. The first start of `gk-perception` downloads the PP-OCRv5 mobile models (about 20 MB) into the RapidOCR package folder.

For the fastest decoder, browsers need a secure context. Serve the console over HTTPS on the tailnet (port 443 was already taken on the reference box):

```sh
tailscale serve --bg --https=7443 http://127.0.0.1:7000
```

Then open `https://<machine>.<tailnet>.ts.net:7443`. Plain `http://<ip>:7000` keeps working with the MSE decoder.

The unit files hard-code the repo at `%h/.t3/projects/gakumas`. On another checkout path, edit `WorkingDirectory`/`ExecStart` in every `ops/gk-*.service` that has them, and the `--log=` path in `ops/gk-compositor.service`.

### Fast Rust iteration builds (`dev-release`, `sccache`, `mold`)

Final shipping binaries use `[profile.release]` (`opt-level = 3`, `lto = "thin"`, `codegen-units = 1`) untouched. For fast local/worktree iteration, install user-space `sccache` + `mold` (no root/sudo needed; requires `clang`):

```sh
tools/setup/rust_fast_build.sh
```

The script is idempotent, verifies official SHA-256 digests, installs pinned `sccache` (`v0.21.0`) and `mold` (`v3.0.0`) into `~/.local/bin/`, and updates `~/.cargo/config.toml` (backing up any existing file and preserving unrelated sections) with:

- `[build]`: `rustc-wrapper = "<HOME>/.local/bin/sccache"`
- `[env]`: `SCCACHE_DIR = "/media/gakumas/cache/sccache"` (if `/media/gakumas` exists and is writable, else `<HOME>/.cache/sccache`) and `SCCACHE_CACHE_SIZE = "10G"`
- `[target.x86_64-unknown-linux-gnu]`: `linker = "clang"` and `rustflags = ["-C", "link-arg=-fuse-ld=<HOME>/.local/bin/mold"]`

Workspace `Cargo.toml` defines `[profile.dev-release]` (`inherits = "release"`, `lto = "off"` — string `"off"` to actually disable local ThinLTO, `codegen-units = 256`, `incremental = true`, with per-package `opt-level = 0` overrides on `gk-py` and `gk-produce-ui` while keeping `gk-rules`, `gk-exam`, and `gk-produce` at `-O3`). When building `--profile dev-release` (or `--fast`), `tools/exam/build_rust.py` clears `RUSTC_WRAPPER=""` so incremental workspace crates bypass `sccache` IPC overhead while `--profile release` keeps `sccache` enabled. Build and verify `gk_py` with:

```sh
server/.venv/bin/python tools/exam/build_rust.py --fast          # --profile dev-release (fast iteration)
server/.venv/bin/python tools/exam/build_rust.py                 # --profile release (shipping binary)
~/.local/bin/sccache --show-stats                                # verify cache hits & zero errors
```

### WebAssembly (`wasm32-unknown-unknown`) engine build

The portable Rust core (`gk-rules`, `gk-exam`, `gk-produce`, `gk-produce-ui`, `gk-wasm`) compiles directly to `wasm32-unknown-unknown` with zero filesystem I/O or thread spawning at runtime (`web-time::Instant` + single-thread `gk_exam::clamp_workers`):

```sh
rustup target add wasm32-unknown-unknown
cargo check --target wasm32-unknown-unknown -p gk-rules -p gk-exam -p gk-produce -p gk-produce-ui -p gk-wasm
cargo build --target wasm32-unknown-unknown --release -p gk-wasm   # emits target/wasm32-unknown-unknown/release/gk_wasm.wasm
```

`gk.exam._rust` resolves `libgk_py.so` deterministically in this order:
1. `GK_PY_SO=/path/to/libgk_py.so` (explicit override; highest precedence).
2. `GK_PY_PROFILE=dev-release` (or `release`) → `target/<profile>/` only.
3. Unset → `target/release/` first, falling back to `target/dev-release/` only when `target/release/libgk_py.so` does not exist (so production `gk-actions` never silently downgrades from `release`).

### Proton audio under load

On a dedicated Linux game box, opt in to 1,024 frames per PipeWire cycle while `gk-game` is active. This affects other clients on the same graph. Android capture needs no PipeWire change. From the repository root, install the rule before the next normal boot (or before the first PipeWire start). **Do not restart PipeWire during a game.**

```sh
install -Dm644 ops/gk-game-quantum.conf ~/.config/pipewire/pipewire.conf.d/80-gk-game-quantum.conf
pw-config -N -r merge node.rules
```

Expect a `node.name` match for `gk-game` and `node.force-quantum` of 1024. Remove that drop-in to revert at the next daemon start. Once game sound is playing, run `python tools/latency/audio_quantum.py -n 13` for a read-only sample. Check the sink's effective QUANT and ERR increases for each stream. A follower's requested quantum can still read 480. Use `pw-metadata -n settings 0 clock.force-quantum` to check for a separate session override.

Only on a dedicated test session, `python tools/latency/audio_quantum.py --compare` temporarily forces **all user audio** to 256, 512 and 1024 frames in turn. It collects eight snapshots per size, ignores the initial empty snapshot and restores the prior numeric override on exit or interruption. Record the old value first in case of a hard kill, then restore it if needed with `pw-metadata -n settings 0 clock.force-quantum <old-value>` (0 clears the override). Compare only samples where the sink actually used the requested size. Run `python -m unittest discover -s tools/latency -p test_audio_quantum.py` for mocked checks with no session changes.

For viewer playback, use Node 22.18+ and run `cd web && node --test tests/audioPlayout.test.mjs`. From the repository root, `server/.venv/bin/python tools/latency/audio.py viewer ws://127.0.0.1:7000/ws/media 30 --playout` sends measured arrival times to `tools/latency/audio_playout.mjs` for replay through the viewer scheduler. This measures transport jitter without browser decoding or speaker output.

## 7. Check it works

| Check | Command | Expect |
|---|---|---|
| Units up | `systemctl --user list-units 'gk-*'` | gateway, gamehost, display, compositor running; gk-game `active (exited)` |
| GPU display | `ls -l /proc/$(pgrep -x Xwayland)/fd \| grep renderD` | a `renderD128` fd |
| Game on GPU | `grep -A3 'Direct3D:' "<prefix>/pfx/drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas/Player.log"` | `Renderer: Intel(R) Iris(R) Xe Graphics`, not llvmpipe |
| Frame | `curl -o f.jpg localhost:7000/api/frame.jpg` | the game screen |
| Frame rate | `ffmpeg -f x11grab -framerate 30 -video_size WxH -i :101+X,Y -t 10 -f framemd5 - \| grep -v '^#' \| cut -d, -f6 \| sort -u \| wc -l` (region from `/api/status`) | about 180 distinct frames in 10 s on an animated screen (GPU). Software rendering gave 0 |
| Console | open `http://<tailnet-ip>:7000` | live view, Game panel shows `running` |
| Sound path | `pw-link -l \| grep -A2 gakumas` and `pactl list short sources \| grep gk-game` (pactl is in `libpulse`) | the game's `output_FL`/`output_FR` linked to `gk-game:playback_FL`/`FR`; a `gk-game.monitor` source. Before any viewer turned sound on, the sink may not exist yet |
| Sound | `server/.venv/bin/python tools/latency/audio.py viewer ws://127.0.0.1:7000/ws/media 10 /tmp/game.opus`, then `ffmpeg -i /tmp/game.opus -af volumedetect -f null - 2>&1 \| grep volume` | about 50 packets/s, age a few ms; a mean volume well above −91 dB while the game plays sound (BGM, unless muted in its own settings). In the console (HTTPS URL), the speaker button turns sound on; Advanced → Sound shows kbps and the queue, Audio buffer shows target, refills and drops |
| Perception | `curl -s localhost:7000/api/scene \| head -c 300` | a scene with `elements`, a few seconds after the screen settles |
| Recogniser | `server/.venv/bin/python tools/agent/recognise.py live` | element list, and a boxed copy in `data/shots/boxed/live.png` |
| Actions | `server/.venv/bin/python tools/agent/run.py home` | steps ending in `done`, the game on its home screen |
| Offline setup gestures | From the repository root with a matching `gk-py` build, run `GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --no-sync --with pytest python -m pytest -q server/tests/agent/test_setup_targets.py server/tests/agent/test_rental_picker.py server/tests/agent/test_account_guard.py`. | Replays archived setup views and synthetic frame transformations without game input. The [Wave 76D](waves/wave-76d.md) cases reconstruct the rental filter and refresh sequence in temporary storage without the live archive. [Wave 76I](waves/wave-76i.md) covers the post-rental wait, expiry and missing Next recovery with a temporary data directory. A missing `guard_authorize_tap` means the extension needs rebuilding before checking AccountGuard. |
| Offline Produce screen planners | From the repository root with the release Python extension built, run `GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --no-sync --with pytest python -m pytest -q server/tests/agent/test_handlers.py`. | The `server/gk/agent/handlers/` package ships with the server. Tests exercise scratch and caller-owned state without a game connection. Keep `server/gk/agent/produce.py` as the controller module. |
| Abandon active produce | `server/.venv/bin/python tools/agent/run.py produce-abandon confirm=1` (default `confirm=0` refuses with zero taps) | confirms explicit abandon dialog with `produce_guard.classify_danger` safety checks on every frame, clears post-abandon screens via `home()`, and verifies Home shows plain `プロデュース` (no `プロデュース中`) |
| Finish & reroll produce memory | `server/.venv/bin/python tools/agent/run.py produce-memory mode=reroll` then `mode=choose pick=after` (or `before`/`current`); offline check: `cd server && GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest -q tests/agent/test_produce_memory.py` | picks anchor-derived `自動撮影` cell (`photo_index`, default `6`), generates Memory A to `/tmp/memory_a.{jpg,json}`, verifies `再生成` modal has only safe material/ticket/マニー/無料 cost (zero `ジュエル`/real-money/AP/deletion), pauses on `獲得するメモリーを選択してください` with `/tmp/memory_b.{jpg,json}`, then `mode=choose` confirms `pick` and verifies plain `プロデュース` on Home |
| Contest | `server/.venv/bin/python tools/agent/run.py contest fights=1` (uses one attempt) | steps ending in `done` with WIN or LOSE against the weakest opponent, back on home |
| Produce account guard | Leave `GK_ACCOUNT_GUARD=shadow` (default) for rollout. With the full `master/customs.json` catalog installed, run `GK_DATA=/media/gakumas/data cargo test -p gk-produce-ui` and `cargo build --release -p gk-py` from the repository root, then `GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --with pytest python -m pytest -q server/tests/agent/test_account_guard.py server/tests/agent/test_produce_guard.py`. | Shadow records denials in `guard_audit[].account_guard` and blocks account danger. `GK_ACCOUNT_GUARD=enforce` requires both gates to approve. A missing `guard_authorize_tap` logs a warning in shadow and blocks in enforce. Rebuild the extension in the same checkout and point `GK_PY_SO` at its output. |
| Replay archived AccountGuard decisions (75I) | Build the extension above in this checkout. To reproduce the lower-load 75I verification build, use `CARGO_BUILD_JOBS=2 CARGO_PROFILE_RELEASE_LTO=off CARGO_PROFILE_RELEASE_OPT_LEVEL=0 CARGO_PROFILE_RELEASE_CODEGEN_UNITS=64 cargo build --release -p gk-py` for both versions. Run `GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --no-sync python tools/agent/replay_account_guard.py /media/gakumas/data/produce`. Replace the final path with any directory containing `runs/` and `evidence/`. Append `--max-denials N` to fail if more than N taps are denied. | Offline, read-only JSON. Review `unscored` and `checked` alongside `denied`. The limit covers denials only. Run the guard pytest command above with `server/tests/agent/test_account_guard_replay.py server/tests/agent/test_memory_finish.py server/tests/agent/test_ocr_noise_fuzz.py` appended for the fixture, wiring and danger checks. For the download recovery tests, use the same pytest invocation with `server/tests/agent/test_day_reset.py -k data_download` as the only test selection. |
| Card-offer reroll | `GK_OFFER_REROLL=0` in the `gk-actions` environment turns off rerolling weak skill-card offers (default on; no other setup). Check: `cargo test -p gk-produce reroll` and `cd server && GK_DATA=<data dir> uv run --no-project --with pytest -- python -m pytest tests/agent/test_offer_reroll.py` (needs `cargo build --release -p gk-py`) | rerolls only on the plain offer screen via the strict `check_card_reroll_tap` gate (docs/architecture.md, Card-offer reroll); steps distinguish `requested reroll`, verified confirmation and cancellation |
| Expanded reroll confirmation | From the root run `cargo test -p gk-produce --test guard_tests`. Rebuild `gk-py` with `cargo build --release -p gk-py` before the next idle deployment. | `reroll_confirm_expanded_w12_requires_complete_free_allowance` checks the translated-width text of the W12 capture `data/produce/reviews/20261212-w12smoothie.json`. It rejects missing and duplicate fields, mismatched counts, payment terms and a disabled confirmation. The previous extension cancels the expanded prompt. |
| Resume an interrupted live lesson | From the repository root, verify `/api/frame.jpg` still shows the matching lesson or its stat gain banner. Confirm the queue is empty and nobody is playing manually. With the exact previous JSON filename stem as `RUN_ID` and the same `IDOL`, run `server/.venv/bin/python tools/agent/run.py produce-play "idol=$IDOL" "resume_lesson=$RUN_ID" dry_run=0 deals=16 think=1 max_steps=3000`. Use the matching plan override when applicable. | Only the latest stopped or failed live handoff can resume with a matching confirmed schedule. The existing lesson continues into a new log segment. Setup and Home stop this mode. Offline check from `server/` with `GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_resume_lesson.py`. |
| Replay saved Produce pauses offline | From the repository root after building the release Python extension, run `GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --no-sync --with pytest python -m pytest -q server/tests/agent/test_ocr_noise_fuzz.py`. | The [replay helper](../server/tests/agent/pause_replay.py) reads [saved elements](../server/tests/agent/fixtures/pauses/scenes.json) and the test copies [one training record](../server/tests/agent/fixtures/pauses/customs.json) into pytest’s temporary data root. No running game, archived screenshots, or account data required. |
| Audit weekly stat jumps offline | From the repository root with the matching release extension, master data and local OCR models, run `GK_DATA="$PWD/data" server/.venv/bin/python tools/agent/audit_stat_jumps.py data/produce/runs/20261231-*.jsonl`. For the isolated regression cases run `GK_DATA="$(mktemp -d)" PYTHONPATH="$PWD/server" uv run --project server --no-sync --with pytest python -m pytest -q server/tests/agent/test_stat_filter.py server/tests/agent/test_growth_handoff.py -k 'kotone_week16 or legitimate_gains or over_limit_read or map_prefix_recovery or verified_reward_and_matching or extreme_recovery'`. | The [Wave 76K](waves/wave-76k.md) audit compares successive logged totals and saved schedule scenes against their preceding checkpoints. It uses local OCR for suspect columns. Omitted scenes have no image to replay. Tests need the extension and no private archives. |
| Observe a Produce controller stop | From the repository root, run `server/.venv/bin/python tools/agent/watch_produce_stop.py --next` as a supervised shell task before the next controller launch. Wait for `armed`, then wait on the process for a terminal JSON alert. For a current or just-ended run, omit `--next`. Configurable `--quiet 120` warns after 120 seconds without progress. Exit 0 means done. Inspect the reason on exit 1. This read-only listener neither starts nor resumes the game. No unit installation is needed. Run the offline fixtures from `server/` with `uv run --with pytest -- python -m pytest -q tests/agent/test_watch_produce_stop.py`. |
| Save offer and training evidence | While a produce-play action runs, use `server/.venv/bin/python tools/agent/watch_offers.py data/produce/reviews/<run-id>-offers` from the repository root. For regression tests use `cd server` and `GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_training_grid.py tests/agent/test_selected_schedule.py tests/agent/test_offer_reroll.py` after rebuilding gk-py. | The read-only watcher writes timestamped scene JSON and a nearby JPEG from the gateway, plus six seconds after relevant scenes, until this action ends. Use the JSON for the decision and check the JPEG visually since it can be slightly later. |
| Produce Challenge and event audit | From the repository root run `TZ=Asia/Tokyo nice -n 15 python3 tools/agent/challenge_audit.py '2026-12-12 17:26' '2026-12-12 18:54:59'` and repeat with `'2026-12-12 19:13'` alone for the second window through now. Use `--data <data dir>` for another local data root. Use `server/.venv/bin/python` with `--events` to also recompile the event text in **all** local stages and trace configs, independent of the journal window. For offline regressions run `CARGO_BUILD_JOBS=1 nice -n 15 cargo build --locked -p gk-py`, then `(cd server && GK_DATA="$PWD/../data" GK_PY_SO="$PWD/../target/debug/libgk_py.so" GK_RUST_WORKERS=1 nice -n 15 uv run --no-project --with pytest -- python -m pytest -q tests/agent/test_challenge_battle.py)`. | The read-only audit uses the local user journal, run snapshots and trace rows. It prints warning counts, saved class weeks and trigger counts, last rival multiplier and opening observed versus simulated Focus and score boost. Use the normal Rust extension deployment for the live services. The debug override applies only to the test command. |
| Produce timing across resumes | From the repo root on the game host, run `python3 tools/agent/produce_time.py 20261212-082537 20261212-092213`. Substitute unique first and last run ID prefixes. Use `--runs <data dir>/produce/runs` for another data root, or `--journal actions.log` for a saved `journalctl --user -u gk-actions -o cat` export. Use the original host timezone (`TZ=Asia/Tokyo` for the December example). | Read-only JSON in seconds from consecutive completed live run snapshots and the matching journal. The [Agitato timing review](../about/produce-timing-review.md) covers five segments with four gaps. |
| Produce interruptions | On the Linux game host, run `python3 tools/agent/produce_interruptions.py 20261212-082537 20261212-092213` and `python3 tools/agent/produce_interruptions.py 20261212-101342 20261212-145742` from the project root. Use `--root` for an alternate run directory. | Reads `data/produce/runs` and the local user journal for `gk-actions`. Matches each saved live segment by service process, action ID and run filename. Reports categories, end times in JST and separate unsuccessful live preflight attempts. Requires retained journals. Review the raw reasons before applying the categories to another run. |
| Road stage timing | `python3 tools/agent/stage_time.py --since -6h [--plays]` | One block per road battle: its phases in seconds, then the seconds per play and per turn change, with and without a status read. Runs from 2026-12-10 on also log `timing` lines, and the block then gives their per-play means. It also counts the searches ahead used and dropped, the turn-change guesses that held, and the status lists that changed the mirror. It reads the gk-actions journal only (docs/architecture.md, Battle timing) |
| Skill-card offer fit | `GK_DATA=<data dir> python3 -I tools/agent/offer_fit.py [--runs <data dir>/produce/runs] [--master <data dir>/master]` | per plan: the offers found in the produce run logs, their rarity mix against the pool, the model (`OFFER_RARITY_WEIGHTS`) and the old guess with binomial p, the upgraded share, each 授業 offer with the family all its cards share, the おすすめ-family share of the other offers, and the legend offers. Read-only, stdlib only (docs/architecture.md, Skill-card offers) |
| Battle HUD stillness | `python3 tools/agent/hud_still.py capture DIR SECONDS`, then `… check DIR --since HH:MM` | Saves `/api/frame.jpg` at 10 Hz (read-only), then measures how much each HUD region the road reads use changes while the game waits for a play. Every region changes (docs/display.md, Battle frames never hold still) |
| Battle frame signals | `python3 tools/agent/hud_still.py capture DIR SECONDS` during a battle, then `GK_DATA=<data dir> server/.venv/bin/python tools/agent/live_signals.py DIR [--ocr N]` | `N distinct frames: SKIP shown on …, a detail box on …`; with `--ocr N`, the SKIP pixel check against the OCR read on N frames (`{(ocr, local): count}`, all on the diagonal) and each detail box's title read with the card it matches. Read-only; the OCR runs on GK_OCR_URL or the local recogniser (slow, use `nice`) |
| Produce and battle inventory | With Node 22.18+ and web dependencies installed, run `cd web && node --test tests/*.test.mjs && pnpm build`. Refresh the gateway console on :7000. | In `#/produce`, open a populated run. Check Deck counts, upgraded copies, P-Items and numbered P-Drinks. Hover a row, pin with Enter or tap, switch to 原文 and dismiss with Escape or an outside tap. In Live → Battle, inspect Pアイテム and 山札. Check narrow and wide widths in light and dark mode. No game input or restart is needed. |
| Recent steps | From `web/`, run `node --test tests/produceSteps.test.mjs && pnpm build`. From `server/`, run `GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_produce.py -k 'in_produce_heal_transition_waits or live_payload_and_bus_emit'`. | Refresh Live → Produce → Recent steps. Consecutive waits share a count and time range. Old events work immediately. Future logs include wait classification once the updated actions process is loaded. |
| Decision preview replay | With the gateway and catalogue available, run `cd web && pnpm dev --host 127.0.0.1 --strictPort` and open `http://127.0.0.1:5173/tests/decisions.html`. The development fixture uses `web/tests/midterm.mjs`, derived from the second decision in midterm trace 1797087333 and the captured score panel. It mounts both panels without opening the stream or sending game input. | At 300 and 440 px check 一発勝負, Drink 1 · 初星水, Drink 2 · 初星ホエイプロテイン and ステップの基本+ with art and values 2,668.5, 2,659.7, 2,621.1 and 2,610. Hover and activate the headline and rows, dismiss with Escape and expand Skip. Previous decision shows sample shop targets. Stop Vite with Ctrl+C. Ship with the web build alone. |
| Weekly Produce chart | After `cd web && node --test tests/*.test.mjs && pnpm build`, use the same Chromium and Playwright setup as below. From the repo root run `mkdir -p /tmp/gk-produce-weekly-web` then `NODE_PATH="$(dirname "$(dirname "$(readlink -f "$(command -v playwright)")")")" node web/tests/produceWeekly.cjs /tmp/gk-produce-weekly-web`. Optionally append a real snapshot, run detail or sidecar JSON file such as `/tmp/gk-produce-weekly-real.json` containing `weekly_forecasts`. | Uses the served bundle on :7000. In the isolated tab, fixture responses replace the APIs and WebSockets and non-GET requests are blocked. Checks saved and Live views, keyboard, pointer, touch, grade labels, gaps, missing data and a single reading. Inspect `weekly-{saved,narrow,live,single}.png` in the output directory. With an archive, `weekly-replay.png` shows only its weekly readings and any recorded result. |
| Produce chart browser replay | Requires the gateway on :7000, archived 20261212-164107 Agitato run, Chromium and Playwright as for Console UI below. From the repo root run `NODE_PATH="$(dirname "$(dirname "$(readlink -f "$(command -v playwright)")")")" node web/tests/produceCharts.cjs`. For forecast coverage append the W14 event JSON from `tools/agent/produce_forecast_replay.py --out <new-file>` and optionally an existing screenshot directory. | The test intercepts the run list, detail and live responses inside Chromium and blocks WebSockets and non-GET requests. It checks W15 #24 unscored choices, W14 #9 exam estimates, keyboard navigation, dark and light layouts. With a forecast it also checks each mean and interval in Produce and Live → Produce, including grade spans, keyboard and tap details for individual outcomes, and exact and multiple grade crossings at 340 px. |
| Produce grade scale | The web build includes `web/src/lib/produceGrades.json`. After a master update, regenerate it from the pinned 初 data with `python3 tools/agent/produce_web_grades.py` from the repo root (reads `$GK_DATA/master/produce_hajime_legend.json`, default `data/master`). Run `(cd web && node --test tests/produceDecision.test.mjs && pnpm build)`. | The generator checks the master pin and group. The test compares every cutoff with `crates/gk-produce/src/rating.rs` and checks both sides of each boundary. Refresh the console after building. |
| Produce decision panel | With Node 22.18+ and web dependencies installed, run `cd web && node --test tests/*.test.mjs && pnpm build`. From `server/` run `uv run --no-project --with pytest -- python -m pytest tests/agent/test_produce.py -q -k "event or post_midterm_select_loop or lesson_download"` with the release Rust extension built. Once actions are idle, run `systemctl --user restart gk-actions` for event telemetry and refresh the console. | Open `#/produce`, select a run with scored steps, step back under Decisions and reload the run list. The same comparison stays selected. Check **Final Produce 評価値** on a decision with recorded forecasts. Hover, tap or focus a plot to verify its simulation count and 95% confidence interval for the mean. Older exam-only picks show **Avg. gain** with the reference and optional ±1 SE. Verify the separate Stats chart using Home, arrows and End on a run with changing stats. **Latest** resumes following new choices. Live → Produce also shows the active turn during battles. On a lesson with a recorded drink forecast, open **Details** in Decisions and check the starting slots, keep values and replacement chances. Live → Battle shows the same forecast and **Lesson value** ranking for the active lesson. A selected move goes from **Pending** to **Played** when the battle feed confirms it. |
| Console UI (dev) | `cd web && pnpm dev`, then `node tools/web/screenshot.cjs http://127.0.0.1:5173/#/live <outdir>` | Vite on :5173 proxies `/ws`, `/api`, `/zukan` and `/status` to the gateway (`GK_GATEWAY`, default `http://127.0.0.1:7000`). The script writes `desktop.png`, `desktop-dark.png` and `phone.png` (390 px). It never clicks. To try the console against a different data dir without touching the live gateway, run a second one: `cd server && GK_PORT=7010 GK_DATA=<dir> .venv/bin/gk-gateway`, then `GK_GATEWAY=http://127.0.0.1:7010 pnpm dev`. It needs Playwright and `/usr/bin/chromium` (`CHROMIUM` overrides) |
| Mac OCR helper | `curl -s localhost:7000/api/scene \| grep -o '"by": *"[a-z]*"'` | `"by": "remote"` once §8 is set up |
| P図鑑 | in the Actions tab, run **Scrape P図鑑 skill cards** then **Read P図鑑 skill cards**, and the same for P items and P drinks (or `tools/agent/run.py zukan-card`, `zukan-read-card`, …) | the P図鑑 view fills; `curl -s localhost:7000/api/zukan \| head -c 200`; `tools/agent/zukan_check.py` reports no tile under 0.3 |
| Exam rule DB | after a new P図鑑 scrape (or a parser change in `server/gk/exam/effects.py`): build `gk_py` first (`cargo build --release -p gk-py` or `tools/exam/build_rust.py --fast`, or set `GK_PY_SO`), then run `GK_DATA=<data dir> server/.venv/bin/python tools/exam/compile_rules.py --partial`, add `--stages <data dir>/road/stages` to recompile the saved stage configs too (it prints each stage's events and items still unknown, `partial: […]`), then commit `server/gk/exam/rules/cards.json`, `items.json` and `drinks.json` (each zukan OCR spelling kept as an extra key carries `alias_of` its master name; docs/architecture.md, OCR names resolve to masterdata) | prints `cards / items / drinks: N — ok …, partial …, override …` (plus `item_spec N` for `items`) and lists any cards/drinks still partial; fails closed before writing if `gk_py` is absent or missing `parse_p_item` / `p_item_challenge_path`; fix one by adding its rules to `server/gk/exam/rules/overrides.json` (rule language: docs/architecture.md, Exam rules) and recompiling. `tests/exam/test_rules.py::test_db_matches_the_parser` fails while `cards.json` is stale and `tests/exam/test_pitems.py::test_checked_in_items_json_preserves_item_spec` fails if `items.json` is stale or missing `item_spec`. The engine, emulator and road agent read only the rule DB (`GK_RULES` points at another rules directory), never `zukan.json` |
| Exam master data | `GK_DATA=<data dir> server/.venv/bin/python -I tools/exam/masterdata.py` (about 2 min: fetches ~240 MB of YAML, parses it, deletes it), then `tools/exam/master_stages.py [--write]` to check the saved stages, and `tools/exam/mastercheck.py [--cards|--items] [--out f.json]` to check the rule DB | prints `master 1d29cc81 → <data dir>/master: 10 road schedules, 242 stages, 14 idols' rivals, 165 exam configs, 939 cards, 1129 items, 29 drinks, 249 customisable cards (1464 picks rendered, 4 left out), hajime legend (5 lesson tiers, 149 auditions, 132 event choices, 167 idol cards)` then `support cards 218 (1308 skills, 555 events); memories 585 abilities, 21 gifts, 24 tags`, and writes `<data dir>/master/road.json`, `cards.json` (with each card's `unlock_plv`, the producer level a produce needs to offer it; an extract from before 2026-12-12 lacks it: rerun), `items.json`, `drinks.json`, `customs.json` (every card's カスタマイズ options and each pick rendered as card text; docs/architecture.md, Card customisations), and `supports.json` (every support card with per-level skills, events and level caps) and `memories.json` (memory abilities, pre-made memory gifts, tags; docs/architecture.md, Support card and memory catalogs; a box extracted before 2026-12-12 lacks them: rerun, no restart needed beyond `gk-actions` for the resolver), and `produce_hajime_legend.json` (定期公演『初』 レジェンド metadata, 18-week schedule, lesson tiers, midterm/final exam configs/curves/rivals/gimmicks, consult costs, event choice outcomes, and idol card plans; read by `gk.exam.produce_master`). A box set up before 2026-12-10 has no `customs.json` / `drinks.json` / `produce_hajime_legend.json`: rerun the script, then restart `gk-actions` so the agent picks it up. The source is [gakumasu-diff](https://github.com/vertesan/gakumasu-diff) (the game's master data dumped from the client) at the commit pinned in `server/gk/exam/master_pin.json`, the one place a gakumasu-diff SHA is set (`--commit` extracts another without moving the pin). That repo has **no licence**, so its data is fetched at setup and never committed. It is untrusted input: it lands in its own directory, is read with PyYAML's safe loader only and nothing from it is run. Master data was a check only until 2026-12-12; since then every OCR'd card / P item / P drink name snaps to its master entry and battle P items carry the master text (docs/architecture.md, OCR names resolve to masterdata). Without the extract the agent keeps names as read and logs one warning. On 2026-12-09 two uses were approved. Master data completes cut-off P item text, and its `exam_configs` give the memory-set ranker's stage %. Without them the ranker fits the % instead. `master_stages.py` prints each saved stage's master schedule, the turns only master data has (turn 1's) and where the read differed; `--write` saves that under each file's `reference` block and leaves `events` as read (it also moves files from the old back-fill back: `events_ocr` into `events`). `mastercheck.py` pairs each DB card / P item with its master entry, compiles the master text with the same parser and prints the differences by kind (cost, flags, rules, rule order, …); the 2026-12-08 run is docs/research/master-vs-ocr.md. Once `road.json` exists the road agent checks each battle's read against it and logs the differences (`master_check`, action param `master_check` = 0 to skip; needs a `gk-actions` restart after an update) |
| Exam status icons and texts | `GK_DATA=<data dir> server/.venv/bin/python -I tools/exam/status_icons.py [--watch SECONDS] [FRAMES_OR_DIRS …]` (`--refetch` to fetch the wiki again). Run `--watch 1800` while the road agent plays a battle (it opens the status list each turn start; the tool only grabs frames, never taps), or pass saved battle frames | prints `wiki: 38 statuses, 32 icons`, `N status list frames, game icons for K statuses, M crops unmatched` and one line per status (`game`/`wiki`/`—` and its text), and writes `<data dir>/status/` (`status.json`, `icons/`, `frames/`, `unmatched/`, `web/`). The console's status chips pick it up on reload (`GET /api/statuses`); without it they keep dots and short built-in texts. Texts come from one fetch of wikiwiki's 強化/低下状態一覧 page (the game's text quoted in `<pre>` per status; generic user agent, cached in `status/web/`). Icons are cropped from the battle's status list popup and named by matching the wiki's icons; the wiki's own (40 px on grey) are cleaned and used for statuses no frame showed. To name a crop the wiki lacks, copy it from `status/unmatched/NN.png` to `status/labels/<status name>.png` and rerun (done on 2026-12-08 for 応援, メタモルフォーゼ（支度）, メタモルフォーゼ（披露）, スキルカード使用数追加). Game art and wiki content stay in the data dir, never in git |
| Exam master data update | `GK_DATA=<data dir> timeout 1800 server/.venv/bin/python -I tools/exam/masterdata.py --update [--dry-run] [--commit SHA] [--force] [--customs-csv customizations.csv] [--verbose]` (about 2–3 min: the extract plus the checks; GitHub API, unauthenticated). Run it when `mastercache.py` says the client is past the pin, or after a game update | prints `pin <old> (date), extract <old>, target <new>`, then `changes <old> → <new>:` one line per table that changed (towers, schedule stages, stage P items, rivals, exam configs, ExamSetting constants old → new, cards, P items, customisations; each `+added −removed ~changed` with names), then `checks on the new extract:` `[ok]` / `[FAIL]` for hand-copied values (`master_values_check.py`), overrides copied from master (`mastercheck.py --overrides`), stage % (`stagepct_check.py`), saved stages' schedules (`master_stages.py`) and, with `--customs-csv`, `customs_check.py`. When all pass (or `--force`) it installs the new extract into `<data dir>/master/` and rewrites `server/gk/exam/master_pin.json`, then lists the next steps: commit `master_pin.json` (`Update gakumasu-diff pin to <sha8>`), `systemctl --user restart gk-actions gk-gateway`, `tools/exam/master_stages.py --write`, `tools/exam/mastercheck.py`, rerun gakumas-bench (`gbench.py convert`, `run`, `report`), and each hand-copied value (`gk.exam.master_values`) whose master field moved, to edit by hand and check against a road trace. A failed check installs nothing and keeps the pin (exit 1). `--dry-run` only extracts into `<data dir>/master/.next`, diffs and checks. "already current: nothing to do" when pin, extract and newest commit agree. A box that pulls a bumped pin runs plain `masterdata.py` (the check `GK_DATA=<data dir> server/.venv/bin/python -I tools/exam/master_values_check.py [--all]` warns while the extract is not the pin's and lists every registry value against master; docs/architecture.md, Master data, Pin and updates) |
| Client master version | `python3 -I tools/exam/mastercache.py [--commit SHA]` (about 15 s, GitHub API, unauthenticated) | prints `client master = gakumasu-diff 1d29cc81e2 (…), is the pin`. Exit 1 says the client is past the pin: run `tools/exam/masterdata.py --update --commit <the commit printed>` (Exam master data update). Read only: it lists the client's master cache under `$STEAM_COMPAT_DATA_PATH/pfx/…/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas/<MD5("master")>/` and matches which tables were rewritten when against gakumasu-diff's commits. The tables themselves cannot be decrypted offline (docs/display.md, "Master data in the client cache"), so gakumasu-diff stays the only source of rows |
| Exam engine | `cd server && uv run --no-project --with pytest --with httpx -- python -m pytest tests/exam -q`, then `server/.venv/bin/python tools/exam/coverage.py` and `tools/exam/play.py --games 2` | all tests pass (the catalogue-parse test skips without `data/zukan/zukan.json`; set `GK_DATA` from a worktree); coverage prints ≥95% of センス and ロジック cards fully parsed; `play.py` prints mean scores with `mc` above `greedy` above `random`. Plain Python, no service, never touches the game. `pytest` comes in through `uv run --with` and is not a project dependency |
| Produce emulator | `cargo build --release -p gk-produce --bin produce_sim`, then `target/release/produce_sim --runs 50 --deals 8 --seed 42 [--idol 葛城リーリヤ【Agitato】] [--preset default\|agitato-live] [--compare-hp-opt] [--no-hp-opt] [--compare-stat-plan] [--no-stat-plan] [--no-challenge-items] [--trace] [--exam-rollouts 128] [--lesson-rollouts N] [--plv 60] [--dump runs.jsonl] [--workers N] [--model q_v2.npz] [--data-dir <data dir>/master] [--rules-dir server/gk/exam/rules]` (50 runs ≈ 13 s on 8 workers at the default 128 exam rollouts, ≈ 30 s with `--lesson-rollouts 128`; `--compare-hp-opt` runs both arms; `--compare-stat-plan` runs the old stat balance rule (`Old balance rule (--no-stat-plan)`) and the `StatPlanner` on the same seeds and prints the paired Δ the same way, `--no-stat-plan` uses the old rule alone; `--dump` writes every run as a JSON line with its week trace and `exams` (`ExamTrace`: stats, 体力, deck, drinks, multipliers, turn types, rival multiplier, rivals, pass line, score, rank) for failure analysis; `--plv N` is the producer level: cards whose `unlock_plv` in `cards.json` is above it are never offered, default 60, the user's level on 2026-12-12; an extract without `unlock_plv` (before 2026-12-12) offers every card, so rerun `tools/exam/masterdata.py`) | a table per arm: Midterm / Final pass %, 評価値 mean / p10 / p50 / p90, grade thresholds, mean Vo / Da / Vi, mean exam scores, rests, deck size, grades. `--compare-hp-opt` runs the same seeds without (`Baseline (--no-hp-opt)`) and with `BattleUtility + v_hp`, then prints the CRN paired Δ ± s.e. and W/T/L. Needs `<data dir>/master/produce_hajime_legend.json` (auto-detected from the repo's `data/`, else `--data-dir`) and the rules; `q_v2.npz` is auto-detected, else heuristic rollouts. CPU only, never touches the game. 2026-12-12 numbers: docs/architecture.md, Produce emulator results |
| Loadout search | From the repository root run `CARGO_BUILD_JOBS=1 cargo build --release -p gk-produce --bin produce_sim` and set `export GK_DATA="$PWD/data"` for the local data tree. If passing the master directory directly with `--data-dir`, also pass `--rules-dir server/gk/exam/rules` to avoid reading raw master cards as compiled rules. Run `target/release/produce_sim --search-loadout [--idol 葛城リーリヤ【Agitato】] [--inventory <data dir>/inventory] [--rental-support <id>[:level[:limit_break]]] [--first-rung 4] [--rungs 2] [--search-deals 1] [--final-runs 12] [--plv 60] [--deals 8] [--seed 42] [--workers 2] [--preset agitato-live\|default] [--out report.json]`. Needs `<data dir>/master/supports.json`, `memories.json`, `cards.json` and scraped `supports.json` and `memories.json` in `$GK_DATA/inventory` or the supplied directory. Workers default to all CPUs, so pass `--workers 2` on a shared host. The default races up to six full formations. Only the race caps `--exam-rollouts` at 24 and `--lesson-rollouts` at 8. Final evaluation uses the emulator defaults (128 and 16) unless overridden. Add `--slow-loadout` for the original per-slot race (first rung 6, 3 rungs, 2 search deals, 64 final seeds, slow-only `--swap-rounds 1` and `--confirm-runs 48`). For a paired baseline use `--compare-formation <support id,…>:<memory idx,…>` in place of `--preset`. List only owned cards in slot order. Both arms use the same rental, e.g. `--rental-support s_card-3-0099:60:4`. Named presets are fixed aggregate references without this rental. CRN noise check: `target/release/produce_sim --noise-study --inventory <dir> [--runs 64] [--seed 1000] [--noise-base <support id,…>:<memory idx,…>] [--noise-swaps 3]` (default base: the fixture winner of 2026-12-12; 64 seeds ≈ 5 min on the loaded 12-core box) prints, per variant (Vi +1, the last support's in-battle upgrade removed, the last support swapped for each of 3 unused candidates), the mean paired Δ, the SD of the per-seed Δ on common seeds and the SD on independent seeds, and the rows as JSON on stdout | stderr: the candidates and every rejected entry with its reason (wrong plan, duplicate, unresolvable), each racing step's top candidates (paired 評価値 gain ± s.e., seeds) and, for memory takes and swaps, the pick against the incumbent on fresh held-out seeds, the winner (5 support ids + levels, memory idx + card), 評価値 mean / p10 / p50 / p90, Midterm / Final pass %, final score, Vo / Da / Vi and deck size of winner and preset on fresh seeds with the paired Δ, the accepted swaps with the pre-swap formation's mean and winner − pre-swap Δ (or 「No swap accepted」), a sanity line (SP-rate cards per stat, human-typical memory cards chosen), and the card-acquisition table; stdout (or `--out`): the JSON report a picker uses to fill preset slot 20 (docs/architecture.md, Produce loadouts). CPU only, never touches the game |
| Loadout benchmarks | With the release binary and `GK_DATA` above, run `RAYON_NUM_THREADS=2 python tools/exam/loadout_bench.py pilot` for a small paired check on the 2026-12-12 inventory (99 supports, 177 memories). The script uses two workers. Both `pilot` (first rung 2, 6 final seeds) and `hand` (first rung 4, 64 final seeds) compare with the earlier hand pick and share 0099 Lv60, four breaks. Memory indices depend on the scrape. Use `fixture` or `real` to time default search without a rental against agitato-live on `crates/gk-produce/tests/fixtures/inventory` or `$GK_DATA/inventory`. Use `quality` to rescore the previous slow fixture winner on 64 paired seeds, or `profile` for five 12-run timing samples of agitato-live. Add `--out /tmp/loadout-pilot.json` to save a search report by atomic replacement. | Offline wall and CPU times, system load and search summary. Omit `--out` to leave reports untouched. Run `CARGO_BUILD_JOBS=1 RAYON_NUM_THREADS=2 cargo test --release -p gk-produce --test loadout_tests -- --test-threads=1` with masterdata installed to exercise comparisons and both search modes. |
| Rust exam search | `cargo build --release -p gk-py` (or `server/.venv/bin/python tools/exam/build_rust.py [--fast\|--profile dev-release]`) and `cargo test --workspace`; benchmark known-deal beam vs race with `GK_DATA=<data dir> server/.venv/bin/python tools/exam/beam_bench.py --budgets 0.5,1.0,2.0` (and `tools/exam/rust_bench.py --idolroad --known --modes "rust-race;rust-beam:mode=shared"`) | `built [release\|dev-release] and loaded gk_py v0.1.0 …` and all Rust workspace tests pass; writes git-ignored `target/release/libgk_py.so` (or `target/dev-release/libgk_py.so` with `--fast`), required by `gk.exam._rust` as the single search & rollout implementation for `search.py` (`race` and `beam`), `memsets.py`, and `produce_pick.py` (`GK_PY_SO` overrides path, `GK_PY_PROFILE=dev-release\|release` selects `target/<profile>/`, default checks `target/release/` then falls back to `target/dev-release/` only if `target/release/libgk_py.so` is absent; `GK_RUST_WORKERS` sets thread count, default 2; `GK_KNOWN_SOLVER=beam` or `beam:mode=shared` optionally enables beam search on known-deal positions in `road.py`, default unset/`race`). Distilled rollout weights live untracked at `$GK_DATA/models/q_v2.npz` (auto-discovered in order `$GK_DATA/models/q_v2.npz` → `~/.cache/gk-research/q_v2.npz` → heuristic fallback): `GK_DISTILL_POLICY` overrides the path (`none`/`0` forces heuristic-only) and `GK_DISTILL_PLANS` overrides timed-search plans (default hybrid `アノマリー,センス` at `budget < 0.5s`, all 3 plans at `budget >= 0.5s` / fixed `max_rollouts` / `produce_pick.py` / `memsets.py`) |
| Exam fidelity | `GK_DATA=<data dir> server/.venv/bin/python tools/exam/fidelity.py [--trace GLOB] [--rows]` (one step at a time, re-synced to every read), and for one battle end to end `tools/exam/replay.py --trace '<idol>-<stage>-*' [--drop-event T] [--skip T:card[=other]] [--think S]` | fidelity prints exact / within-5% rates per metric and the worst mismatches; replay prints engine vs HUD score and statuses per turn and the engine's final (stage 19: 388,462, the game's exact result; its trace carries the two hand-annotated `misplay` rows, without which it gives 497,027). Needs `<data dir>/road/traces` and `road/stages`; CPU only |
| Exam hand-read cost | `GK_DATA=<data dir> server/.venv/bin/python tools/exam/blind.py --stages GLOB [--hand 3] [--seeds 12] [--budget 1] [--jobs 4]` | per stage: mean final with the solver seeing the whole hand vs at most `--hand` cards, and the paired Δ ± s.e. (stage 19, 12 seeds, 1 s: −110k ± 27k). CPU only |
| Exam deck spread (memory sets) | `GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/memory_spread.py [--stages GLOB] [--solver greedy\|race] [--rollouts N] [--seeds 200] [--swaps 10] [--only=PREFIXES] [--jobs 4] [--out f.json] [--data DIR]` | per stage: each deck / P item / multiplier variant's mean final against the saved deck (paired seeds), P(1st), P(3rd). Findings in docs/research/memory-sets.md |
| Card customisations from recorded reads | `journalctl --user -u gk-actions -o cat > actions.log`, then `GK_DATA=<data dir> server/.venv/bin/python tools/exam/customs_from_reads.py --log actions.log > customs.json` (a few seconds); add `--write-catalogue` to also write each record whose memory is certain into `<data dir>/road/memories/<idol>.json` (`cards[].custom`). Cross-check the master extract against gakumas-tools: download its `packages/gakumas-data/csv/customizations.csv` outside the repo, then `GK_DATA=<data dir> python3 -I tools/exam/customs_check.py customizations.csv` | customs_from_reads prints `{idol: {card: record}}` on stdout and on stderr one line per card (what changed, the master pick, how many reads agreed) and each read no master pick renders (an OCR slip, not used). customs_check prints `88/92 distinct master options match a gakumas-tools row` and each miss (2026-12-10: 3 multi-clause labels and 届いて！+ 元気分パラメータ+, master +100% against gakumas-tools' +60%). Both read the data dir only; keep customs.json outside git |
| Exam divergence (where the engine and the game part) | `GK_DATA=<data dir> server/.venv/bin/python tools/exam/divergence.py [--trace GLOB] [--custom customs.json] [--md OUT.md] [--min 3] [--top 25] [--worst 30]` (15 s on the 116 traces of 2026-12-10). `--custom` is customs_from_reads.py's `{idol: {card: record}}` (the older `{idol: {card: [lines]}}` of customs_from_log.py works too) of customised cards the stage files lost (docs/architecture.md, Divergence report); keep it outside git. A memory set's predicted score against its real finals: `GK_DATA=<data dir> server/.venv/bin/python tools/exam/set_vs_real.py --idol <idol> --stage N [--set KEY] [--seeds 16] [--rollouts 32,128] [--jobs 6] [--variants ranked,+items,real turns]` (stage 24, 36 seeds at 32 and 128 rollouts: about 40 min on 8 jobs) | divergence prints the one-step exact / within-5% table, statuses by name, then the groups (card, what fired, stage, idol, statuses, 体力 / 元気) ranked most systematic first, the worst single checks, the free-running finals against the result screens, and each trace's config source and why it was cut or left out. set_vs_real prints the set, the real battles of that set (result screen and the engine replay of their plays), and mean / p10 / p50 / p90 per variant. Both read the data dir only; CPU only |
| アイドルへの道 memory sets | after the master extract, with a catalogue at `<data dir>/road/memories/<idol>.json` (docs/research/memory-catalogue.md): `GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/memsets.py --idol <idol> --stage N --jobs 4 --out <f.json>` (`--catalogue FILE`, `--subs N` (default the catalogue's `subs_by_stage`, else 3), `--cross-plan`, `--rank 1`, `--seeds 200`, `--n0 16`, `--exhaustive 256`, `--beam 8`, `--pool 32`, `--max-sets 2000`, `--probe 64`, `--finalists 3`, `--race-seeds 32` (0: greedy only), `--race-block 8`, `--race-z 2`, `--rollouts 128` (race depth, `memsets.ROLLOUTS`; 32 before 2026-12-10, which scored 集中 decks far too low), `--solver race`, `--play-objective mean` (the search's objective while playing a game), `--beyond-limit 0.1`, `--configs DIR` keeps the base stage configs, `--fit-pct` fits the % instead of computing it). After the agent reads the finalists' preview %: `… --rerank <f.json> --measured <reads.json>` (`{"<Main> + <Sub> + …": {"vo_pct", "da_pct", "vi_pct", "stamina"}}`). The stage % is computed from master data's exam configs (`gk.exam.stagepct`). That needs a master extract with `exam_configs` in road.json, so rerun `masterdata.py` on an extract older than 2026-12-09. For stages that no read identifies, it also needs `<data dir>/gbench/idolroad.json` (`tools/exam/gbench.py fetch`). Check it against every saved read: `GK_DATA=<data dir> server/.venv/bin/python -I tools/exam/stagepct_check.py [--idol NAME] [--all]` (prints per source the config used and the residuals; ends `0 misses`) | `stage %: exam config <key> (<identified / capture / derived>: <basis>)`, or `fitted` with a warning, then the top sets by simulation: keys, multipliers (each measured / computed / read / fit, how far past the samples, `% UNRESOLVED`), 体力, the deck against the ステージ総合力 top set, greedy and race mean / p10 / p90 / P(target), the `finalists` to read, and `stability` of `sets[0]` (resolved or not, share played, local-search convergence, probe, held-out greedy and race z and bootstrap). About 3.5–11 min with 4 cores on the loaded box, and up to about 22 min when the race plays all 32 seeds (at 32 rollouts it was 2–4 min; docs/architecture.md, Memory sets, Race depth). Offline only: reads the data dir, never the game. Tests: `server/tests/exam/test_memsets.py` on `fixtures/memories-fixture.json` (hand-made) and `fixtures/memories-real-subset.json` (8 memories of the real catalogue and the stage 26 battle read); `server/tests/exam/test_stagepct.py` on `fixtures/stagepct-fake.json` (made-up exam configs and captures: the real ones are master data and stay out of git, so `stagepct_check.py` is the check on real data) |
| Exam solver bench | `GK_DATA=<data dir> server/.venv/bin/python tools/exam/bench.py --solvers ucb,race --budget 2 --seeds 16 [--workers 4 --jobs 3] [--out f.json] [--choice-budget S]` (`--choice-budget`: race each play's choice-point answers S s each before playing it, as the road agent does); `--report f.json …` reprints saved runs. Refit the rollout weights with `tools/exam/tune.py --start センス [--stages GLOB]` and paste the printed entry into `search.WEIGHTS` | per stage and solver: mean / median / p10 final score and the paired Δ to the first solver ± its standard error, then each solver's mean ratio to the first and think time per decision. Needs saved stage configs in `<data dir>/road/stages`. CPU only, never touches the game; it uses CPUs − 1 processes (`--jobs`), so keep `--jobs × --workers` under the core count. Live searches use `GK_SEARCH_WORKERS` processes (default min(4, CPUs ÷ 3)), set in the environment of `gk-actions` / `gk-gateway`. Agent sessions run in `app-t3code-agents.slice`, which a user drop-in sets to `CPUWeight=idle` (docs/display.md, Unexplained exits); outside it, start it as `systemd-run --user --scope -p CPUWeight=idle -- …` (or `--jobs` ≤ CPUs − 4). Saturated CPUs make the game exit by itself (docs/display.md, Unexplained exits) |
| Search research tools | `GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/bench.py --rollouts N` (or a solver named `name#N`) plays every decision at N rollouts instead of a time budget, so runs compare at equal simulations whatever the box's load; the table adds CPU seconds per decision. Learned value (needs numpy, in the venv): `tools/exam/learn_value.py --out v.npz [--games 40000] [--jobs 4] [--save-data d.npz] [--load-data d.npz]`. Advantage distillation: `tools/exam/distill.py --out q.npz [--games 1500] [--worlds 16] [--rollout q_prev.npz] [--jobs 3]` (about 12 min for 1500 games on 3 busy cores; ×3.4 with `--rollout`). Deck evaluators: `tools/exam/deckeval.py --stage <key> [--variants 16] [--ref-seeds 24] [--ref-rollouts 64] [--model v.npz] [--out f.json]` (`--report f.json` reprints). Use the models in search as `race:model=<path>` (rollouts greedy on the model) or `race:leaf=<path>,horizon=3`; `mcts` and `sh` are the other trial solvers (docs/architecture.md, Search research). Keep models and generated data out of git and off the /tmp tmpfs, which is shared and quota-limited (`~/.cache/gk-research/` works): 40k games of value data is 400 MB | each tool prints its own table: the check lines `model / tuned greedy` (learn_value) or `distilled / tuned greedy` (distill) per stage and their mean ratio, and deckeval's Spearman ρ, pair agreement and CPU seconds per deck for every estimator. CPU only; `--jobs` ≤ half the cores, under `nice -n 19` |
| gakumas-bench | needs the master extract first (Exam master data). `GK_DATA=<data dir> server/.venv/bin/python tools/exam/gbench.py fetch` (4 requests per set to gakumas.wiki's public API, into `<data dir>/gbench/<set>.json`; the repo github.com/matto49/gakumas-bench is never cloned or run), `… convert [--list]`, then `systemd-run --user --scope -p CPUWeight=idle -- server/.venv/bin/python tools/exam/gbench.py run --set idolroad --solvers race,ucb --budget 1 --slots 0 --jobs 3` (more slots: `--slots 1,2,3 --solvers race`) and `… report` | `fetch` prints each set's problem count and the best-known and hiro runs it took. `convert` prints ok / approx / no per set with the reasons. `run` prints each game's score ÷ best-known and appends it to `<data dir>/gbench/runs/*.jsonl`; a rerun resumes. `report` prints the ratio per solver next to hiro's on the same games, with breakdowns and the worst problems, and writes `<data dir>/gbench/results.json`, which the console's `/api/exam/gbench` routes serve (docs/architecture.md, gakumas-bench). The gateway fetches a missing set by itself on first use. The data is the bench's and the publisher's: it stays out of git (`/data` is ignored). CPU only; a slot-0 アイドルへの道 run at 1 s is about 140 games per solver |
| Exam emulator | `curl -s localhost:7000/api/exam/stages`; `curl -s localhost:7000/api/exam/stages/<key> > c.json`; `curl -s -XPOST localhost:7000/api/exam/sessions -H 'content-type: application/json' -d "{\"config\": $(cat c.json), \"seed\": 1}"` (note `id`); `curl -s -XPOST localhost:7000/api/exam/sessions/<id>/recommend -d '{"budget": 1}'`, then `.../play -d '{"action": "skip"}'`, `.../undo`, `.../autoplay -d '{"budget": 0.3}'`. Offline: `cd server && uv run --no-project --with pytest --with starlette --with httpx -- python -m pytest tests/exam/test_emulator.py -q` | the stage list (empty until the road agent has saved one); a view at turn 1 with a hand; ranked plays with predicted finals; autoplay ends `done: true`. In memory in gk-gateway, no game |
| Slot 20 loadout (live produce setup) | write the search's winner where the produce reads it: `target/release/produce_sim --search-loadout --inventory <data dir>/inventory --out <data dir>/produce/loadout.json` (Loadout search above; needs the inventory scrape). `produce-play` reads it at step 2 / step 3 of preset 20 (`loadout=auto`, the default; `loadout=<path>` another report; `loadout=keep` keeps preset 20 as it is). Offline: `cd server && GK_DATA=<data dir> uv run --no-project --with pytest -- python -m pytest tests/agent/test_slot20.py -q` (real setup reads in `tests/agent/fixtures/setup/`; needs `cargo build --release -p gk-py`) | the run's steps show `Challenge P-items owned: … equipping …`, `support slot N: <name> → <id>`, `supports: keep slots […], write …`, the same for memories, and `Challenge P-items equipped: … (合計 +90)`; it stops with `stopped safely: slot 20 setup: …` when the loadout file is missing, the plan guard refuses it (`plan guard refused the loadout: …`), a card is not found in its picker, or an unexpected dialog shows (docs/architecture.md, Slot 20 writer). A Legend run never starts with an empty Challenge slot (`stop_challenge_items_missing` on 開始確認) |
| Inventory scrape | game on Home, no produce queued; `nohup server/.venv/bin/python tools/agent/run.py inventory-supports > sup.log &` (~2.5 min for 95 cards), then `… run.py inventory-memories > mem.log &` (~50 min for ~180; `start=N` resumes at list position N after a failure, keeping the entries before it), or `run.py inventory` for both; `limit=N` for a short test (writes `*.partial.json`). Steps also go to `journalctl --user -u gk-actions` (`run.py` stops printing after 40 steps). If `memories.json` says `complete: false`, `… run.py inventory-memories fill=1` reads only the missing ones (~5 min). Afterwards, if rank/lock refs are missing or new ranks appeared: `GK_DATA=<data dir> server/.venv/bin/python tools/agent/inventory_refs.py sheet rank`, look at `<data dir>/inventory/crops/rank-sheet.png`, `… label rank 0=SSp 1=SSS …`, `… apply` (or hand-check: `… set rank labels.txt`); after a parser change `… reparse` (offline). Offline: `cd server && uv run --no-project --with pytest -- python -m pytest tests/agent/test_inventory.py -q` | `<data dir>/inventory/supports.json` and `memories.json` (`complete: true`, one entry per 所持数), the game back on Home. Read-only: any guard block or unexpected dialog fails the run without tapping |
| アイドルへの道 battle | open a stage battle (Contest tab → アイドルへの道 → idol → stage → 挑戦する), then `server/.venv/bin/python tools/agent/run.py road-play think=2`; offline: `cd server && uv run --no-project --with pytest -- python -m pytest tests/agent/test_road.py -q` | steps: the deck N/N, the items, the stage schedule, then a line per play (T, 体力, 好印象, the top plays with predicted finals); ends `done` with the ranking. Free: stages cost nothing to retry |
| アイドルへの道 deck scout | `nohup server/.venv/bin/python tools/agent/run.py road-scout [idols=A,B] [stage=N] > scout.log &` with the game idle (about 2 min an idol; it starts and retires one battle per idol, which is free) | a `list:` step with every idol's cleared stage and stars, then per idol its setup (mults, memories), deck N/N, P items, schedule and 「retire」; ends `done` with `scouted <idol> <stage>, …`. Writes `<data dir>/road/scout/list.json`, `<idol>.json` and `<idol>-setup.png` (docs/architecture.md, アイドルへの道 battles) |
| アイドルへの道 memory catalogue | `nohup server/.venv/bin/python tools/agent/run.py road-memories idol=<idol> [subs=0] > mem.log &` with the game idle (3–5 min an idol; it only taps inside the stage setup and its memory picker, and leaves the setup formed top by power). Then `tools/agent/run.py road-memories-check idol=<idol> keys=<key>,<key>` to check card names in battle (about 1.5 min a memory: it starts the stage and retires, which is free) | steps `<idol>: N groups, M memories: …`, `as Main: M/M read in S s`, `<key> as Sub of <ref>: …`, `formed: …`, ends `done` with `<idol>: M memories in N groups`. Writes `<data dir>/road/memories/<idol>.json`, the tile crops `road/memories/<idol>/<key>.png` and the panels read `…/preview/<key>.png`; the check adds `checks`, `basics` and `cards[].custom` and logs `<key>: deck …; not in deck: …` (docs/architecture.md, アイドルへの道 battles; format in docs/research/memory-catalogue.md). run.py stops printing after 40 steps; the rest is in `journalctl --user -u gk-actions` |
| アイドルへの道 memory sets in road-clear | on by default (`memsets=1`; `memsets=0` forms by ステージ総合力 as before). Needs the master extract (`<data dir>/master/road.json`) for the ranker. The first try of a stage ranks the sets (3–22 min at 128 rollouts, `tools/exam/memsets.py` as a subprocess, 90 min timeout), forms and reads each finalist and the ステージ総合力 top set in the picker (about 40 s a set), re-ranks them with race (up to about 20 min), then forms the winner. A cache from another race depth (`rollouts` in the file ≠ `memsets.ROLLOUTS`, e.g. the 32-rollout rankings before 2026-12-10) is ranked and re-chosen again automatically, and its preview reads are reused. To re-choose, delete `<data dir>/road/memsets/<idol>-<stage>-*-chosen.json` (and `-reads.json` to read the % again) | steps `set <key>: read …%`, `#k <key>: race …`, `memory set #1: <key>: predicted mean …`; on any failure 「memory sets: …; forming by ステージ総合力 instead」. The trace's first row carries `memset` (docs/architecture.md, Memory sets in road-clear) |
| アイドルへの道 fixed deals | automatic in road-play / road-clear: each battle's trace is added to `<data dir>/road/deals/<idol>-<stage>.json` when it ends (the deal's draw order, merged over its tries, and each try's plays and result). Rebuild them all from the traces with `GK_DATA=<data dir> server/.venv/bin/python tools/exam/deals.py [--idol NAME] [--dry]`, which also prints per deal whether the tries' openings and draws agree. Delete a file to forget a stage's deals | steps 「deal: N tries of this deck on stage S (best …); draw order known for k of n cards」 at battle start, 「T<n> explore: X instead of Y: …」 when a retry plays an equivalent untried card, 「next set #k, equivalent within the ranker's confidence (a new deal)」 on a set change (docs/architecture.md, Fixed deals) |
| アイドルへの道 early retire in road-clear | on by default (`retire=1`; `retire=0` plays every try out). Needs a target: master data (`<data dir>/master/road.json`) or an earlier result of the stage. Before a stage the ranked sets' games are checked (needs a ranking from 2026-12-10 on, which keeps `finals`; an older `-chosen.json` is re-ranked once from its cached reads, a few minutes, no taps); during a battle each search's rollouts are (docs/architecture.md, Battle timing, third pass: Early retire) | steps `stage N: rank R needs T; #1: P(reach) …` before each stage, and either `stage N: no memory set reaches rank R …; not playing it` (the run ends) or, mid-battle, `retire: T… no rollout of N reaches …` then the retire taps and the next try. stage_time counts retires on its `checks` line |
| アイドルへの道 reach estimate | after the scout and the master extract: `GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/road_estimate.py --seeds 8 --budget 0.5 --jobs 4 --out <f.json>` (`--idols A,B`, `--stages 1-24`, `--from-cleared 2`, `--stop-after 3`, `--configs DIR` keeps the built configs; `--report f.json [g.json …]` reprints and merges runs). The 2026-12-09 runs are kept as `<data dir>/road/estimate/2026-12-09-*.json`. Run it while the game sits at home: ≤ 4 processes at nice 19 | a line per stage as its seeds finish (`P(pass)`, mean, the bar), then the table per idol (highest stage with P(pass) ≥ 0.5 / 0.8, stage 24's mean, caveats) and the per-stage detail. The method, the calibration on 氷渡香名江 and the 2026-12-09 results: docs/research/road-idol-estimates.md |

### Audit recorded AccountGuard denials

After building the extension in this checkout, replay the [Wave 76M](waves/wave-76m.md) audit offline from the repository root. Use both Kanae segments. The third prefix selects Kotone.

```sh
GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" \
  uv run --project server --no-sync python tools/agent/replay_account_guard.py /media/gakumas/data/produce \
  --shadow-run 20261231-213404 --shadow-run 20261231-222500 --shadow-run 20261231-231434
```

Each prefix must match one snapshot. By default only denials are replayed. Append `--include-allowed` to check for newly denied inputs too. `recorded` counts the selected checks, `recorded_denials` counts their original denials, `checked` counts reconstructible inputs and `denied` counts current denials among those inputs. Compare the unscored reasons too. Omit the flags for the separate archive-wide planned-tap replay. For a manual cross-check, follow the join below.

For each segment under `$GK_DATA/produce`, read `runs/<id>.json` and filter
`guard_audit[].account_guard` to `mode=shadow` and `allowed=false`. Keep the
parent audit entry's timestamp and label. Find the first recorded `input` in
`evidence/<id>/events.jsonl` with `sent_at` at or after that timestamp. Join its
`step` to `runs/<id>.jsonl` within the segment. Check that both timestamps fall
in the step interval, that no two entries reuse the same input and that any
recorded target text matches the audit label. Report ambiguous joins separately.

Group by the step's `screen`, `gk.agent.account_guard.action_for(step_row)`,
and the nested guard's `deny` and `reason`. Count every check even when one
step chains many inputs. The planned-tap replay only evaluates the outer plan
and can miss internal memory checks. See [Wave 76G](waves/wave-76g.md).

### Reconstruct weekly Produce evaluations

The earlier recording predates campaign links. For the five verified files only, run `server/.venv/bin/python tools/agent/weekly_forecasts.py 20261212-092213 --legacy-agitato --write-sidecars`. This uses the [recorded stat ledger](../about/agitato-week-ledger.md), checks the identity, chronology and guard receipts, and publishes only the last segment’s sidecar. W8, W11 and W14 remain gaps. It never creates links for live resumption.

Build the matching release `gk-py` as above. From the repository root, run `server/.venv/bin/python tools/agent/weekly_forecasts.py 20261212-175022 --out /tmp/gk-produce-weekly-real.json` with an unambiguous saved run prefix and an unused output filename. This replays the verified chain of Legend entries offline. The optional `--write-sidecars` publishes the cumulative rows to `$GK_DATA/produce/weekly/<run_id>.json` for each linked real segment. A recording from live play takes precedence. The source JSON and JSONL stay unchanged. Reopen the saved Produce view or refresh Live → Produce to reload the points. Pass the output JSON to the chart test above. Run `cd server && uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_weekly_forecasts.py tests/gateway/test_produce_web.py` for the gateway, replay and live telemetry checks.

**Agitato fidelity audit (offline).** With the same rules, masterdata and release `gk-py` as the deck review, run `GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/produce_fidelity.py` at the repository root. The script needs the 20261212-085909 and 092213 Agitato run JSONs, three traces ending 1797064890, 1797066028 and 1797067443 under `road/traces`, and `produce/reviews/20261212-175135.stage.json` in that data root. It runs `cargo run -q --locked -j 1 -p gk-produce --example grade_observation` on a JSON observation. To reuse a checked build pass `--grader target/debug/examples/grade_observation`. Add `--strict` to exit 1 on unresolved differences. That failure is expected for this [partial recording](../about/produce-retrospective.md#checking-the-recording-against-the-simulator). No services or game required.

**Agitato final deck review (offline).** From the repo root, after building `gk-py` and installing the rules and `$GK_DATA/models/q_v2.npz`, run `GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/produce_deck_review.py`. It prints the reconstructed deck, hands, choices and 768 paired trials per deck starting at seed 12030000. Use `--offers-only` for the actual swaps and `--deals 256 --seed 12026000` for the earlier sample. The [report](../about/produce-deck-review.md) requires local historical inputs outside Git. Restore `$GK_DATA/produce/runs/20261212-{082537,084016,092213}-*Agitato*.json`, `$GK_DATA/road/traces/*Agitato*1797067443.jsonl` (lines 36–65 hold the final), and `$GK_DATA/produce/reviews/20261212-175135.stage.json`. The last file is the archived `road/stages/葛城リーリヤ【Agitato】-produce-final.json` saved at 1797068620.73 before later runs overwrite it. Use `--stage PATH --trace PATH` to supply other copies of the same capture. The lesson trace's adjacent config belongs to an earlier battle.

**Policy replay.** Also restore `$GK_DATA/produce/runs/20261212-091931-*Agitato*.json` for the earlier deck. From the project root, use the commands below for a separate build, leaving the active Python extension untouched. The second command runs the two 32-deal rankings and independent paired comparisons in the [deck review](../about/produce-deck-review.md). The last one replays the recorded choice of midterm P-item on a simulated trajectory. Omit `--midterm-item` to rotate compatible items across consecutive seeds.

```sh
CARGO_TARGET_DIR=target/produce-review cargo build --locked --release -j 1 -p gk-py -p gk-produce
GK_PY_SO="$PWD/target/produce-review/release/libgk_py.so" GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/produce_deck_review.py --policy --seed 12060000
target/produce-review/release/produce_sim --preset agitato-live --runs 1 --seed 42 --workers 1 --trace --midterm-item 'ガラスはつみ（橙）'
```

**Matched midterm reward comparison.** From the repo root, load the same dated masterdata including supports, memories and customs. The Rust example uses the five verified support IDs, the recorded Challenge trio, model `q_v2.npz`, 32 deals, 48 lesson rollouts and 128 exam rollouts. Its first argument is the shared seed. The output is one JSON record per complete simulation. A failed midterm ends the comparison early. The summary also accepts a JSONL path instead of standard input.

```sh
CARGO_TARGET_DIR=target/produce-review cargo build --locked --release -j 1 -p gk-produce --example agitato_pair
GK_DATA="$PWD/data" nice -n 15 target/produce-review/release/examples/agitato_pair 12080000 | server/.venv/bin/python tools/exam/agitato_pair.py
```

This replays a formation estimate. See [deck review](../about/produce-deck-review.md) for the unknown slots and assumptions. `produce_deck_review.py --policy` also checks that observed Challenge trigger counts reproduce 16 paired deals with explicit exam bonuses.

**W10 controls.** Save the example's seed 12080000 JSONL as `/tmp/agitato-12080000.jsonl` and restore `$GK_DATA/road/traces/*Agitato*1797066028.{jsonl,config.json}` from the same local archive. These capture the midterm despite the filename. Run `GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/archive/agitato/agitato_midterm.py /tmp/agitato-12080000.jsonl` for 192 paired deals at seed 12090000. The script also accepts `--seed N --deals N`. For a passing midterm comparison repeat the example with seed 12080001.

**Exclusive final-week visit.** From the repository root run `GK_DATA="$PWD/data" nice -n 15 cargo test --locked -j 1 -p gk-produce --lib final_visit -- --include-ignored --nocapture --test-threads=1`. Requires the same rules, master extracts including `customs.json`, and `$GK_DATA/models/q_v2.npz`. The offline test fixes the reconstructed deck, 445 P, stats and items from the [Agitato review](../about/hajime-legend-comparison.md), prices purchases on four deals and prints receipts with a 64-deal evaluation starting at 12190000. Only this test executes the old double visit for comparison. Use the archived 20261212-092213 run's W17 guard audit for the actual no-purchase evidence.

### Desktop week 17 offline

From the repository root, use the installed server environment, compiled rules, pinned Legend extract, `customs.json`, card index and `data/models/q_v2.npz`. Restore `data/produce/runs/20261212-092213-*Agitato*.json` and `data/produce/reviews/20261212-175135.stage.json` for the last command. The following subshell uses an isolated optimized debug build. It never installs the extension or starts a service.

```sh
(
  set -e
  export CARGO_TARGET_DIR="$(mktemp -d)" GK_DATA="$PWD/data"
  export CARGO_PROFILE_DEV_OPT_LEVEL=2 CARGO_PROFILE_DEV_DEBUG=0
  export GK_PY_SO="$CARGO_TARGET_DIR/debug/libgk_py.so"
  cargo build --locked -j 2 -p gk-py
  cargo test --locked -j 2 -p gk-produce --lib --test screen_tests -- final_visit --include-ignored --test-threads=1
  PYTHONPATH="$PWD/server:$(server/.venv/bin/python -c 'import site; print(site.getsitepackages()[0])')" uv run --no-project --with pytest -- python -m pytest -q server/tests/agent/test_final_visit.py server/tests/agent/test_selected_schedule.py
  server/.venv/bin/python tools/agent/final_visit.py
)
```

The [audit](../tools/agent/final_visit.py) combines two saved action boxes, then checks a partial inventory using the later stage drinks, the archived 17 cards, service-count sensitivity and a zero budget. Allow several seconds. For compatibility verification set `GK_PY_SO` to an older extension and run the audit only. It should report two withheld taps. With the new binding, the ordinary two-venue decision reports estimates and waits by default. Only `GK_W17_FORECAST=1` in the actions process permits a clear forecast to select a venue. Unset it to return to reporting only. Existing guard and no-tap stop rules still apply. A sole enabled tile with the other visibly disabled needs no forecast. No active setting change is required for the offline checks.

**Card rewards and redraws (simulator only).** For matched runs, build the `produce_sim` binary as above and keep seed, model, loadout, rollouts and `--card-rewards` the same. Compare `--offer-rerolls 0` (default) and `--offer-rerolls 5`. The latter is an experimental budget based on displayed counts. Add `--dump /tmp/produce-redraws.jsonl` to inspect `offer_rerolls`. Redraw pricing adds up to eight sampled pages per eligible offer and costs more CPU. Use `--card-rewards observed` (default) for no free decline on 活動支給, class rewards including the Challenge bonus, and lessons, `legacy` to restore the old allowance skip for archived controls, or `mandatory` to also require taking cards on unverified ordinary pages. The Agitato paired example pins `legacy` to keep the earlier results reproducible. For the focused budget tests run `cargo test --locked -j 1 -p gk-produce --lib reroll_budget`.

### Check all 18 Agitato receipts

Run from the project root with the extracted master, support and memory catalogs, customs and checked-in rules used for the two formations. The [Rust replay](../tools/exam/agitato_differential.rs) embeds the [second campaign ledger](../about/agitato-second-review.md#weekly-record) and uses the second formation. The model, live controller and saved screenshots are unnecessary for this deterministic accounting check.

```bash
export GK_DATA="$PWD/data"
tools/exam/archive/agitato/agitato_differential.sh > /tmp/agitato-differential.jsonl
cargo test --locked -j 1 -p gk-produce --lib sim::campaign -- --test-threads=1
```

The [wrapper](../tools/exam/archive/agitato/agitato_differential.sh) requires 18 JSON lines. An absent master or skipped replay fails the report. Compare `current` to `legacy` on each receipt, including `unexplained` at observed checkpoints. See [interpretation and gaps](../about/agitato-simulator.md). To restore previous simulation mechanics on a historical command, add `--legacy-mechanics` to `produce_sim` and retain that command’s original `--card-rewards`, formation, seed, budget and ranking settings. The published `agitato_pair` example pins the previous mechanics.

**Textbook check (offline).** Use `cargo test --locked -j 1 -p gk-produce --lib textbook` to verify the three subjects and the mirror tradeoff. Run `GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_textbook.py` with the installed rules, model, `$GK_DATA/master/items.json`, `$GK_DATA/master/produce_hajime_legend.json` and dated `$GK_DATA/road/traces/*Agitato*1797064890.{config.json,jsonl}`. It compares 512 matched W4 battle deals starting at seed 12170000, configurable with `--deals` and `--seed`. This isolates the cap and battle score effect before growth, item triggers and exam results.

For a separate final-exam sensitivity check, build the Rust grading example as described under conditional grades. Run `GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/produce_deck_review.py --textbook --seed 12150000 --deals 4096` using the same archived deck-review inputs. This recomputes the final multipliers and grade after varying only W16 growth, the lost mirror bonus and opponent scaling at capped triggers. Read the assumptions in the [deck review](../about/produce-deck-review.md).

**Conditional grades and redraw pilot.** Use the same archived W18 inputs as the deck review and the release build above. The replay invokes the Rust grading example to find minimum scores in the recorded field, then reports threshold counts, Wilson intervals for SSS, paired percentage-point differences and elapsed time. It assumes ties lose and applies the confirmed +37 Visual rental reward only after the exam, which reconciles the observed evaluation. It requires the same run segments and support data as the equipment check below. The two pilot runs compare only the redraw budget on the original `agitato-live` preset. Use unused dump paths to preserve earlier results.

```sh
cargo build --locked -j 1 -p gk-produce --example grade_observation
GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/produce-review/release/libgk_py.so" nice -n 15 server/.venv/bin/python tools/exam/produce_deck_review.py --grades --seed 12150000 --deals 4096
for budget in 0 5; do
  nice -n 15 target/produce-review/release/produce_sim --preset agitato-live --idol '葛城リーリヤ【Agitato】' --model data/models/q_v2.npz --workers 1 --runs 1 --seed 12080001 --deals 4 --lesson-rollouts 16 --exam-rollouts 128 --midterm-item 'ガラスはつみ（橙）' --card-rewards observed --offer-rerolls "$budget" --dump "/tmp/gk-early-access-$budget.jsonl"
done
```

**Recovered setup and offer choices.** Also restore the 20261212-082053 segment under `$GK_DATA/produce/runs/`. Run `GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/agitato_pair.py --setup` to verify the equipment with master supports and the dated guard records. The command alone only prints JSON. To apply the verified rental identity, five own supports, 140/186/323 stats, 45 max stamina, 110 P and 存在感+, build the paired example above and pipe the JSON into it.

**Guarded final retry integration.** Include `server/gk/agent/final_retry.py` with the matching `produce.py`, `road.py`, `shop_resume.py`, and the Rust extension exporting `produce_final_retry`. Use the same installed rules, master and model as the offline valuation. From `server/`, run `GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_final_retry.py tests/agent/test_road_drink_targets.py`. These tests use simulated frames and no game input. Check the run log’s `final_retry` section and the single-use receipts in `$GK_DATA/produce/retries/`. Keep that directory with the run archives across upgrades and restores. Never clear an uncertain reservation to retry again. A crash after reservation can forfeit the one opportunity. No external purchase is part of this mechanism.

**Final retry valuation, offline.** With the archived Agitato deck-review and support-receipt inputs, the pinned master, compiled rules and `q_v2.npz`, build the shared library and run the checks below from the repository root. These commands make no game inputs. The [method and results](../about/final-exam-retry.md) distinguish a simulated retry from eligibility.

```sh
cargo test --locked -j 2 -p gk-produce --lib final_retry
cargo build --release --locked -j 3 -p gk-py -p gk-produce --lib --bin produce_sim
GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/archive/agitato/agitato_retry.py --controls
GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/archive/agitato/agitato_retry.py --deals 96 --seed 12310000
```

**Paired one-retry trial.** Use the same release dependencies, model, archived 96-pair files and Rust grading example as the final order study, plus the release `gk-py` binding and the controller's `final_retry.py`. From the root, create a new directory for each run.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 12 server/.venv/bin/python tools/exam/archive/agitato/agitato_retry_budget.py "$out/retry" --replay
nice -n 10 server/.venv/bin/python tools/exam/archive/agitato/agitato_retry_budget.py "$out/retry" --decide
```

The first command compiles a temporary instrumented simulator and generates `paired.jsonl`. The second checks all original outcomes and writes `observations.jsonl`, containing only the first result and original stage, before evaluating the decisions. Forecasts in `decisions.jsonl` are created exclusively to avoid silently replacing them. To recheck the original study without building or rerunning searches, use `server/.venv/bin/python tools/exam/archive/agitato/agitato_retry_budget.py "$GK_DATA/produce/reviews/20261212-agitato-redraws/retry"`. See [retry results and limitations](../about/final-exam-retry.md). No game controls are invoked.

**Matched reroll study.** The [pilot and replication](../about/agitato-rerolls.md) used committed simulator source `3854507` (exclusive W17, fixed textbook effects) before subsequent shop work. With the pinned rules, supports and setup segments above, build the separate example from the repository root and generate both paired JSONL files. Choose a fresh output directory if you need to keep existing files.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
CARGO_TARGET_DIR=target/produce-review cargo build --release --locked -j 2 -p gk-produce --example agitato_pair
server/.venv/bin/python tools/exam/agitato_pair.py --setup > "$out/setup.json"
nice -n 12 target/produce-review/release/examples/agitato_pair 12200000 --reroll-pairs 32 4 < "$out/setup.json" > "$out/pilot.jsonl"
nice -n 12 target/produce-review/release/examples/agitato_pair 12210000 --reroll-pairs 64 4 < "$out/setup.json" > "$out/replication.jsonl"
server/.venv/bin/python tools/exam/agitato_rerolls.py "$out/pilot.jsonl"
server/.venv/bin/python tools/exam/agitato_rerolls.py "$out/replication.jsonl"
cat "$out/pilot.jsonl" "$out/replication.jsonl" > "$out/combined.jsonl"
server/.venv/bin/python tools/exam/agitato_rerolls.py "$out/combined.jsonl"
```

The arguments after `--reroll-pairs` are the number of independent seeds and outer threads. Every line is a JSON array of the zero-budget and five-budget run for one seed. Completion order varies. The summarizer sorts the pairs, rejects duplicate seeds, verifies the shared offers through each first redraw and checks rival draws before Challenge scaling and week 17 exclusivity. It reports the grade counts across all starts, Wilson intervals, paired 10,000-resample bootstrap intervals and exploratory comparisons. The original measurements used the same simulator source compiled without optimization against already optimized battle and rules libraries. The archived JSONL, inputs, timings and summaries live outside Git under `$GK_DATA/produce/reviews/20261212-agitato-redraws/`.

**Replaying the archived final orders and hands.** Restore the paired study's `pilot.jsonl`, `replication.jsonl` and `setup.json` in `$GK_DATA/produce/reviews/20261212-agitato-redraws/`. Also restore the original W18 stage and traces used in the deck review and `$GK_DATA/road/traces/*Agitato*1796990358.jsonl`. Use the same Rust toolchain that built the local release libraries and the Rust grader above. The probe expects one compatible rlib per dependency in `target/release/deps`. The archived simulator and example come from Git commits `3854507` and `6088828`. The script instruments only temporary files. Run from the root.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 12 server/.venv/bin/python tools/exam/archive/agitato/agitato_order_probe.py "$out/probe" --run
server/.venv/bin/python tools/exam/archive/agitato/agitato_order_results.py "$out/probe"
```

The probe takes a few minutes. To verify the saved evidence without rerunning the simulations, pass `"$GK_DATA/produce/reviews/20261212-agitato-redraws/orders"` to the results script. Each full trajectory has the original midterm, the fixed final and two alternative final records, in that order. The 48 card controls instead contain three simulated endings for the known deck, W16 swap, and swap plus one removal. Ignore their top-level simulated grade because these controls jump straight to W18. The results script uses exam scores and the thresholds for the recorded field. See the [paired evidence](../about/agitato-rerolls.md) for limitations.

**End-to-end SS+ by final search budget.** The [matched budget replay](../about/agitato-rerolls.md) uses the same archived `pilot.jsonl`, `replication.jsonl`, `setup.json`, release dependencies and grading example as the order replay. It repeats all 96 starts on the calculated redraw arm with three workers. Within each trajectory it clones the state immediately before the last exam. Only that exam's search budget changes. The first two exam entries in the raw JSONL and the top-level grade belong to the 128-rollout control. The optional third exam is the 512-rollout ending. The analyzer reproduces every control field, checks the paired exam inputs and recalculates each placement and grade before reporting rates over all starts, including failures.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 12 server/.venv/bin/python tools/exam/archive/agitato/agitato_order_probe.py "$out/budget" --final-budget --run
server/.venv/bin/python tools/exam/archive/agitato/agitato_budget_results.py "$out/budget"
```

The raw budget replay and `summary.json` are saved under `$GK_DATA/produce/reviews/20261212-agitato-redraws/budget/`. To recheck without rerunning any search, pass that directory to the analyzer. Neither arm includes a retry.

**Confirmed post-midterm grants, offline.** Restore the same dependencies and historical inputs as the archived final order replay, plus the 085909 guard audit. The [corrected baseline](../about/agitato-rerolls.md) uses the same three-worker simulator probe and independent weekly streams, adding only the three named memory cards before the item and Legend pick. Run from the repository root.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 10 server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_grants.py "$out/grants" --replay
```

To analyze without new searches, run `server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_grants.py "$GK_DATA/produce/reviews/20261212-agitato-redraws/grants"`. The saved folder contains the pilot, replication, timing log and summary. The analysis verifies every pre-grant history and W10 exam, unique-card collision counts and normalized opponent rolls, then regrades the observed order variants. It also compares both orders on the same 16 pairs with archived original-order controls. The probe does not edit game configuration or the production simulator.

For the separate eight-pair mandatory-reward sensitivity, pass `--mandatory` to `tools/exam/archive/agitato/agitato_memory_grants.py`. Read the saved result by specifying the same grants directory without `--replay`. To regenerate, provide a fresh output path with `--mandatory --replay` and retain the original grant archive for the controls. This runs seeds 12210000–12210007, requires a pick on every ordinary offer and compares against the exact earlier states. Use `chrt -i 0 nice -n 19` before the Python command for idle priority. The additional replay uses two workers and does not run any game controls.

**Support receipts.** Run `GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/archive/agitato/agitato_supports.py` to print the [six-support ledger](../about/agitato-supports.md), level gates, trigger evidence and lesson controls. Restore the 20261212-082053, 082537, 084016, 085909, 091931 and 092213 Agitato segments in `$GK_DATA/produce/runs`, the matching dated `$GK_DATA/inventory/supports.json`, pinned master supports and Legend extract, and compiled card rules. This is read-only and does not require a fresh Rust build.

For the [owned growth comparison](../about/agitato-supports.md#could-the-owned-cards-deliver-more-growth), also restore the Agitato 20261212-101342 setup segment and master `items.json`. Run `GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_growth.py`. The offline enumeration combines equal growth and SP vectors after each owned slot, retaining the largest opening stat sum for each vector. This is exact for the stated fixed-subject objectives only. The report compares both SP tiers, the reference video growth rates and the recorded trigger opportunities. It does not change the game, the loadout search or the preset.

```sh
export GK_DATA="$PWD/data"
server/.venv/bin/python tools/exam/agitato_pair.py --setup | nice -n 15 target/produce-review/release/examples/agitato_pair 12080001 --rental-range | server/.venv/bin/python tools/exam/agitato_pair.py
server/.venv/bin/python tools/exam/archive/agitato/agitato_midterm.py /tmp/agitato-12080000.jsonl --offers-only --seed 12110000
```

The rental comparison holds the world seed, 8 deals, 16 lesson rollouts, 128 exam rollouts and ガラスはつみ（橙） fixed. The first result is a Lv40/LB0 sensitivity control. The second uses Lv60/LB4, confirmed by the 37 Visual reward. This variant omits the three unverified memory cards and memory effects, retains the simulator's default opening drink, and applies observed reward eligibility. The second command tests actual W1–W3 alternatives against the W10 exam. It holds all other cards and bonuses fixed and does not recreate a server redraw.

**Taps do nothing and the frame never changes** (two grabs pixel-identical, the game still using CPU): look at `journalctl --user -u gk-perception -u gk-gamehost`. If both log `keepalive ping timeout` and reconnect to the gateway bus every ~40 s, the gateway's websockets are stuck while its HTTP still answers. Seen once on 2026-12-08, right after a console stream closed with "no acks for 20 s". `systemctl --user restart gk-gateway` fixes it (it took ~90 s to stop; the game is unaffected). The cause is not found yet.

The game's first run downloads assets on the title screen ("セットアップ中") and again after the first tap ("データダウンロード中"). Do not restart it during those downloads.

## 8. Mac OCR helper (optional)

OCR is almost all of a perception read, and this box's CPU is shared with the game. An Apple Silicon Mac on the tailnet can do the reads instead. The game, the display, frame grabs and actions all stay on this box. Only a lossless BMP of each frame to read goes over the tailnet by default (`GK_OCR_FORMAT=bmp`, ~50× faster CPU encode than PNG-c1 with 100% bit-exact cache and OCR parity; `GK_OCR_FORMAT=png` is also accepted, while lossy JPEG is rejected because it degrades OCR text and breaks exact-byte crop caching), sent over thread-local persistent HTTP/1.1 Keep-Alive connections, and the elements come back.

On the Mac (needs Homebrew's `uv` and `git`, and `gh` logged in for the private repo):

```sh
gh repo clone shedaniel/gakumas ~/gakumas
~/gakumas/tools/setup/mac-ocr.sh          # uv sync, launchd agent com.gakumas.ocr on :7001, waits for /health
```

- `gk-ocr` (`server/gk/agent/ocrserver.py`) loads the same recogniser as `gk-perception`, sharing one lock-protected 5,000-entry text crop cache across all pooled workers so alternating worker requests reuse warm crops. On a non-x86 machine it uses ONNX Runtime, since OpenVINO is only installed on x86 (`GK_OCR_ENGINE` overrides).
- `POST /recognise` accepts BMP or PNG frames; `POST /recognise?ocr_only=1` skips UI chrome vision (`bilateralFilter`, `Canny`/outlines, `find_button`, `find_icon`, `KnownIcons`, badges, tiles, dialogs) and returns raw OCR `text` elements only (backward-compatible with older helpers that ignore the query parameter).
- Keep `server/gk/agent/vision.py` in sync on the host and any OCR helper. An older remote process can still emit malformed control segments. Run `cd server && uv run --with pytest -- python -m pytest -q tests/agent/test_reader.py tests/agent/test_perception.py tests/agent/test_vision_segments.py tests/agent/test_ocr_cache.py tests/agent/test_view_toggle.py` to check transport, perception fast-settle/caching, grouping, shared recognition caching and the 所持スキルカード view toggle offline. Use the helper update procedure below when idle.
- It runs from the user's launchd domain, so the Mac must have that user logged in. Logs go to `~/Library/Logs/gakumas/ocr.log`. Port: `GK_OCR_PORT` (default 7001).
- `mac-ocr.sh remove` uninstalls it. After a `git pull`, run `mac-ocr.sh` again to restart it.
- If 7001 is taken (AirServer listens on 7001; check `lsof -nP -iTCP:7001 -sTCP:LISTEN`), install with `GK_OCR_PORT=7002 mac-ocr.sh`. Later runs keep the installed port, and `GK_OCR_URL` must use it.
- Keep-alive: `gk-ocr` passes `timeout_keep_alive=GK_OCR_KEEPALIVE` (default `60` s, replacing uvicorn's 5 s default) to uvicorn so `Reader`'s persistent HTTP/1.1 connections stay open across battle turns and perception cycles.
- Engine: plain ONNX Runtime CPU. On an M2 Pro an uncached read of a home screen (~45 text lines) takes ~450 ms, a fully cached one ~90 ms. The first read after a start takes ~5 s while ONNX Runtime warms up. The CoreML execution provider (`EngineConfig.onnxruntime.use_coreml`) was tried and is ~5x slower (~2.3 s), because CoreML rejects the models' unbounded dimensions and splits the graph.
- Workers & threads: `mac-ocr.sh` sets `GK_OCR_WORKERS=2` (override with `GK_OCR_WORKERS=n mac-ocr.sh`). Each recogniser's ONNX Runtime uses every core by default, so more workers oversubscribe the CPU (2 concurrent cold reads on 2 uncapped workers measured 0.96× negative speedup). Optional `GK_OCR_THREADS` (positive integer, forwarded and preserved in the LaunchAgent plist by `mac-ocr.sh`, clear with `GK_OCR_THREADS="" mac-ocr.sh`) caps per-session threads (`EngineConfig.onnxruntime.intra_op_num_threads` with `inter_op_num_threads=1`, or `EngineConfig.openvino.inference_num_threads` on OpenVINO). On an M2 Pro, 8 distinct uncached frames took 2.4 s sequentially with any worker count, and 8 sent at once took 2.3 s with 1 worker, 1.9 s with 2, 3.1 s with 4 and 6; capping `intra_op_num_threads` = cores / workers brought 3–4 workers to ~1.6 s in parallel while slowing single reads 10–50%, so `GK_OCR_THREADS` stays unset by default unless tuning concurrent helper workloads.
- No auth, like the gateway. Keep the port off the public internet (macOS's firewall may ask once to allow incoming connections for Python).

On this box, point perception and actions at it and restart them (safe; neither touches the game):

```sh
mkdir -p ~/.config/gk
echo 'GK_OCR_URL=http://<mac-tailscale-ip>:<port>' > ~/.config/gk/gk.env
systemctl --user restart gk-perception gk-actions
```

Both units read `~/.config/gk/gk.env` (`EnvironmentFile=-`, so it is optional; `GK_OCR_FORMAT=png` can also be set there to revert wire encoding from BMP to PNG). The reference box uses `http://100.104.135.48:7002`. `Reader` transparently reconnects and retries once if a persistent socket went stale; if the Mac still fails or does not answer within 8 s, the reader logs it, loads the local recogniser and reads locally for 60 s before trying the Mac again. Delete `gk.env` to go back to local reads.

## 9. Icon detector (optional)

Perception finds P図鑑 icons outside grids with a YOLO model in `data/models/icons/` (`model.xml`, `model.bin`, OpenVINO IR). Without it, only grid tiles are found and named. To build one:

1. Generate the dataset on this box: `server/.venv/bin/python tools/detector/synth.py 6000` writes `data/detector/` (about 700 MB; needs the P図鑑 catalogue and the shots under `data/shots/`).
2. Train where there is a GPU. On Colab (fastest; an A100 or L4 run of 80 epochs costs about 25–30 compute units): upload `detector.tar` somewhere it can be fetched (temp.sh worked: `curl -F "file=@detector.tar" https://temp.sh/upload`, kept 3 days) or to `MyDrive/gakumas/detector.tar`, set `DATA_URL` and `DATA_SHA256` in `tools/detector/train.ipynb` and run it, which writes to `MyDrive/gakumas/runs/` and resumes after a disconnect. On the Mac (M2 Pro, about 11.5 min an epoch at 960 px, so 13 epochs in 2.5 h): tar `data/detector`, serve it on the tailnet (`python3 -m http.server 7010 --bind <tailnet-ip>`), and on the Mac, in a uv venv outside the repo with `ultralytics` and `openvino`: fix `path:` in `data.yaml` to the absolute dir, then `yolo train model=yolo11s.pt data=.../data.yaml device=mps imgsz=960 epochs=80 batch=16 fliplr=0.0 hsv_h=0.01 patience=20`, and `yolo export model=.../weights/best.pt format=openvino imgsz=768,448` (height, width: portrait, like the frames; a square export can't be reshaped afterwards, as its anchors are baked in). Bring files back by uploading to temp.sh (`curl -F "file=@x.tar" https://temp.sh/upload`; download with `curl -X POST <url>`): an http.server started by an agent on the Mac dies when its turn ends.
3. Copy the export's `best.xml`, `best.bin` and `metadata.yaml` to `data/models/icons/` as `model.xml`, `model.bin` and `metadata.yaml`, then `systemctl --user restart gk-perception`.
4. Check it: `server/.venv/bin/python tools/detector/eval.py` prints precision and recall and the names it gives the memory-list icons; boxed frames go to `data/detector/eval/`.
5. Device & shader cache: `Detector` (`server/gk/agent/detector.py`) defaults to OpenVINO `GPU` whenever `GPU` is in `core.available_devices` (otherwise `CPU`), with automatic fallback to `CPU` if `GPU` compilation or inference fails. Set `GK_DETECTOR_DEVICE=CPU` (or `GPU` / `AUTO`) in `~/.config/gk/gk.env` to override. Compiled OpenVINO blobs are cached automatically under `data/cache/openvino` (`CACHE_DIR`) so restarts skip cold GPU shader compilation.

## 10. Android ADB backend (optional, replaces X11/Proton)

`gk-gamehost` and `Grabber` (`gk-perception`, `gk-actions`) support running directly against a USB-connected Android phone (`GK_BACKEND=adb`) instead of DW-Proton on Xwayland (`GK_BACKEND=x11`, the legacy fallback). Only `android-tools` (`adb`) and `ffmpeg` are needed on the host; `scrcpy` does not need to be installed system-wide because the backend pushes a cached `scrcpy-server` jar directly to `/data/local/tmp/scrcpy-server.jar`.

1. **Fetch `scrcpy-server-v5.0.1`** into `<repo>/data/bin/` (the default `GK_SCRCPY_SERVER` lookup path; `/usr/share/scrcpy/scrcpy-server` is also checked):

```sh
mkdir -p <repo>/data/bin
curl -sSL https://github.com/Genymobile/scrcpy/releases/download/v5.0.1/scrcpy-server-v5.0.1 \
  -o <repo>/data/bin/scrcpy-server-v5.0.1
echo '764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536  <repo>/data/bin/scrcpy-server-v5.0.1' | sha256sum -c
```

2. **Connect and authorize the phone over USB ADB** (`adb devices -l` should show `device` state). On the reference box, the phone is a OnePlus `CPH2723` (`3B163W00GNN00000`, Android 16 / SDK 36, physical `1216×2640`, 135 px top cutout) with `com.bandainamcoent.idolmaster_gakuen` installed.

3. **Configure environment variables** in `~/.config/gk/backend.env` (see [ops/gk-gamehost-adb.env.example](../ops/gk-gamehost-adb.env.example)). All three services (`gk-gamehost` / `gk-gamehost-adb`, `gk-perception`, `gk-actions`) load `~/.config/gk/backend.env` via `EnvironmentFile=-`:

| Env var | Default | Purpose |
|---|---|---|
| `GK_BACKEND` | `x11` | `adb` for Android phone via `scrcpy-server`, `x11` for DW-Proton/Xwayland |
| `GK_ADB_SERIAL` | `""` | Device serial; empty auto-picks the single online `adb devices` entry |
| `GK_ADB_PACKAGE` | `com.bandainamcoent.idolmaster_gakuen` | Android package launched/monitored/force-stopped by `AdbGame` |
| `GK_ADB_CROP` | `auto` | Viewport normalization to canonical `540×960` / `960×540`: `none` (recommended with `GK_ADB_WM_SIZE=1080x1920` on tall `>16:9` phones), `auto` (on-device 9:16 crop — clips top/bottom UI on full-screen `19.5:9` phones like `CPH2723`), `host-auto` (full capture + host 9:16 crop), or explicit `x,y,w,h` / `w:h:x:y` |
| `GK_ADB_WM_SIZE` | `""` | Recommended `1080x1920` for tall (`>16:9`) phones: applies `wm size 1080x1920` on start so Unity renders native `9:16` with zero clipping and exact `540×960` geometry, and runs `wm size reset` on clean shutdown |
| `GK_ADB_DISABLE_GESTURE_NAV` | `1` | When `GK_ADB_WM_SIZE` is set and `com.android.internal.systemui.navbar.gestural` is enabled, automatically switches to `com.android.internal.systemui.navbar.threebutton` on start (and restores `gestural` on clean shutdown) to eliminate the ColorOS `InputDispatcherExtImpl` `homegesture_displayid_0` touch dead band at `y ∈ [718, 747]` (`docs/display.md`); set `0` to opt out |
| `GK_ADB_MAX_SIZE` | `960` | `scrcpy-server` `max_size` (with `min_size_alignment=4`, gives exact `540×960` / `960×540`) |
| `GK_ADB_BITRATE_KBPS` | `4000` | Hardware H.264 stream bitrate on the phone |
| `GK_ADB_AUDIO` | `1` | Enable Opus audio from `scrcpy-server` (`0` disables; also auto-disables cleanly if device refuses audio) |
| `GK_SCRCPY_SERVER` | `$GK_DATA/bin/scrcpy-server-v5.0.1` | Path to the `scrcpy-server` jar |
| `GK_ADB_FRAME_SOCKET` | `$GK_DATA/gamehost-frame.sock` | Local Unix socket serving lossless BGR frames/crops to `Grabber` without X11 |

4. **Switch services** with one command. It is the same command in both directions, and it is idempotent:

```sh
tools/switch-backend.sh --dry-run adb   # print what it would change, change nothing
tools/switch-backend.sh adb             # phone
tools/switch-backend.sh x11             # back to DMM PC under DW-Proton on gk-display
```

What it does:

- It links `ops/gk-*.service` from `$GK_REPO` (default `~/.t3/projects/gakumas`, the path the unit files hard-code) into `~/.config/systemd/user/`. It runs `daemon-reload` only when a link changed. It enables `gk-gateway`, `gk-perception` and `gk-actions`, because on the reference box `gk-gateway` had been linked but never enabled.
- **adb:** it first refuses unless `adb devices` lists a phone in `device` state (`--force` skips this check). Then:
  - It puts `~/.config/gk/backend.env` back from `backend.env.adb`, or copies `ops/gk-gamehost-adb.env.example` when there is none. A `backend.env` without `GK_BACKEND=adb` is first moved aside to `backend.env.<timestamp>`.
  - It runs `disable --now gk-gamehost` and stops `gk-game`, `gk-display`, `gk-compositor` and `gk-display-dummy`.
  - It enables and starts `gk-gamehost-adb`.
- **x11:** it moves `backend.env` to `~/.config/gk/backend.env.adb` and never deletes it. If a different `backend.env.adb` already exists, the file goes to `backend.env.adb.<timestamp>` instead. This step is needed because every `gk-*` unit reads `backend.env`, and a `GK_BACKEND=adb` left in it would make `gk-gamehost` run the adb backend. Then:
  - It runs `disable --now gk-gamehost-adb`. That stop runs `wm size reset` and restores gesture navigation when the phone is still alive.
  - It stops `gk-display-dummy`, then enables and starts `gk-gamehost`. Starting `gk-gamehost` pulls in `gk-display` and `gk-compositor`. The script never restarts those two when they are already up, because a restart kills the Linux game.
  - It deletes a leftover `$GK_DATA/gamehost-frame.sock` once `gk-gamehost-adb` is down. `Grabber` takes the adb frame-socket path whenever that socket file exists, whatever `GK_BACKEND` says (`server/gk/agent/frames.py`). A socket left behind by a crashed adb host would therefore send perception and actions to a dead socket.
- It restarts `gk-perception gk-actions` only when it changed the backend, or with `--force`. A no-op run leaves a running procedure alone.
- It then polls `/api/status` and `/api/frame.jpg` until two reads in a row show all of the following, with the same region both times:
  - the wanted backend;
  - `game.state == running`;
  - a capture region;
  - a JPEG over 8 kB.

  The timeout is 420 s for x11 (the launcher waits up to 180 s for CrackProof) and 120 s for adb. Change it with `--timeout`. The exit code is 0 for a live frame and 1 on timeout.
- `systemctl --user disable` on a unit that is linked rather than copied also removes its link from `~/.config/systemd/user/`. That is expected: the next switch links it again.

The x11 game launches with the DMM token in `~/.dmmgameplayerfastlauncher/token.json` (§3). If the launch fails with a login error, run the §3 paste-code login. The token from 2026-12-07 still worked on 2026-12-12.

**Fallback drill, 2026-12-12.** The phone reached 0 % (it was not gaining charge over USB) and left `adb devices`. `tools/switch-backend.sh x11` then brought the DMM game from cold to its title screen in under a minute, with a live `540×960` frame on `:7000` and no login needed. The window first appears at `542×962`, then settles at `540×960` (x 690, y 73). To go back once the phone is charged, run `tools/switch-backend.sh adb`.

**X11 audit after the ADB switch (2026-12-12).**

These were present and matched this file:

- the `ops/` units `gk-compositor`, `gk-display`, `gk-display-dummy` and `gk-gamehost`, plus `xorg-dummy.conf`;
- `~/games/gakumas` (v3.6.1, with the DXVK `d3d11.dll`/`dxgi.dll`);
- `~/.dmmgameplayerfastlauncher` (DW-Proton 11.0-18, the `proton-fork` prefix, `token.json`);
- `<repo>/DMMGamePlayerFastLauncher`;
- `weston`, `Xwayland`, `Xorg` and `ffmpeg`.

The x11 modules import, and the x11 window is the same `540×960` portrait canvas as the phone. Frames and normalised taps are shared, so the perception and produce/exam parsers are not phone-only. These are what still break or are untested on x11:

- **Stale frame socket:** see above. The switch script handles it, and a hand-run x11 start does not.
- **Scroll distances are calibrated on the phone.** On x11 a `wheel` is one X button-4/5 click. `AdbInjector` turns it into slow touch drags, so the pixels moved per notch differ. Re-measure these on x11:
  - the `inventory.py` `ListGeom` drag of 180 px (`steps=20, duration=0.6, hold=0.4`) and its `wheel(270, 700, ±10/12)` page scrolls;
  - `memories.NOTCH = 40`;
  - `road._wait_scroll_frame`, which falls back to a 0.35 s nap on x11.
- **Key events do nothing on x11.** XTest keys never reach the unfocused window ([display.md](display.md)), so a `kind:"key"` such as BACK silently does nothing. Current flows navigate with on-screen buttons.
- **Phone-only code that is harmless on x11:**
  - the ColorOS gesture dead band in `produce.py` (`COLOROS_HOMEGESTURE_DEAD_BAND_Y`) and in `road.CARD_Y = 760`;
  - the adb swipe and long-press paths in `gamehost/adb.py`.
- **Not yet run on x11:** the produce agent, the inventory scrape and the 2026-12-11 deck fallback were developed on the phone only. The Rust crates (`loadout*.rs`, `pick.rs`, `screen.rs`) hold no frame geometry.
- **Fixed pixel positions** (`AGENTS.md`, no hardcoded coordinates) hold on x11 only because the window is exactly `540×960`. A different window size would misplace all of them: `road.py` ≈ 41 sites, `produce.py` ≈ 28, `inventory.py` ≈ 22, `memories.py` ≈ 12, `zukan.py` 5, and `actions.py`/`contest.py`/`cards.py` ≈ 15.

5. **Verify**:
   - **Framing & ColorOS gesture dead-band note for tall (`>16:9`) phones (`CPH2723` finding):** Gakumas renders full-screen across `1216×2640` with interactive UI spanning `y ≈ 135..2580`, so `GK_ADB_CROP=auto` clips top/bottom chrome (`Ver.`, `メニュー`). Use `GK_ADB_WM_SIZE=1080x1920` + `GK_ADB_CROP=none` (the default in [ops/gk-gamehost-adb.env.example](../ops/gk-gamehost-adb.env.example)) so Unity lays out native `9:16` with zero clipping and exact `540×960` frames. On ColorOS with gestural navigation enabled, `wm size 1080x1920` triggers an `InputDispatcherExtImpl` `homegesture_displayid_0` dead band at `y ∈ [718, 747]` (`540×960`); `AdbDisplay` automatically switches to `com.android.internal.systemui.navbar.threebutton` while `wm size` is active and restores `gestural` on clean shutdown (see [docs/display.md](display.md)).
   - `curl -s localhost:7000/api/status | jq '.status.payload | {display, capture: .capture.region}'` should show `"backend": "adb"`, `"alive": true`, battery/temp/charging/screen_on, and `"region": {"x": 0, "y": 0, "w": 540, "h": 960, "full": false}` (or `960×540` in landscape).
   - `curl -s 'localhost:7000/api/host/status?unit=gk-gamehost-adb&lines=40' | jq '{adb, unit: (.systemd.units[] | select(.unit=="gk-gamehost-adb"))}'` (and `#/host` in the web console) shows live phone health (model, serial, Android version, battery/charging, temperature, `1080×1920 → 540×960` viewport, `scrcpy:opus`, packet/frame counters) and `gk-gamehost-adb` journal tails.
   - `curl -o /tmp/adb.jpg localhost:7000/api/frame.jpg` returns a `540×960` JPEG snapshot.
   - Offline unit tests: `uv run --with pytest --directory server pytest tests/gamehost/ -q`.


### P-item catalog audit

After master extraction and the P図鑑 scrape, use a current Rust extension. From the repo root the following checks stay offline, use one build job and leave installed rules untouched. The temporary report lists every ID and simulation gap. The audit fails for missing descriptions, inconsistent stage effects or warnings, and stale name DB entries.

```bash
export GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/debug/libgk_py.so" GK_RUST_WORKERS=1
cargo build -j1 -p gk-py
cargo test -j1 -p gk-produce --lib -- pitem:: album_uses map_item_text item_tests --test-threads=1
server/.venv/bin/python -I tools/exam/pitem_coverage.py --out /tmp/pitem-coverage.json
(cd server && uv run --no-project --with pytest --with httpx -- python -m pytest -q tests/exam/test_pitems.py tests/agent/test_challenge_battle.py tests/exam/test_rules.py tests/exam/test_resolve.py tests/exam/test_gbench.py tests/agent/test_resolve_real.py)
(cd web && GOMAXPROCS=1 pnpm typecheck && node --test tests/inventory.test.mjs)
```

The installed pin has 1,129 IDs and 953 distinct descriptions. Expect zero parse failures. The name DB also includes aliases and four old OCR-only pouch entries. To regenerate just the item DB, keep the exports above, run `out=$(mktemp -d)`, then `server/.venv/bin/python -I tools/exam/compile_rules.py --out "$out"`, inspect `"$out/items.json"`, copy it to `server/gk/exam/rules/items.json` and rerun the audit. Use the standard web build and coordinated host update to deploy. Unset `GK_PY_SO` after the offline checks.

For the Agitato breakdown, keep those exports and restore the December 12 inventory (`data/inventory/{supports,memories,challenge_items}.json`), matching support, memory, card and Legend master extracts, and the 188 paired Agitato segment files under `data/produce/runs/` from 20261210-165448 through 20261212-201257. The repository includes the Dance formation in `tools/exam/agitato_dance_early.json` and the reduced owned test records in `crates/gk-produce/tests/fixtures/agitato_items/`. Run `server/.venv/bin/python -I tools/exam/pitem_coverage.py --agitato --out /tmp/pitem-agitato.json`. The dated rental matches use 20261212-082053 and 20261212-101342. A different archive changes the receipt counts. On pin 1d29cc81 expect 315 partial IDs globally, 173 of 518 matching the item plan, 10 of 38 from owned support events, zero of 16 exact held names and one of 15 exact screen names. For the matched upgrade test, the 20261211-043633 opening is embedded in `crates/gk-produce/src/sim/item_tests.rs`. Run with the master extract present because the simulator tests skip without it.

### Check a stopped lesson offline

From the repository root run `nice -n 10 server/.venv/bin/python tools/agent/lesson_hud_check.py --turns 8 --clear 85 --perfect 250 data/produce/reviews/20261212-102424-sp-held.jpg`. The local reader uses the installed OCR models and rules. Supply one or more saved frames and that lesson's actual master turn count, Clear and total Perfect thresholds including observed Challenge bonuses. The December W4 recording should report SP, turn 4, 5 left, preview HP 21, current HP and shield unknown until deselected, 164 before, 134 preview, score 86. The script has no input backend. Run `cd server && uv run --with pytest -- python -m pytest -q tests/agent/test_lesson_hud.py tests/agent/test_road.py -k 'lesson or read_hud or wait_ready or held_dial'` for the regression tests. Restart only the actions service between controller runs when deploying the Python changes.

For the interrupted W7 Dance lesson, run `cd server && uv run --with pytest -- python -m pytest -q tests/agent/test_w7_recovery.py` from the repository root. The archive checks need the original `data/produce/runs/20261212-135303-*` and `135718` segments and `data/produce/reviews/20261212-reopen-w7err2.jpg`. Missing captures skip those checks. Synthetic tests cover conflicting normal and SP introductions and the automatic reread after a held utility card.

Run `cd server && uv run --with pytest -- python -m pytest -q tests/agent/test_archived_selection.py tests/agent/test_battle_targets.py` from the project root. Archive replays use captures in `data/produce/reviews`, `data/shots/produce` and `data/shots/screens`. Missing captures are skipped. Synthetic checks still exercise missed panels, orange background overlap and ambiguous markers.

To replay the schedule inputs from the project root use `cd server && uv run --with pytest -- python -m pytest -q tests/agent/test_schedule_badges.py tests/agent/test_growth_handoff.py`. With `data/produce/reviews/20261212-reopen-w7start.{jpg,json}` present, the controller test checks the actual schedule and mixed icon/text percentages. The embedded synthetic cases also check each individual SP position at two scales and a map without SP.

**Battle deck scan check.** From `server/`, run `uv run --with pytest -- python -m pytest -q tests/agent/test_road.py tests/agent/test_pile_scan.py -k 'pile or deck_with_spec'`. The synthetic scroll test covers 26 cards across 14 pages. Deploy `server/gk/agent/pile_scan.py` alongside `road.py`. On the next battle compare the `read_piles` journal entries to `deck_read` in the battle's `data/road/traces/*.config.json` snapshot. No live scan is started by these tests.

**Permanent-inventory handoff and W7 sensitivity.** From `server/`, run `uv run --with pytest -- python -m pytest -q tests/agent/test_pile_scan.py tests/agent/test_road.py::test_play_battle_produce_exam_injects_gimmicks_target_and_signature_item tests/agent/test_road.py::test_play_battle_wrong_lifts_never_confirms_wrong_card_and_returns_deck_items tests/agent/test_produce.py::test_run_battle_handoff_preserves_full_deck_and_signature_item`. A resumed battle should record an unknown permanent inventory and retain its battle deck separately. The tests use fixtures only.

For the [W7 comparison](../about/produce-deck-review.md), use the compiled rules, pinned master, release extension and `q_v2.npz` from the deck study. Restore `$GK_DATA/produce/reviews/20261212-110428-offline-256.json`, `20261212-101537-offers/1797071293844.json`, `20261212-reopen-w7_grid.json` and `20261212-reopen-w7start.json` in that review directory. Also restore the 20261212-135100 Agitato segment in `$GK_DATA/produce/runs/` and the prior `*Agitato*1797066028.config.json` in `$GK_DATA/road/traces/` for the ten-turn schedule. From the repository root run `GK_DATA="$PWD/data" server/.venv/bin/python tools/exam/archive/agitato/agitato_w7.py`. It uses 192 paired deals from seed 13400000 by default, adjustable with `--deals` and `--seed`.

**Battle input checks.** Deploy `server/gk/agent/battle_targets.py` together with `road.py`, `pile_scan.py` and `lesson_hud.py`. Run `server/.venv/bin/python tools/agent/battle_targets_check.py data/produce/reviews/20261212-105104-t5.jpg data/shots/produce/37_week10_midterm_hud.jpg data/shots/screens/{bev,buffs,b1}.png` to print detected controls from saved files with no game input. Substitute additional saved frames as needed. Run `cd server && uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_battle_targets.py tests/agent/test_road.py tests/agent/test_scripted_play.py` after building the extension.

Run `cd server && uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_view_toggle.py tests/agent/test_pile_modes.py tests/agent/test_pile_scan.py` for read-only inventory layout checks. Deploy the recogniser in `vision.py` on the OCR host and the controller in `pile_scan.py` and `road.py` on Linux at an idle boundary. Earlier helpers without mode icons still use the layout checks.

**Drink targeting checks.** From `server/`, run `GK_DATA="$PWD/../data" uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_road_drink_targets.py tests/agent/test_road.py -k drink` with the exam extension built. The optional saved-frame cases use the drink icon catalogue and `$GK_DATA/shots/produce/{22_lesson_battle_hud,37_week10_midterm_hud}.jpg` and `$GK_DATA/produce/reviews/20261212-105104-t5.jpg`. Missing captures skip those cases. A live pile-picker refusal leaves the drink unused. See [display evidence](display.md#p-drink-location-and-confirmation) before enabling it.

Run `cd server && GK_RUST_WORKERS=1 uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_training_menu.py tests/agent/test_training_grid.py tests/agent/test_training_evidence.py` after deploying `training.py` with the chooser in `produce.py`. The archived horizontal menu tests use the run beginning `20261212-170708` and the `data/produce/reviews/20261212-w17{custom,picker,selected}.{jpg,json}` pairs. Missing captures skip the associated tests.

Check the Rust payment screen independently with `cargo test -p gk-produce --test guard_tests training_debit_requires_one_complete_p_only_receipt`. The regression uses `crates/gk-produce/tests/fixtures/training-debit.json` from the saved W17 scene, including negative checks for missing and duplicate fields, wrong prices, changed cards or effects, unrelated labels and secondary currency. Rebuild the Python extension via the combined release procedure before relying on that recognition.

From the project root run `cd server && uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_result_evidence.py tests/agent/test_produce.py tests/agent/test_final_retry.py -k "photo or memory or result or retry or reward"`. The isolated result check uses a synthetic orange control plus the actual photo-screen wording. No saved memory or live controller is required.

Deploy `server/gk/agent/card_change.py` with `produce.py`. Check the guarded preview and receipt with `cd server && uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_change_receipt.py tests/agent/test_produce.py -k "change or replacement or receipt"`.

For sequential supply rewards deploy `server/gk/agent/supply.py` and `server/gk/agent/refs/rewards/supply-{gold,rainbow}.png` alongside `produce.py`. Run `cd server && uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_supply.py tests/agent/test_produce.py -k "supply or katsudo"`. The optional shifted-frame test uses `data/shots/produce/45_week13_katsudo_shikyu.jpg`.

Deploy `server/gk/agent/refs/inventory/empty-drink.png` with `road.py` and `produce.py`. It is the empty cup from the rightmost detected toolbar circle in `data/produce/reviews/20261212-reopen-w10t4dial.jpg`. To reproduce the template, resize the frame to the recogniser’s 540 × 960 scale, isolate the band one drink diameter above and below the detected bag, then take the central 72% of a drink diameter around that empty circle. The partial-slot cases in `tests/agent/test_drink_recovery.py` use this capture and the saved Week 4 empty bar.

For interrupted battles, run `cd server && uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_drink_recovery.py tests/agent/test_road_resume.py tests/exam/test_traces.py tests/agent/test_final_retry.py tests/agent/test_road_drink_targets.py tests/agent/test_road.py`. The archived checks use the W7 trace ending in `1797084408.jsonl`, its matching config, the paired W7 and W9 images and scenes under `data/produce/reviews`, and the P図鑑 drink icons. Missing archives skip only dependent checks. Update `produce.py`, `road.py` and `gk/exam/traces.py` together at a normal idle deployment.

**Combined Produce release verification.** From repo root, `nice -n 10 cargo build --release --locked -j 2 -p gk-py -p gk-produce --lib --bin produce_sim` builds the shared Python extension and simulator together. If the calling shell has a shorter timeout than the build, the same finite build can run as a transient user service via `systemd-run --user --unit=gk-produce-release-$(date +%H%M%S) --property="WorkingDirectory=$PWD" --property=Nice=10 --property=CPUQuota=190% --property=CPUWeight=30 --setenv="PATH=$PATH" --setenv="PYO3_PYTHON=$PWD/server/.venv/bin/python" "$(command -v cargo)" build --release --locked -j 2 -p gk-py -p gk-produce --lib --bin produce_sim`. Use `journalctl --user -u <printed unit> -o cat` to confirm success. Use one build at a time. A single-seed integration check is `GK_DATA="$PWD/data" nice -n 15 target/release/produce_sim --runs 1 --seed 12080001 --deals 2 --workers 1 --preset agitato-live --exam-rollouts 128 --midterm-item 'ガラスはつみ（橙）' --dump /tmp/produce-smoke.jsonl`. Inspect the file for the week and exam traces. A single seed cannot establish grade odds.

### Compare late lesson rollouts offline

Use the [Wave 76J experiment](waves/wave-76j.md) from a checkout with a synced server environment and `GK_DATA` pointing to the archived master, loadouts and trace. Build both revisions with the same release settings. The example keeps all outputs under `target` and leaves the running installation alone. Set `baseline` and `candidate` to the two source revisions before starting. Wave 76J rejected the candidate, so its report commit has the baseline Rust code. The report describes how to reconstruct the experimental candidate in a separate source tree.

```bash
export RAYON_NUM_THREADS=4 GK_RUST_WORKERS=4 GK_DISTILL_POLICY=none PYTHONPATH="$PWD/server"
out="$PWD/target/lesson-rollout"
mkdir -p "$out"/{base,candidate}
cp "$GK_DATA"/produce/loadout_{kotone_sekaiichi,hakusen,kotone_garakuta,metamorphose}.json "$out/"
for arm in base candidate; do
  rev=$baseline
  if [ "$arm" = candidate ]; then rev=$candidate; fi
  git archive "$rev" Cargo.lock Cargo.toml crates | tar -x -C "$out/$arm"
  nice -n 10 cargo build --manifest-path "$out/$arm/Cargo.toml" --locked --release -j 2 -p gk-py -p gk-produce --lib --bin produce_sim
  cp "$out/$arm/target/release/produce_sim" "$out/$arm/"
  export GK_PY_SO="$out/$arm/target/release/libgk_py.so"
  nice -n 10 server/.venv/bin/python tools/exam/lesson_rollout.py "$GK_DATA"/road/traces/*1798761668.jsonl replay
done
for name in kotone_sekaiichi hakusen kotone_garakuta metamorphose; do
  case "$name" in
    hakusen|metamorphose) arms="candidate base" ;;
    *) arms="base candidate" ;;
  esac
  for arm in $arms; do
    nice -n 10 server/.venv/bin/python tools/exam/lesson_rollout.py "$out" "$arm" --only "$name" --exams 256
  done
done
GK_PY_SO="$out/base/target/release/libgk_py.so" nice -n 10 server/.venv/bin/python tools/exam/lesson_rollout.py "$out" summary
```

The replay uses each logged decision independently with the original prior actions. Wave 76J used `taskset -c 4-7` from util-linux on this host to share four CPUs with concurrent tests. Choose CPUs available on your host if reproducing this constraint. The campaign saves per-seed dumps and elapsed wall and child CPU seconds. Use `--only kotone_sekaiichi --seed 76099900 --runs 1 --exams 256` for a separate timing pilot, then run the complete command to replace the pilot rows. The summary checks seed order and settings, compares the pre-Final inventory using a common forecast model and averages paired differences across loadouts within each seed before computing joint SE.

For the Wave 76J checks, use the same environment and set `GK_PY_SO` to the build under test. Run `nice -n 10 cargo test --locked --no-fail-fast -j 2 -p gk-exam`, then `CARGO_PROFILE_TEST_OPT_LEVEL=2 CARGO_PROFILE_TEST_CODEGEN_UNITS=32 CARGO_PROFILE_TEST_DEBUG=0 RUST_TEST_THREADS=2 nice -n 10 cargo test --locked --no-fail-fast -j 4 -p gk-produce --lib --tests`. Optimizing the test build shortens the campaign simulations. For Python run `nice -n 10 uv run --project server --frozen --with pytest --with httpx2 python -m pytest -q server/tests/agent/{test_road,test_training_instances}.py server/tests/exam/{test_traces,test_search,test_rust_search}.py`. The report lists known failures on the base revision.

### Replay exam criteria and turn order

Use the [Agitato fidelity audit](../tools/exam/produce_fidelity.py) inputs plus the earlier Agitato trace ending 1796990358 and the distilled `data/models/q_v2.npz`. Build `gk-py` in release mode and `cargo build --locked -j 1 -p gk-produce --example grade_observation` once. Run `GK_DATA="$PWD/data" nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_criteria.py` from the repo root. This uses one worker, 256 paired final deals starting at 12161000 and 128 paired lessons per assumption with independent final draws. Use `--deals`, `--week-deals` and `--seed` for other sample sizes. Add `--orders` to run only the profile and early schedule check. This varies unknown early slots under two hypothetical distributions and always retains the final three types. The [results and assumptions](../about/agitato-criteria.md) apply to master pin `1d29cc81`. The scripts leave recorded data untouched.

### Test early 最高傑作 in the recorded final

Restore the December 12 deck review stage and trace above, the installed rules, `$GK_DATA/master` and `$GK_DATA/models/q_v2.npz` (SHA-256 `f3e04206618bc4d8c359dacaaa7ed3660842c5ac4c05c724bb632c2d59018fb2`). Use the existing release libraries in `target/release/deps`. On a fresh checkout build them once with `cargo build --release --locked -j 1 -p gk-produce --lib`. The [probe](../tools/exam/archive/agitato/agitato_activation.py) expects one matching rlib each for gk_produce, gk_exam and serde_json. It compiles only its [standalone driver](../tools/exam/archive/agitato/agitato_activation.rs) in a temporary directory. From the repository root run

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 13 server/.venv/bin/python tools/exam/archive/agitato/agitato_activation.py --seed 12340000 --pairs 96 --rollouts 128 > "$out/activation.jsonl"
server/.venv/bin/python tools/exam/archive/agitato/agitato_activation.py --summary "$out/activation.jsonl"
```

One worker runs seven policies on each seed. For a short check use `--pairs 2`. For two independent batches use 48 pairs each starting at 12340000 and 12340048, then pass both output paths to `--summary`. It rejects duplicate or unmatched deals. The [results](../about/agitato-activation.md) explain the seven arms and the limits of the simulated choices. No game or service access is needed.

### Check the W15 and W16 card rankings

Use the existing release libraries and pinned inputs from [the 最高傑作 replay](#test-early-最高傑作-in-the-recorded-final), including the December 12 stage, trace and q_v2 model. Also restore `$GK_DATA/produce/runs/20261212-092213-*Agitato*.json`. From the root run the [offline check](../tools/exam/archive/agitato/agitato_offer_check.py) with its [Rust driver](../tools/exam/archive/agitato/agitato_offer_check.rs). The driver builds in a temporary directory and uses one search worker. Allow several minutes for the full pilot.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_offer_check.py --seed 12470000 --pairs 96 --save "$out/offers.json"
server/.venv/bin/python tools/exam/archive/agitato/agitato_offer_check.py --read "$out/offers.json"
```

Use a new output path. The second command summarizes saved scores without the model or a build. Use `--pairs 2` for a smoke test. Each of five decks gets that many matched fast and 128-rollout searched finals, then 2,048 additional fast deals. The [report](../about/agitato-offer-check.md) explains the paired differences, short screens and limits of the replay.

### Compare adaptive and fixed offer budgets

Use the [W15 and W16 replay](#check-the-w15-and-w16-card-rankings) inputs, release libraries and server Python environment with NumPy. Run from the repository root. Each stage uses one worker. Allow roughly 15 minutes total on the December host.

```sh
export GK_DATA="$PWD/data" OPENBLAS_NUM_THREADS=1
out=$(mktemp -d)
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_adaptive.py --test
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_offer_check.py --seed 13080000 --pairs 96 --save "$out/search.json"
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_adaptive.py --seed 13200000 --blocks 512 --save "$out/quick.json"
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_adaptive.py --read "$out/quick.json" --search "$out/search.json" --timing 16
```

The [analysis](../tools/exam/archive/agitato/agitato_adaptive.py) compiles its [standalone Rust driver](../tools/exam/archive/agitato/agitato_adaptive.rs) in a temporary directory for each command. Use new output paths. Each quick block is 256 keyed deals for each of five decks. Another 8,192 per deck are reserved for independent quick comparisons. The analysis rejects overlapping quick and search seeds. It uses only the searched scores from the search file. With `--timing N` it also reruns the first N long blocks incrementally for both pages, checking picks, costs and stopping depths against the cached replay. Omit timing to analyze saved files without the model or captures. For a smoke test use `--pairs 2`, `--blocks 2` and `--timing 1`. See the [results](../about/agitato-adaptive.md) for the stopping rules, matched budgets and limits.

### Recheck the parked Agitato W5 shop offline

From the repository root, with the release `gk-py` extension built and the saved data available, run `GK_DATA="$PWD/data" server/.venv/bin/python tools/agent/w5_checkpoint.py --deals 256`. The script reads six `$GK_DATA/produce/runs/20261212-<stamp>-初-legend-葛城リーリヤ_Agitato_.json` snapshots, using stamps 101537, 102424, 104807, 105104, 105918 and 110428. It also needs `$GK_DATA/produce/reviews/20261212-101537-offers/1797073504183.json` and the `20261212-110428-held.json` and `20261212-110428-prestop.json` gateway scenes in the reviews directory. Pass `--out <new-review.json>` to create an offline report. The command refuses to overwrite any file. The original 256-deal review is `data/produce/reviews/20261212-110428-offline-256.json`. From `server/`, run `GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_w5_checkpoint.py` to check the local evidence.

**Future reopening.** The game alone stopped through Game Host Stop at 20:55:30 JST. Its server-side save still needs verification. On authorization to reopen, first check that the actions queue is empty and no one is controlling the game. Use Live → Game → Start and inspect the fresh frame. Continue only the existing プロデュース中 / プロデュース再開 session after verifying the exact 葛城リーリヤ【Agitato】 identity. Stop at any new production, AP, retry, boost, purchase or ambiguous prompt. If the existing 相談 shop returns, save `curl -fsS http://127.0.0.1:7000/api/scene -o /tmp/gk-reopened-shop.json`. Add `--verify-scene /tmp/gk-reopened-shop.json` to the offline command above. A difference requires another review. Confirm the deck and Challenge counters separately. The report never issues game commands. A plain `produce-play` cannot resume an interrupted shop. `resume_lesson` expects a lesson or its stat gain banner.

**Explicit shop verification.** From the repository root, generate a separate receipt with `GK_DATA="$PWD/data" server/.venv/bin/python tools/agent/w5_checkpoint.py --receipt data/produce/reviews/20261212-110428-shop-receipt.json`. Skip creation if that file already exists. It pins the evidence by SHA-256. Retain the original six saved snapshots and three observations. For a network-free check run `cd server && GK_DATA="$PWD/../data" uv run --no-project --with pytest -- python -m pytest tests/agent/test_shop_resume.py tests/agent/test_w5_checkpoint.py`. A fake run exercises the complete controller path. It never connects to the game.

After separate authorization and deployment of `server/gk/agent/shop_resume.py` alongside the controller, the optional `resume_shop` parameter accepts the receipt filename under `$GK_DATA/produce/reviews`. Only after verifying the same active card and unselected shop, the guarded read-only check is `server/.venv/bin/python tools/agent/run.py produce-play "idol=葛城リーリヤ【Agitato】" resume_shop=20261212-110428-shop-receipt.json dry_run=1 max_steps=1`. Keep any real continuation separately authorized. A matching receipt cannot prove that the game's server preserved the old session. Do not proceed if the displayed idol, week, inventory or shop differs.

### Replay the W5 and W13 shop decisions offline

With the release extension and master data installed, run the following from the repository root. The test uses an in-memory controller transport and writes run records only under pytest's temporary directory. The committed fixtures work without the original campaign. The [Wave 76H](waves/wave-76h.md) replay also uses these fixtures to check a free W10 upgrade followed by a 125 P W17 confirmation and a conflicting 150 P debit.

```sh
(cd server && OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 nice -n 15 uv run --no-project --with pytest -- python -m pytest -q tests/agent/test_shop_journey.py)
```

To audit the fixtures against the original December 12 archive, run these read-only checks from the repository root. The extractor projects the end decks and selected decision fields from the 134007, 162741 and 163243 Agitato JSON snapshots in `data/produce/runs/`. Its step numbers follow the original one-based history. The five scene files are verbatim gateway records.

```sh
fixtures=server/tests/agent/fixtures/shop_journey
python tools/agent/shop_journey_fixture.py | cmp - "$fixtures/history.json"
for scene in "$fixtures"/20261212-*.json; do
    cmp "$scene" "data/produce/reviews/$(basename "$scene")" || break
done
```

The replay fixes the initial score ranking, disables unrelated offers and uses the recorded W5 shop and selected deletion controls as layout templates. W13 shelves, picker positions, fresh timestamps, upgrade prompts and reward layouts are reconstructed. Candidate lists preserve the recorded ranking where available. Altered card names, levels, balances, prices, duplicated controls and repeated frames test alternative outcomes. The [capture notes](display.md#agitato-shop-confirmations) distinguish proposals from actual receipts. This test measures execution after assessment and does not estimate the best strategy.

### Compare support payouts at the parked W5 shop

Use the checkpoint above, the pinned master and rule files, and `data/models/q_v2.npz`. Supply the archived 256-deal JSON or create a fresh report with `--out` as above. The command below reads its snapshot and shelf. The new deal count and seed control the Rust comparison independently of the original report’s rankings.

```sh
export GK_DATA="$PWD/data"
cargo test -p gk-produce --lib -- shop_replay final_visit
cargo run -p gk-produce --example shop_replay -- 128 12170000 < "$GK_DATA/produce/reviews/20261212-110428-offline-256.json"
```

Expect six JSON lines on standard output. `owned_0070` uses おい、来てやったぞ！ at Lv40. `historical_effects_only` borrows only the drink effects from the Mao ledger’s three supports, at their recorded levels. Each case compares inventory-only pricing, exchange-only payouts, and exchange plus acquisition. The command uses no game connection, never writes the loadout and makes no changes to default simulations.

### Reconstruct the December Agitato stats

Run `python3 tools/exam/archive/agitato/agitato_ledger.py` at the repository root. It reads `$GK_DATA/master/produce_hajime_legend.json` and `$GK_DATA/produce/runs` (defaults to repo `data`), segments 082537, 084016, 085909, 091931 and 092213 from 20261212. It verifies the weekly evidence, prints stats after each measured window, and reconciles support and lesson totals against [frozen historical controls](../tools/exam/archive/agitato/agitato_week_controls.json). To check raw simulator logs, pass `--controls <seed-12080000.jsonl> <seed-12080001.jsonl> <rental-range-12080001.jsonl>` from the agitato_pair example above, with glass first and rentals ordered 40 then 60. Optional `--export <new-file.json>` writes the reduced controls. New policy versions can change the historical results. See the [week-by-week comparison](../about/agitato-week-ledger.md) for assumptions. For the final evaluation check also supply the support catalog and run the fidelity audit above.

**Growth handoff.** Deploy `server/gk/agent/growth.py` with `produce.py`. No new build or configuration is needed for this Python change with the existing weekly Rust planner. From `server/` run `uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_growth_handoff.py tests/agent/test_resume_lesson.py tests/agent/test_challenge_cap.py tests/agent/test_challenge_battle.py tests/agent/test_selected_schedule.py`. Verify `growth_reading` in a saved run only when the full confirmation or weekly row was readable twice. Old runs with no field keep the idol fallback.

### Check the January Legend video

For [愛幸P’s stat ledger](../about/hajime-video-ledger.md), use the public player at the linked times or inspect full frames locally. The following Bash commands use Arch packages `uv`, `nodejs` and `ffmpeg`. Run from the repository root. Download availability and automatic captions can vary. Keep media outside the checkout.

```bash
review=$(mktemp -d /tmp/hajime-video.XXXXXXXX)
uvx --from 'yt-dlp[default]' yt-dlp --no-cache-dir --js-runtimes node -f '299/135' -o "$review/run.%(ext)s" D3V4Hja1tZ8
uvx yt-dlp --no-cache-dir --write-auto-subs --sub-langs ja --skip-download -o "$review/run.%(ext)s" D3V4Hja1tZ8
for t in 154 158 167 293 354.25 521 596.5 684.75 813 815.25 854 894.25 1001.5 1059 1092 1152.5 1162 1268.75 1694
do
  ffmpeg -v error -ss "$t" -i "$review/run.mp4" -frames:v 1 "$review/$t.png"
done
```

Pause at the numeric result message after the growth animation. Use the next schedule to count additional rewards. For brief popups sample adjacent frames at quarter-second intervals. Use `run.ja.vtt` for commentary only. Compare the same event ID in the dated master files linked in the ledger. Use the final history's rating to identify the right run. Remove the temporary directory after review.

**Account growth and historical awards.** From the repo root run `python3 tools/exam/archive/agitato/agitato_progression.py` with the December Agitato archive, `data/inventory/memories.json` (the complete 2026-12-12 12:39 JST snapshot), the paired setup evidence and extracted support and memory catalogs. It checks candidates against all four memory-card popups. Optional `--awards` downloads three dated public ProduceStepEventDetail YAML files and prints the first-place payouts and their [effect on the January grade](../about/hajime-mao-ledger.md). It leaves the production master pin and the live game untouched.

### Reconstruct the two Agitato formations

From the project root use the extracted master at `1d29cc81` and the checked-in exam rules. Both inputs are embedded from [first.json](../crates/gk-produce/fixtures/agitato/first.json), [second.json](../crates/gk-produce/fixtures/agitato/second.json) and [memories.json](../crates/gk-produce/fixtures/agitato/memories.json). Rebuild after changing any fixture. No inventory or live preset is needed for the two configs.

```sh
export GK_DATA="$PWD/data"
cargo test --release -j2 -p gk-produce --test formation
cargo test --release -j2 -p gk-produce --test formation archived_openings -- --ignored
cargo test --release -j2 -p gk-produce --test formation second_class_and_midterm_receipts -- --ignored
```

The first command after the export checks separation of starting cards and later grants without local data. The next checks both against the master. The final command additionally needs the December 12 UTC Agitato JSON segments 101342, 101537 and 155535 under `$GK_DATA/produce/runs` and `$GK_DATA/road/traces/葛城リーリヤ【Agitato】-produce-midterm-1797087333.config.json`. It checks rental evidence, the class receipt, one 眠気 at the actual midterm and three subsequent grants. The archived files are private and must be restored from the dated snapshot.

### Compare owned Agitato formations

Run `python3 tools/exam/agitato_formations.py` from the project root to validate the [archived trials](../tools/exam/agitato_formations.jsonl) and print their paired results. Only Python's standard library is needed. For a fresh simulation, restore the master, rules and [formation inputs](#reconstruct-the-two-agitato-formations), `$GK_DATA/models/q_v2.npz`, and the private 2026-12-12 `$GK_DATA/inventory/supports.json` (12:27:27 JST, 99) and `memories.json` (12:39:30 JST, 177). No live loadout file is used. The simulator uses two outer workers with one inner worker each.

```sh
export GK_DATA="$PWD/data"
nice -n 10 cargo build --release -j2 -p gk-produce --example agitato_formations
nice -n 10 target/release/examples/agitato_formations tools/exam/agitato_formations.jsonl
out=$(mktemp)
nice -n 10 target/release/examples/agitato_formations >"$out"
python3 tools/exam/agitato_formations.py "$out"
```

With a trial file argument the Rust example checks every archived evaluation of 18,000 or higher against a fresh run, requiring the exact score and a pass. Without one it runs 168 full starts, including failed campaigns. The report checks the two seed blocks, formation identities across stages, rental parity and paired arithmetic. See [selection rules](decision-policy.md#owned-agitato-formation-study).

### Confirm the formation change on 512 starts

`python3 tools/exam/agitato_formation_confirmation.py replay` joins [the challenger](../tools/exam/agitato_formation_confirmation.jsonl) to the [original baseline](../tools/exam/agitato_validation_baseline.jsonl). The files include every start. No account data is needed for replay. Run `python3 -m unittest discover -s tools/exam -p test_agitato_formations.py` to check both archived studies and rejection of mismatched controls.

To repeat the experiment, first restore the [dated inventory](#compare-owned-agitato-formations) and run the [slot 20 baseline](#validate-agitato-slot-20-offline) through its 512 Current trials. Keep the same shell, `GK_DATA`, build tree, source, model and inputs. The commands below reuse the full control traces in `$out/baseline`. They run four challenger workers. To resume after interruption repeat the same `run` command.

```sh
nice -n 10 cargo build -j 2 --locked --release --target-dir "$out" -p gk-produce --example agitato_formations
formation="$out/release/examples/agitato_formations"
study=tools/exam/agitato_formation_confirmation.py
nice -n 10 python3 "$study" run "$formation" "$out/baseline" "$out/dance"
python3 "$study" audit "$out/baseline" "$out/dance"
```

For a single start use `"$formation" dance_early SEED` or `"$formation" current SEED`, substituting a decimal seed. Replace SEED with `config` to inspect the inputs. Only with the original raw baseline can `audit --export PATH` create a new compact challenger archive against the committed control, as this checks every control row including timings. The reported study linked both wrappers to the same archived release libraries and compiled the corrected seven-card formation loader separately because the old library embedded an extra 眠気. Current source already embeds the correction. The original gk-produce library SHA-256 was `6f207223429e5ad1d404387f3e9158dfb2371ac24aadb778864c80241b2093b5`.

### Validate the Dance lineup planners offline

From the project root use Python 3.10+, Git history including `27b1a69`, `c8ca78c`, `bfa89be` and `babccd8`, Bash, GNU tar, Cargo and the [dated inventory](#compare-owned-agitato-formations). Restore the [slot 20 model and five master files](#validate-agitato-slot-20-offline). The [build script](../tools/exam/archive/agitato/agitato_dance_build.sh) copies them and the two private inventory files into a new owner-only directory. Keep that directory private. It uses the original simulator rules and a separate locked release build. No service, extension or game session is needed.

```bash
export GK_DATA="${GK_DATA:-$PWD/data}"
out=$(mktemp -d)/dance
tools/exam/archive/agitato/agitato_dance_build.sh "$out" babccd8
(
  set -e
  cd "$out"
  export GK_DATA="$PWD/data"
  runner=target/release/examples/agitato_formations
  tool=tools/exam/archive/agitato/agitato_dance_validation.py
  "$runner" Control config
  "$runner" Weekly config
  for phase in timing pilot deck-confirmation confirmation; do
    workers=4
    if [ "$phase" = deck-confirmation ]; then workers=2; fi
    nice -n 12 python3 "$tool" run "$runner" "$phase" "$phase" --workers "$workers"
    python3 "$tool" report "$phase" --export "$phase.jsonl"
  done
)
```

The example accepts `Control`, `Weekly`, `Deck` or `Combined` followed by `config` or a decimal seed. The driver checks eight old control histories before each batch. It reports counts and elapsed time, without summarizing partial batches. Each child process has one solver worker and a 300-second limit for study trials. Repeat just the same `run` command to resume after interruption. Keep the binary, inputs, options and folder unchanged. An existing export cannot be replaced. The optional `combined-pilot` phase uses 32 separate pairs. Use two, four or six workers, keeping the total at most six on this host. The [design](architecture.md#dance-policy-comparisons) specifies which starts belong to each study.

For account-free replay, run `python3 -m unittest discover -s tools/exam/archive/agitato -p 'test_agitato_dance_validation.py'`, then `python3 tools/exam/archive/agitato/agitato_dance_validation.py replay tools/exam/archive/agitato/agitato_dance_deck.jsonl` and `python3 tools/exam/archive/agitato/agitato_dance_chart.py tools/exam/archive/agitato/agitato_dance_deck.jsonl /tmp/agitato-dance-deck.html` with an unused chart path. Repeat replay with `agitato_dance_weekly_confirmation.jsonl` and `agitato_dance_deck_confirmation.jsonl` in the same directory for the [two fresh comparisons](../about/agitato-validation.md#dance-lineup-policy-tests). To generate the two-panel standalone chart, run `python3 tools/exam/archive/agitato/agitato_dance_chart.py tools/exam/archive/agitato/agitato_dance_{weekly,deck}_confirmation.jsonl /tmp/agitato-dance-confirmations.html` from the current project root in Bash. Use a fresh output path. The chart uses T3 theme colors when available. Timings depend on machine load.

### Check the separate slot 20 report

From the project root with the dated inventory, master, server environment and default release extension, run `GK_DATA="$PWD/data" PYTHONPATH=server server/.venv/bin/python tools/exam/agitato_candidate.py`. This verifies [agitato_dance_early.json](../tools/exam/agitato_dance_early.json) using the actual slot reader and both dry-run setup steps with no game transport. If the separate report is missing, append `--create` to create it exclusively at that path. The script never overwrites it. The check requires the exact December inventory digests. A new scrape can reorder indices and requires a fresh identity comparison.

The optional explicit report path is `/home/shedaniel/.t3/projects/gakumas/tools/exam/agitato_dance_early.json` in the reference checkout. It is outside `$GK_DATA/produce/loadout.json`. Do not interpret a successful read as evidence that the separate rental picker found the level-60 0122 or that the game applied any changes.

### Screen joint Agitato loadouts

From the repository root, `python3 tools/exam/archive/agitato/agitato_joint.py replay` checks the [compact archive](../tools/exam/archive/agitato/agitato_joint.jsonl) and prints all screening arms followed by the paired result. Run `python3 -m unittest discover -s tools/exam/archive/agitato -p test_agitato_joint.py` for the rejection tests. Both need only the Python standard library and repository files.

To simulate again, supply the [formation study inputs](#compare-owned-agitato-formations), including the exact private December scans, plus `$GK_DATA/inventory/challenge_items.json` from the December 12 slot-one picker. Its SHA-256 is `785de82ff32557f2d85b087a6dd7214c19858fdbb3c805c78fd115ae3de10a47`. The scanner list applies only to that slot. The other two equipped names come from the [second run](../about/agitato-second-review.md). The following isolates the measured simulator and release build from concurrent experiments. Use a checkout containing commit `0c48311`, locally cached Cargo dependencies and enough temporary storage for a release build and trial JSON.

```bash
export GK_DATA="${GK_DATA:-$PWD/data}"
out=$(mktemp -d)
mkdir "$out/src"
git archive 0c48311 Cargo.toml Cargo.lock crates server/gk/exam/rules tools/exam/agitato_dance_early.json tools/exam/agitato_validation.py tools/exam/agitato_rerolls.py tools/exam/agitato_formation_confirmation.{py,jsonl} | tar -x -C "$out/src"
cp crates/gk-produce/examples/agitato_joint.rs "$out/src/crates/gk-produce/examples/"
cp tools/exam/archive/agitato/agitato_joint.py "$out/src/tools/exam/"
nice -n 10 cargo build --manifest-path "$out/src/Cargo.toml" --offline --locked --release -j2 --target-dir "$out/build" -p gk-produce --example agitato_joint
nice -n 10 python3 "$out/src/tools/exam/archive/agitato/agitato_joint.py" run "$out/build/release/examples/agitato_joint" "$out/trials"
python3 tools/exam/archive/agitato/agitato_joint.py replay "$out/trials/agitato_joint.jsonl"
```

The two-worker driver runs the default formation benchmark with one inner worker per campaign. Reissue the same run command to resume interrupted trials with identical inputs. The final archive is created exclusively. Use a new output directory for a new study. The example accepts a JSON array of support ID, memory index and first-slot Challenge item, then `config` or a decimal seed. Use the driver for inventory, design and result checks. Nothing is written to the game or to the active recommendation.

### Compare Agitato memories offline

From the repo root use the existing release `gk-py`, exam rules, `data/models/q_v2.npz`, master extract at `1d29cc81` and the December 12 archive. Restore the 12:39 JST `data/inventory/memories.json` and `data/inventory/raw/memories/{004,081}.json`, `data/produce/runs/20261212-<stamp>-*Agitato*.json` for 082537, 085909, 101342 and 101537, `data/produce/reviews/20261212-175135.stage.json`, and Agitato files in `data/road/traces/` ending 1797064890, 1797066028, 1797067443, 1797071374 and 1797072730 (JSONL and companion config JSON). The optional `data/produce/loadout.json` is printed for comparison only. The [report](../about/agitato-memory-review.md) uses the four IDs from the December 12 18:03 file even if the local recommendation changes.

```bash
export GK_DATA="$PWD/data" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_review.py --screen
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_review.py --inventory --grade
```

The screen uses 64 paired deals starting at 12340000. The second command prints the full eligible list and tests selected swaps on 384 deals from 12350000. Each comparison prints mean, paired change, approximate 95% interval and count at the target (250 lesson, 74,393 midterm, 387,597 final). Expect 58 eligible carriers and a W10 gain of about 9,558 for #172. Omit `--grade` to skip the optional passing-score check if `target/debug/examples/grade_observation` is absent, or build it with `cargo build --locked -j 1 -p gk-produce --example grade_observation`. Override either sample size with `--deals N`. The audit writes no game or inventory data.

### Distill the Agitato final search

Use the [W15 and W16 replay inputs](#check-the-w15-and-w16-card-rankings), server Python with NumPy (pilot 2.5.5), rustc and exactly one existing release rlib per dependency as above. Run from the repository root. The [trainer](../tools/exam/archive/agitato/agitato_student.py) compiles only its [standalone Rust executable](../tools/exam/archive/agitato/agitato_student.rs) in an empty local directory. Keep the same rules, libraries, master and q_v2 for every phase.

```sh
export GK_DATA="$PWD/data" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1
out=$(mktemp -d)
tool=tools/exam/archive/agitato/agitato_student.py
nice -n 19 server/.venv/bin/python -m unittest discover -s tools/exam/archive/agitato -p test_agitato_student.py
nice -n 19 server/.venv/bin/python "$tool" build "$out"
nice -n 19 server/.venv/bin/python "$tool" generate "$out" --seed 56100000 --train 192 --test 64
nice -n 19 server/.venv/bin/python "$tool" fit "$out"
nice -n 19 server/.venv/bin/python "$tool" evaluate "$out"
nice -n 19 server/.venv/bin/python "$tool" report "$out"
nice -n 19 server/.venv/bin/python "$tool" confirm "$out"
```

Generation takes several minutes on one core. For a smoke test use a new directory and `--seed 56300000 --train 3 --test 2`. The directory contains `spec` (stage and pages), `student`, `train` and `test` (JSONL), `model.json`, `played` and `confirm` (paired scores and timing JSONL). For the saved model, replace the fit step with `cp tools/exam/archive/agitato/agitato_student_model.json "$out/model.json"`. For a quick replay of the 256 confirmation deals alone, run build, copy the saved weights and run confirm. It uses the seed plus 300,000. Each data file is created exclusively. After interruption use a fresh directory. Report rechecks logits without simulating. See the [pilot](../about/agitato-student.md) and [format](architecture.md#offline-agitato-move-student). No game or service access is involved.

### Check frozen student transfer

Use the [student prerequisites](#distill-the-agitato-final-search), the second Agitato final config ending in `1797101489.config.json`, current compiled card rules and the 20261212 Agitato run JSON files for 164107 and 170708. The offline adapter `tools/exam/archive/agitato/agitato_transfer.rs` uses the teacher and student implementation directly. It links the existing release libraries into a temporary executable and never installs anything. Run at the root, selecting one permitted CPU on Linux.

```sh
export GK_DATA="$PWD/data" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1
core=$(server/.venv/bin/python -c 'import os; print(min(os.sched_getaffinity(0)))')
out=$(mktemp -d)/transfer
nice -n 19 taskset -c "$core" server/.venv/bin/python -m unittest discover -s tools/exam/archive/agitato -p 'test_agitato_*.py' -k StudentTests -k TransferTests
nice -n 19 taskset -c "$core" server/.venv/bin/python tools/exam/archive/agitato/agitato_transfer.py "$out" --generate
nice -n 19 taskset -c "$core" server/.venv/bin/python tools/exam/archive/agitato/agitato_transfer.py "$out"
```

Generation needs a new directory. After compilation, the paired simulation has a 360-second limit. The last command only verifies and summarizes the saved inputs and outputs. The directory contains `training_spec` for comparison, `transfer_spec` for this run, the `student` executable and `rows.jsonl` with exactly eight groups of seven finals. Keep these private. The report uses the column order hidden-pile q_v2, student, search. Menu indices start at zero. Intervals show the paired mean, lower and upper endpoints. The [transfer findings](../about/agitato-student.md#does-the-gain-transfer-to-the-second-final) apply only to this configuration.

### Compare final search policies

Use the same archive and model as the Agitato criteria check. From the repository root run `GK_DATA="$PWD/data" nice -n 12 server/.venv/bin/python tools/exam/agitato_search.py --pairs 96 --seed 12281000 --rollouts 128 --raw --seconds 150 --output /tmp/agitato-128.jsonl`. Repeat with `--strong 512 --seconds 360 --output /tmp/agitato-512.jsonl` in place of the last four options starting at `--raw`. Add `--timing` and use `--pairs 8` and a fresh output path for the timing check. The soft deadline ends after a complete opening and all its arms. Pairing uses the same opening deck and game RNG, with a separate search RNG. Single worker only. `--reports /tmp/agitato-128.jsonl /tmp/agitato-512.jsonl` checks exact repeated arms before summarizing. Multiple adjacent seed ranges can also be supplied. No game access or release build is performed. See the [pilot scope](../about/agitato-search.md).

### Replay a final Produce evaluation offline

Use the installed server environment, compiled rules, pinned Legend master and `data/models/q_v2.npz`. Restore the 20261212 Agitato segments `163243` (JSON checkpoint) and `164107` (JSONL events) under `data/produce/runs`, plus `data/road/traces/*-produce-lesson-1797093340.jsonl`. From the project root run the following single-job debug checks. No release installation, game input or service restart is involved.

```sh
nice -n 18 cargo test --locked -j1 -p gk-produce --lib pick::forecast
nice -n 18 cargo build --locked -j1 -p gk-py
(
  export GK_PY_SO="$PWD/target/debug/libgk_py.so" GK_DATA="$PWD/data" GK_RUST_WORKERS=1
  export GK_DISTILL_POLICY="$GK_DATA/models/q_v2.npz"
  nice -n 18 server/.venv/bin/python tools/agent/produce_forecast_replay.py --deals 16 --repetitions 3 --out /tmp/produce-forecast-replay.json
  cd server
  nice -n 18 uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_produce_forecast.py
)
```

Use a fresh output path or omit `--out` to print only. The tool replays W14 step 9 as three immediate card choices, without the reroll pool. It checks the original deck, stats and actual W10 result, loads remaining drinks from the preceding lesson and never reads a later result into the model. It compares forecast-on and forecast-off rankings for the same seeds and reports warm single-worker process CPU medians. The output is a single dry-run Produce event suitable for UI tests. New rules can change historical exam scores. The [forecast assumptions](architecture.md#actions) explain how to read these numbers. With the q_v2 model (SHA-256 `f3e04206618bc4d8c359dacaaa7ed3660842c5ac4c05c724bb632c2d59018fb2`), the observed 36,833 first-place W10 result and 16 deals from seed 5000, the W14 replay gave 天真爛漫 a mean of 12,299.19 and a 95% CI for that mean of 11,892.22–12,706.15. Its simulated p10–p90 was 11,351.5–13,293.5. The input stats still predate the W14 lesson reward. This model allows future gains after W14 and omits that unposted change. Seven alternating warm calls per mode took median process CPU times of 2,111 ms without forecasts and 1,938 ms with them on the busy host. This debug comparison does not establish a speedup or the latency of a release build.

To check the chart without replacing the served bundle, run `(cd web && GOMAXPROCS=1 RAYON_NUM_THREADS=1 pnpm typecheck && node --test tests/produceDecision.test.mjs && RAYON_NUM_THREADS=1 pnpm exec vite build --outDir "$PWD/../target/produce-forecast/web")`. Use the Produce chart browser replay above with the JSON output after deploying the matched web, Python and Rust changes through the normal release process.

### Check final placement reranking offline

With the final search inputs and built `target/debug/examples/grade_observation`, run `nice -n 12 server/.venv/bin/python tools/exam/agitato_placement.py --pairs 40 --seed 12318000 --rollouts 128 --seconds 228 --output /tmp/agitato-placement.jsonl`. Use an unused output path. The soft stop waits for all six arms of the current seed. The prior two-pair smoke test used seed 12317777. From `server/` run `uv run --with pytest -- python -m pytest -q tests/exam/test_agitato_placement.py` for independent probability, score inversion and alternative-choice checks. No runtime policy settings are changed.

### Check paired Agitato memory combinations

After the Agitato memory review prerequisites, use the current release extension, q_v2 and the `grade_observation` example. From repo root run `GK_RUST_WORKERS=1 nice -n 14 server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_pair.py --pairs 32 --seed 12352000 --seconds 300 --out /tmp/mem-12352000.jsonl`. Repeat for 32 pairs at 12352032, 16 at 12352064 and 16 at 12352080 using a new output path each time. The separate eight-pair pilot started at 12351000 and is excluded. Each worker can stop at its soft deadline after a complete five-way comparison. Verify no seed gaps before combining. Run `server/.venv/bin/python tools/exam/archive/agitato/agitato_memory_pair.py --reports /tmp/mem-12352*.jsonl` for the [96 paired comparisons](../about/agitato-memory-review.md#five-memory-and-early-offer-combinations-under-search). This tool reads the archives without changing the game, setup or policy.

### Support levels within existing star limits

Run `nice -n 15 python3 tools/exam/archive/agitato/agitato_levels.py` from the repository root using the December 12 supports and memory inventory, master catalog, the original Agitato audit inputs and `data/produce/reviews/20261212-reopen-resume_prompt.json`. Set `GK_DATA` for a different data root. Use `--out /tmp/agitato-levels.json` with an unused path for each card's level, current limit, OCR flags, skill and event unlocks, cumulative EXP gaps and controlled replacement results. Per-level changes to the support card upgrade roll alone are omitted from the breakpoint list. For the separate card-only check run `GK_RUST_WORKERS=1 nice -n 18 server/.venv/bin/python tools/exam/archive/agitato/agitato_levels.py --reward-deals 128` with the release extension and December final replay inputs. The [report](../about/agitato-support-levels.md) distinguishes the two lineups and conditions. No live account or level changes.

**Interrupted exam diagnostics.** Deploy `server/gk/agent/exam_resume.py` with `campaign_state.py`, `pile_scan.py`, `road.py` and `produce.py`. Pass the exact latest failed or stopped run filename without its extension as `resume_exam` to `produce-play` with the exact idol card. Never combine it with another checkpoint. Dry-run mode only verifies the checkpoint and the entry screen. It leaves the schedule closed and does not create a run. The authorized live controller then verifies the underlying exam and the actual schedule before playing. Verify offline with `cd server && GK_DATA="$PWD/../data" uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_exam_resume.py`.

**Interrupted lesson diagnostics.** Deploy `road.py`, `battle_targets.py`, `pile_scan.py` and `produce.py` together. When a title is unreadable on the first pass, inspect the paired `$GK_DATA/road/traces/<trace-stem>.lift-<timestamp-ns>.jpg` and `.json` files for the actual preview before recovery. The JSON includes `meant`, the observed `slot_x` for diagnostics only, and the OCR `scene`. Verify with `cd server && GK_DATA="$PWD/../data" uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_w7_recovery.py tests/agent/test_resume_lesson.py tests/agent/test_shop_resume.py tests/agent/test_pile_scan.py tests/agent/test_battle_targets.py tests/agent/test_road.py`. Recovery uses the guarded controller exclusively. Never send the recorded point back to the game.

### Replay three reward transitions

From the repository root, use the existing server environment and cached dependencies, local RapidOCR mobile models and the matching Rust extension. To isolate the build and test output, run

```bash
out=$(mktemp -d)
CARGO_TARGET_DIR="$out" cargo build --offline --release -p gk-py
(cd server && GK_PY_SO="$out/release/libgk_py.so" GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_reward_transitions.py)
```

Restore the December 12 Agitato run snapshots for 135100, 154633, 165708 and 170708 and the full parent chains for 154633 and 165708 under `data/produce/runs`. Under `data/produce/reviews` restore the JSON/JPEG pairs `20261212-135100-offers/17970835{17166,18767,21280,23582,33323}`, `20261212-reopen-{w6stop,w7start,w10ranking,w10popup}` and `20261212-w16post{,2}`. The separate points control reads `data/shots/produce/25_lesson_perfect_ppoints.jpg`. Missing archives skip affected tests. The [replay](../server/tests/agent/test_reward_transitions.py) uses an inert input sink and forces any OCR to run locally. No service is required.

### Check unattended Produce readiness

Use the existing server environment, matching release extension, rules, master data and local archives. From the repository root with the cached pytest and httpx2 dependencies, run

```bash
(cd server && nice -n 19 uv run --offline --no-sync --with pytest --with httpx2 -- python ../tools/agent/produce_readiness.py)
(cd server && GK_DATA="$PWD/../data" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1 nice -n 19 uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_produce_readiness.py)
```

The first command runs selected tests on one worker. Exit 1 with BLOCKED is expected while progression is incomplete, even with pytest=0. The second tests the census, gates and archived controls. Restore the matching `data/produce/{runs,reviews,retries}` (including the 195812 rollover marker and both free retry receipts), `data/road/traces`, `data/shots/produce` and `data/zukan` from the archive. The Week 16 tests use segment 165708, `20261212-w16post{,2}.json` and the drink delay controls use `20261212-{w18drink3,drinkobs-10554,w18t6}.{json,jpg}` under reviews. Missing or skipped checks cannot qualify. Neither command uses a game service, submits actions or builds the extension.

To verify the pinned ledger from retained user journals on the archive host, use the following from the root. Only this optional step needs journal access.

```bash
journal=$(mktemp)
journalctl --user -u gk-actions --no-pager -o json --since '@1797070420' --until '@1797106383' --output-fields=MESSAGE,_PID --grep='produce-play:' > "$journal"
python3 tools/agent/produce_readiness.py --extract "$journal" --through 20261212-201257 | diff -u server/tests/agent/fixtures/readiness/interruptions.tsv -
rm "$journal"
```

Use a matching release extension for the Week 6 receipt and grade checks. For an isolated build, set `GK_PY_SO` to the absolute path of its `release/libgk_py.so` before running the two commands. The grade check uses `20261212-final-evidence-11598-1797106126.json` from reviews. The extraction cutoff includes the completed exit. Only interruptions are emitted. Earlier cutoffs can be replayed with `--through`. Investigate any later linked segment before changing the endpoint or its expected source chain. A gap in retained journal history can hide an unsaved attempt. See [evidence limits](architecture.md#unattended-produce-evidence).

### Run the sparse campaign replay

From the project root with the same extension, local OCR models and archives as the readiness check, run

```sh
(cd server && GK_DATA="$PWD/../data" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q -rs tests/agent/test_campaign_replay.py tests/agent/test_post_exam_run.py)
```

Restore the 12 December 2026 Agitato JSON segments from 101342 through 201257 UTC, the [three reward captures](#replay-three-reward-transitions), [training images and customizations](#replay-w17-training-through-final-entry) and [ending archive](#replay-the-archived-agitato-ending-offline). The setup template ships in `server/tests/agent/fixtures/setup/step4-confirm.json`. The driver writes to pytest temporary storage only and uses a local-only Reader. Run the four cases clean, disturbed, changed_price and overwrite together. Skipping a missing archive supplies no evidence. The sparse route has one controller invocation and a resource bridge before W17. It cannot certify an uninterrupted campaign.

Deploy the updated `produce.py` and `day_reset.py` together on the next normal controller reload. No new service or scheduled action is needed. The registered and direct `produce-play` defaults are now 3,000 steps, matching the explicit live workflow. Dry run remains the default, explicit step limits still apply, and the controller keeps the existing separate retry, loop, and spending checks. Look for the read-only `observe_home` event after the verified completion tap. Missing or false `home_after_exit.observed` leaves Home unverified. Never relaunch Produce to collect a missing receipt.

### Repeat the seeded campaign drills

Restore the [sparse replay](#run-the-sparse-campaign-replay) and [battle timing](#measure-the-battle-read-changes) archives. From the root, with the matching extension and local OCR models, run

```sh
(cd server && GK_DATA="$PWD/../data" GK_CAMPAIGN_DRILLS=32 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q -s --tb=short tests/agent/test_campaign_stress.py tests/agent/test_timeout_journey.py tests/agent/test_late_hud.py)
```

`GK_CAMPAIGN_DRILLS` sets how many route variations to run from seed zero. The minimum and default are four in the readiness suite. With 32, count the 32 positive drill cases separately from the five additional controls. Each drill prints its seed, number of actions, delayed transition names, virtual timestamps and redraw counts. An assertion failure or missing archive invalidates that case. The captured battle hand changes and the five timeout journeys run separately. Synthetic timestamps are for ordering and expiry checks only, never a speed measurement.

### Verify one recorded Produce exit offline

With matching server dependencies and the current Rust extension, use the exact completed JSON filename without its extension. Keep the original `$GK_DATA/produce/runs/<run_id>.json` and `$GK_DATA/produce/evidence/<run_id>/events.jsonl` together. From the project root, run

```sh
server/.venv/bin/python tools/agent/verify_produce_exit.py --data "${GK_DATA:-$PWD/data}" "$RUN_ID"
(cd server && GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q -rs tests/agent/test_exit_evidence.py)
```

The first command reads local files only. Exit 0 verifies the recorded exit transition alone. Missing or inconsistent evidence returns 1. The test suite uses a reconstructed positive and deliberately broken controls, plus the historical unverified exit. Restore the 201257 run and w18complete scene from the December 12 archive for those tests. No live controller or OCR service is required. An old run without bundled evidence stays unverified, even if Home was observed separately.

### Replay Produce scene sequences offline

Use the existing server environment, release extension, master and rules. From the repository root, run the following in Bash. Select an allowed CPU from the current process mask. The regression tool has no game connection and writes run records only into a temporary directory.

```bash
export GK_DATA="$PWD/data" GK_RUST_WORKERS=1 RAYON_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
cpu=$(awk '/Cpus_allowed_list/ {print $2}' /proc/self/status | cut -d, -f1 | cut -d- -f1)
nice -n 15 taskset -c "$cpu" server/.venv/bin/python tools/agent/produce_sequences.py
(cd server && nice -n 15 taskset -c "$cpu" uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q -rx tests/agent/test_produce_sequences.py)
```

Add `--case final-repeat` to the Python tool to isolate the duplicate advance, or `--case w13-full` to reproduce the four unresolved drink reads. Compare `--case w13-popup` and `--case w13-clean` for the captured and normalized 星のリトルプリンス reward title. The tool emits one JSON line per case. Exit 1 flags any unexpected input, including the known duplicate. Exit 2 means at least one local capture is missing. The tests skip only affected cases and mark the exact known duplicate as an expected failure.

The checked-in OCR is in `server/tests/agent/fixtures/produce_sequences/`. For `w12-grid` restore `$GK_DATA/produce/reviews/20261212-w12{t3,grid}.{json,jpg}`. For `w13-rewards` and `w13-delay` restore `$GK_DATA/shots/produce/45_week13_katsudo_shikyu.jpg`. The other cases need no archived images or OCR helper. To extend the [replay](architecture.md#offline-produce-scene-sequences), retain the normalized scene elements from a saved payload or from local `Reader(url="")` on a saved screenshot. Add a named list of `Read` observations and assert the exact frame, input kind and target in the test. Never replay logged positions into the game.

### Offline special training replay

Use the existing server environment, Rust extension, current master/rules, policy model and drink catalogue. From the repository root run `GK_DATA="$PWD/data" GK_RUST_WORKERS=1 nice -n 15 server/.venv/bin/python tools/agent/training_replay.py --deals 512`. It reads the archived `data/produce/reviews/20261212-reopen-w9start.{jpg,json}`, `data/produce/runs/20261212-143532*.{json,jsonl}` and `data/road/traces/*-produce-lesson-1797084408.config.json`. It makes no game connection. Deploy `server/gk/agent/training.py` alongside `produce.py`. From `server/` run `GK_DATA="$PWD/../data" GK_RUST_WORKERS=1 uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_training*.py tests/agent/test_produce.py -k 'tokubetsu or training_'`.

Check six active tiles, five distinct names, 12 priced effects and a 20P minimum. With both drinks recovered, 512 paired deals preferred inspecting 楽観的+ for パラメータ追加 (70P) on both the saved deck plus visible tiles (14 cards) and the earlier 16-card opening plus one confirmed reward. The latter is a sensitivity check. Both opening scans agreed on counts but reached the scan limit and lesson upgrades can expire. At 256 deals the smaller deck narrowly preferred 存在感+ instead. Neither estimate proves the full permanent deck or a realized score gain.

**Campaign continuity.** Deploy `server/gk/agent/campaign_state.py` together with `produce.py`. Keep all original `$GK_DATA/produce/runs/*.json` segments and retry receipts. The controller automatically links an in-progress Home prompt, map or reward to a matching live segment updated within 15 minutes. If the automatic check expires, use the latest real JSON stem and exact card, first with `server/.venv/bin/python tools/agent/run.py produce-play "idol=$IDOL" "resume_campaign=$RUN_ID" dry_run=1 max_steps=1`. That check leaves the archive untouched. Only on authorized live continuation use `dry_run=0` and the normal step budget. Use the dedicated lesson, exam or verified shop procedure for interrupted battles and spending. Never combine resume parameters. An ambiguous, completed or mismatching checkpoint must be investigated before continuing. Offline checks from `server/` use `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_campaign_state.py tests/agent/test_resume_lesson.py tests/agent/test_shop_resume.py tests/agent/test_challenge_battle.py tests/agent/test_final_retry.py`. The archive test skips without the original December 12 W7 opening.

#### Verify Produce recovery offline

Build the native extension in the checkout that supplies the Python controller. From the repository root, use a configured server virtual environment with the dependencies above. The Python tests use temporary run directories. Point `GK_DATA` at the full extract before running the Rust tests. The small fallback catalog lacks several training receipt cards.

```sh
export GK_DATA="${GK_DATA:-/media/gakumas/data}"
export CARGO_TARGET_DIR="$PWD/target"
cargo test -p gk-produce-ui
cargo build --release -p gk-py
GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" \
  uv run --project server --no-sync --with pytest python -m pytest -q \
  server/tests/agent/test_recovery.py server/tests/agent/test_diagnostics.py \
  server/tests/agent/test_handlers.py server/tests/agent/test_ocr_noise_fuzz.py
```

If the controller logs that `gk-py` lacks `offer_key_compare`, recovery parks without input. Rebuild the extension from the same checkout and verify `GK_PY_SO` as above. For the [Wave 75G](waves/wave-75g.md) battle and receipt checks, use the same pytest command with `server/tests/agent/test_road.py server/tests/agent/test_reward_transitions.py`. Supply the December 12 and 17 Agitato archives and current memory inventory. The two archived schedule tests use eligible memory slots from the current inventory because the saved indices change after a rescan. They check the transition and guard. The forecast score can differ from the archive.

Live Produce enables recovery by default. Set `GK_RECOVERY_LADDER=0` in the controller environment before startup to disable it. Dry runs always skip recovery. Look in `$GK_DATA/produce/diagnostics/<run_id>/<seq>-<screen>-r7/` for a parked decision. Read `bundle.json` and use `View.parse(payload["views"][i])` from `gk.agent.scene` to reconstruct observation `i`. An optional `frame-i.png` comes from the matching perception receipt. Missing or overwritten source images leave a scene-only replay. Treat these bundles as local diagnostic data.

#### Capture Produce evidence offline for later review

Deploy `server/gk/agent/{actions,perception,produce_evidence,produce,campaign_state,road}.py` together and load the new code in both Actions and Perception between runs. Both use the same writable `$GK_DATA`. Live guarded Produce recording defaults on. `GK_PRODUCE_EVIDENCE=0` in Actions disables it. Dry runs never record. Use the run ID to find `$GK_DATA/produce/evidence/<run_id>/events.jsonl` and linked PNGs. Keep these private with the corresponding original `produce/runs` and `road/traces` files. Allow up to 232 MiB plus filesystem overhead per segment in sampled mode. No automatic pruning. A pre-log attempt can leave a directory without a matching saved run. A stale `.active` after a crash does not establish completion.

From `server/`, run `GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_produce_evidence.py tests/agent/test_actions_queue.py`. The full fake transport test uses the archived 200548 chain and `20261212-w18complete` scene/image, then a synthetic Home. The real controller emits one exit tap to an inert socket. Check that consent-sensitive or unclassified observations contain only a timestamp, step and reason and that an unavailable frame has no image link. See [archive format](architecture.md#guarded-produce-observation-archive).

#### Preserve decisions for repeated offline replay

Set `GK_PRODUCE_EVIDENCE=full` in the environment of both `gk-actions` and `gk-perception` before starting those processes between runs. Verify both startup journals contain `Produce evidence mode=full schema=1`. Unsetting the variable restores sampled recording. A mixed deployment can omit exact images. Reserve 16 GiB per segment for the high-coverage evidence directory, plus original run files, traces and filesystem overhead. Never prune linked parent segments independently. The run directory must not already exist. Save the original `events.jsonl`, linked images and all linked `produce/runs` and `road/traces` files. Verify the start mode, final run digest and drop count, then read omission counts before drawing conclusions. A failed preflight can leave only evidence without a saved run.

From `server/` run `GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_full_evidence.py tests/agent/test_battle_evidence.py tests/agent/test_exit_evidence.py`. These tests use temporary directories and an inert transport. The archived exit test needs the original 200548 chain and completed summary. The other full-mode tests cover privacy, image and metadata boundaries, mirror RNG, setup intent and repeated reconstruction from checkpoints. [Record format](architecture.md#guarded-produce-observation-archive).

#### Replay a linked Produce with the current simulator

Run at the project root after the recorder has closed. Set `GK_DATA` to the archive root. Keep original run JSON, matching `produce/evidence/<run_id>/events.jsonl`, `road/traces/*.jsonl` and their exact `.config.json` snapshots. Use the normal server Python, compiled rule files, master extracts and an existing `gk-py` extension. The optional prebuilt `target/debug/examples/grade_observation` is described under [final evaluation](#replay-a-final-produce-evaluation-offline). The tool never builds dependencies or uses a game connection. The following commands write only new local reports and an exclusive manifest, with no saved inputs changed.

```sh
export GK_DATA="$PWD/data" GK_RUST_WORKERS=1 OPENBLAS_NUM_THREADS=1
out=$(mktemp -d)
tool=tools/agent/produce_replay.py
server/.venv/bin/python "$tool" latest --repeat 2 --manifest-out "$out/inputs.json" > "$out/replay.json"
server/.venv/bin/python "$tool" --manifest "$out/inputs.json" --repeat 2 > "$out/again.json"
cmp "$out/replay.json" "$out/again.json"
python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["summary"])' "$out/replay.json"
```

Substitute a unique run-ID prefix, root or continuation for `latest`. The historical second Agitato campaign uses `20261212-101537` through `20261212-201257`. Selector resolution follows explicit links, excluding dry runs. The unlinked setup attempt at 101342 stays separate. Missing parents, forks, overlapping segments, a running segment, changed trace prefixes, changed pinned files or nondeterministic repeats return status 2. Status 0 means a report was produced. Inspect `summary.unknown_by_kind`, `summary.divergence_by_kind`, `summary.first_battle_difference` and `draw_explained` before drawing conclusions. Empty or incomplete battle evidence does not establish agreement.

Keep the manifest with a private copy of the source data and matching checkout, master, rules and binaries for exact reproduction. The manifest hashes the files consumed and pins the run. It cannot restore overwritten files. To evaluate a new engine deliberately, retain the old report and run again with a new output directory and no prior manifest. Compare the two reports by trace filename and move. Do not edit the original archive to make an older manifest pass.

For regression checks run from `server/` with the same data environment.

```sh
uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_produce_replay.py tests/agent/test_full_evidence.py tests/agent/test_timeout_journey.py tests/agent/test_exam_recovery_journey.py tests/exam/test_traces.py
```

#### Replay the Week 11 activity

Deploy `server/gk/agent/activity_schedule.py` with `produce.py` and `campaign_state.py`. From `server/` run `GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_activity_schedule.py tests/agent/test_campaign_replay.py`. Restore the local 20261212-160414 Agitato JSON and the sparse replay fixtures. Original Week 11 frames are unavailable. The replay uses the journal’s option identities and selected control boxes, with synthetic placement of missing controls. The disturbed case must cross five partial menus without choosing rest.

#### Campaign continuity checks

**Verify campaign checkpoint continuity offline.** Deploy `campaign_state.py`, `produce.py`, `legend_reward.py` and `day_reset.py` together from `server/gk/agent/`. From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_campaign_continuity.py tests/agent/test_campaign_state.py tests/agent/test_w7_recovery.py tests/agent/test_reward_transitions.py tests/agent/test_post_exam_run.py`. The continuity test reads `tests/agent/fixtures/readiness/interruptions.tsv` and advances a temporary archive one live segment at a time, including the separate opening setup. Keep the original 20261212 Agitato runs and lesson configuration files under `$GK_DATA/produce/runs/` and `$GK_DATA/road/traces/`. The archive test skips when the endpoint is absent. Missing intermediate evidence is a failure. Pre-log starts recheck the previous checkpoint and cannot prove the state of the game at those instants. The generated cases need no live account.

**Recheck interrupted selections and deletion prompts offline.** From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_controller_recovery_chain.py tests/agent/test_produce.py::test_delete_requires_matching_preview_and_immediate_confirmation`. The image checks use saved W5 and W7 files under `$GK_DATA/produce/reviews/` and skip if unavailable. All actions target an in-memory recorder.

**Exam HUD checks.** From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_exam_settle.py tests/agent/test_exam_resume.py`. The replay tests use saved W10 images under `$GK_DATA/produce/reviews/` and skip if missing.

**Replay the Wave 76N shield check.** With the release extension built, run `GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" uv run --project server --no-sync --with pytest pytest -q server/tests/agent/test_road.py server/tests/agent/test_battle_plate_shield.py` from the checkout. The scripted cases need no live game. With the incident archive, run `server/.venv/bin/python tools/agent/exam_hud_profile.py data/road/traces/*-produce-final-1798768397.config.json data/produce/evidence/20270101-010957-初-legend-auto/hud-26{3..7}.jpg` for local OCR. Compare against [the recorded observations](waves/wave-76n.md).

**Replay a bonus-turn exam resume offline.** Preserve the interrupted trace, its `.state.json` and `.config.json` siblings, the campaign run JSON files and the resume evidence before the next play. Copy `$GK_DATA/logs/road-schedule.json` from the matching popup and `$GK_DATA/road/current.json` before another battle overwrites them. With the server environment, master data, OCR models and release extension installed, run from the checkout as in [Wave 76O](waves/wave-76o.md). Substitute the corresponding archived paths for another run.

```sh
export GK_DATA="$PWD/data" GK_PY_SO="$PWD/target/release/libgk_py.so"
server/.venv/bin/python tools/agent/replay_exam_resume.py \
  "$GK_DATA"/produce/evidence/20270101-021716-*/events.jsonl \
  "$GK_DATA"/road/traces/*-produce-final-1798768397.jsonl \
  /tmp/wave76o-schedule.json /tmp/live_paused7.jpg --current /tmp/wave76o-current.json
```

The script reads local OCR and recorded scenes. It uses a temporary copy for controller writes, reconstructs the pile scan from snapshot zones, leaves the status panel unavailable and stops at the first legal search decision. It has no game input transport. For hermetic tests use the Wave 76N pytest command above.

**Offline exam timing.** Deploy `server/gk/agent/exam_observation.py` alongside `road.py`. To profile previously saved W10 hands locally from the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 nice -n 19 server/.venv/bin/python tools/agent/exam_hud_profile.py data/road/traces/*-produce-midterm-1797087333.config.json data/produce/reviews/20261212-reopen-w10{prep,schedule,t2,t4dial,t7,current}.jpg`. Substitute the matching trace configuration and frames when using another archive. The script forces local recognition, ignores the running OCR helper and never opens the game. Use the call counts for comparison across hosts because the local model's wall time depends on CPU allocation. For the regression suite run `cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_exam_settle.py tests/agent/test_exam_resume.py tests/agent/test_speed.py tests/agent/test_live_loop.py`.

**Midterm drink audit.** From the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_midterm_drink.py`. This is an offline replay with the existing release extension. It needs `data/road/traces/*-produce-midterm-1797087333.jsonl` and its opening config, `data/produce/runs/20261212-152259-*Agitato*.json`, master and compiled rules, and `data/models/q_v2.npz` (SHA-256 `f3e04206618bc4d8c359dacaaa7ed3660842c5ac4c05c724bb632c2d59018fb2`). The script verifies the reconstructed state against the saved pre-play fields, equal turn trajectories and sample counts. It reports paired midterm utility differences and the held drink’s marginal value at finals, before and after replacement. The reserve calculation uses seeds 5000, 16000 and 27000 with 32 deals each. Each batch samples 64 future reward combinations. See [decision policy](decision-policy.md#midterm-drink-carry-and-race-ties).

For lesson legality and status replay, use `cd server && uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_sleepy_replay.py tests/agent/test_w7_recovery.py tests/exam/test_traces.py`. The optional saved checks need the W7 and W10 snapshots and traces ending in `1797084408` and `1797087333`, plus `data/produce/reviews/20261212-reopen-w7t7.{jpg,json}`. The drink audit now reports both the historical zero 好調 control and the corrected 33-turn replay.

**Verified exam inventory reuse.** Deploy `server/gk/agent/exam_checkpoint.py`, `produce.py`, `road.py`, `exam_resume.py` and `server/gk/exam/traces.py` together. No new option is needed. Keep the original `$GK_DATA/road/current.json`, matching trace JSONL, its adjacent opening `.config.json` file and the linked campaign run snapshots. Offline from `server/` run `GK_DATA="$PWD/../data" uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_exam_checkpoint.py tests/agent/test_road_resume.py tests/exam/test_traces.py tests/agent/test_exam_settle.py`. The archived controls require the December 12 midterm trace, run snapshots, W10 images and drink references. The actions log states whether the scan was skipped or refreshed.

**Post-midterm Legend verification.** Deploy `server/gk/agent/legend_reward.py`, `campaign_state.py` and `produce.py` together. From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_legend_reward.py tests/agent/test_campaign_state.py tests/agent/test_resume_lesson.py tests/agent/test_w7_recovery.py`. The archive check requires the 160414 segment and its linked sources. From the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 nice -n 19 server/.venv/bin/python tools/exam/archive/agitato/agitato_midterm_items.py --legend` for the 128-deal holdout on the actual 160120 checkpoint. Omit `--legend` for the three-item sensitivity, using 155535, the archived item picker, earlier Agitato final and current master data. These are offline evaluations with the installed Rust extension.

For post-midterm and delayed lesson recovery checks, run `cd server && uv run --no-project --with pytest -- python -m pytest -q tests/agent/test_postmidterm_receipts.py tests/agent/test_preview_score.py tests/agent/test_pile_modes.py`. These offline checks use recorded scenes under `server/tests/agent/fixtures/postmidterm/` and the local release extension. They never send game inputs.

**Produce inventory diagnostics.** Deploy `server/gk/agent/road.py` with `pile_scan.py`. From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_inventory_reentry.py tests/agent/test_pile_modes.py tests/agent/test_pile_scan.py tests/agent/test_exam_settle.py tests/agent/test_speed.py`. Archived grid tests use the W12 turn 3 HUD, W12 inventory grid and a W7 list capture in `$GK_DATA/produce/reviews/`. On an unresolved inventory layout, inspect `$GK_DATA/road/observations/inventory-<timestamp-ns>.json` and the matching `inventory verification failed` journal entry. These are diagnostic records only. Never send their positions as game inputs.

**Preview regression matrix.** From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_preview_matrix.py tests/agent/test_preview_score.py tests/agent/test_exam_resume.py`. Archive cases load W10 and W12 image/scene pairs from `$GK_DATA/produce/reviews/`. They use recorded pixels and an in-memory action target for all three modes, with no game connection.

**Shop target continuity.** Deploy `server/gk/agent/shop_target.py` with `produce.py`. From `server/` run `GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_shop_target.py tests/agent/test_shop_resume.py tests/agent/test_controller_recovery_chain.py`. From the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 nice -n 19 server/.venv/bin/python tools/exam/archive/agitato/agitato_w13_delete.py` to replay the 162741 checkpoint with its recorded deck and two conditional future decks.

**Shop forecast build.** Build the shared Rust module `crates/gk-produce/src/shop_forecast.rs` with `cargo build --release -p gk-py` from the repository root and use the ordinary extension installation procedure. Run `cargo test -p gk-produce --test shop_forecast` against the staged master data. See the decision policy for the conditional comparison.

**Shop execution and final transitions.** With the combined extension in place, run `cd server && GK_DATA="$PWD/../data" GK_RUST_WORKERS=1 uv run --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_shop_target.py tests/agent/test_shop_journey.py tests/agent/test_controller_recovery_chain.py tests/agent/test_produce_sequences.py tests/agent/test_final_retry.py`. The optional released-extension check uses the saved 162741 run and controlled test offers. `server/.venv/bin/python tools/agent/produce_sequences.py --case final-repeat` from the repo root must report a hold after one Next. This harness never contacts the game.

## Event preview checks

Update the controller and Rust extension together. An older binding without `produce_event_decision` withholds event choices. The normal master extraction now preserves the separately granted card ID. The current pin's older extracts are supported. From the root run the following offline checks with the installed master and Python environment.

```sh
PYO3_PYTHON="$PWD/server/.venv/bin/python" nice -n 19 cargo build --locked -j 1 -p gk-py
nice -n 19 cargo test --locked -j 1 -p gk-produce --test produce_tests --test screen_tests event -- --test-threads=1
cd server
GK_PY_SO="$PWD/../target/debug/libgk_py.so" GK_DATA="$PWD/../data" nice -n 19 uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_event_review.py tests/agent/test_produce.py tests/exam/test_produce_master.py -k event
```

To reproduce the [W15 inference](display.md#week-15-class-dialogue) from the repo root run `nice -n 19 server/.venv/bin/python tools/exam/archive/agitato/agitato_class.py`. It uses `data/master/cards.json` and the archived `data/produce/runs/20261212-{164107,092213}-*Agitato*.json` snapshots. It fetches four pinned YAML tables into memory. For offline use, pass `--raw-dir DIR` with ProduceStory, ProduceStoryGroup, ProduceStepEventDetail and ProduceStepEventSuggestion as individual .yaml files from that pin. Keep these files outside Git. The test replay uses reconstructed previews. The original history check skips if the archive is absent.

**Repeatable reward evidence.** From the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1 nice -n 19 server/.venv/bin/python tools/exam/archive/agitato/agitato_w17_receipt.py`. The control needs the 170708 run and its linked history, the W16 1797094067 lesson opening, the release extension with the archived final-visit policy and the same rules, master and model. The 32-deal candidate budget is from the original action launch. Both plans are assessed over 64 final deals. Use `--candidate-deals 64` only for a separate sensitivity. Run `cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_legend_reward.py tests/agent/test_campaign_state.py tests/agent/test_postmidterm_receipts.py` for the linked receipt and upgrade badge regressions.

**W17 single-copy check.** From the repository root run `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 GK_RUST_WORKERS=1 RAYON_NUM_THREADS=1 nice -n 16 server/.venv/bin/python tools/exam/archive/agitato/agitato_w17_variants.py` with the 171938 Agitato run, master customization catalog, q_v2 and a release extension. It enumerates one copy’s variants and leave-unchanged baseline. Counts are in menu order (集中+, 好調+, パラメータ追加), followed by P cost, mean final points, gain over no change, paired standard error and win fraction. The two batches use distinct seeds, 5000 and 12397000. The [comparison](../about/produce-deck-review.md#week-17-customization-sensitivity) is an offline sensitivity only.

### Week 17 two-card training replay

Run from the repository root with the same data as the [single-copy check](../about/produce-deck-review.md#week-17-customization-sensitivity). The archive must include `produce/runs/20261212-171938-*Agitato*.json`, `master/customs.json`, the usual Legend master extract and `models/q_v2.npz`. The exporter uses the existing server virtual environment and installed Rust extension for the compiled stage. The separate Rust binary reads that stage and the checked-in exam rules. No services or game input are needed.

```bash
export GK_DATA="${GK_DATA:-$PWD/data}" CARGO_BUILD_JOBS=1
export CARGO_TARGET_DIR="$(mktemp -d)" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 GK_RUST_WORKERS=1 RAYON_NUM_THREADS=1
nice -n 15 cargo test -p gk-produce --lib sim::training::tests -- --test-threads=1
nice -n 15 cargo build -p gk-produce --release --bin training_replay
training_replay="$CARGO_TARGET_DIR/release/training_replay"
nice -n 15 server/.venv/bin/python tools/exam/training_visit.py --seed 5000 --deals 32 |
  nice -n 15 "$training_replay" > "$CARGO_TARGET_DIR/screen.json"
```

Use `--single` to restrict each copy to one new edit or `--focus 12` for the other copy. The default uses index 11 and models all extracted forward prices as available. Each scenario depends on its assumed menu availability. Output fields and support limits are in [architecture](architecture.md#copy-specific-training-comparison). To compare specific plans on new deals, pass `--screen "$CARGO_TARGET_DIR/screen.json" --rows` followed by their zero-based ranks, reference first, and a new seed range. The exporter rejects overlapping seeds. Inspect the edits at each rank before reusing ranks from a different run.

The archived screen at seed 5000 ranked 791 cases. Reproduce the two follow-up batches with the same shell variables. Row 227 is パラメータ追加 plus 静かな意志+ 好調 once. Row 7 holds the same first choice and adds 好調 twice on 静かな意志+. The second comparison changes the reference to isolate the benefit of buying more on the first card.

```bash
nice -n 15 server/.venv/bin/python tools/exam/training_visit.py --seed 12397000 --deals 128 \
  --screen "$CARGO_TARGET_DIR/screen.json" --rows 227 0 1 2 7 16 19 37 67 109 217 266 429 510 547 637 |
  nice -n 15 "$training_replay" > "$CARGO_TARGET_DIR/paired.json"
nice -n 15 server/.venv/bin/python tools/exam/training_visit.py --seed 41015000 --deals 256 \
  --screen "$CARGO_TARGET_DIR/screen.json" --rows 7 0 1 2 19 74 109 217 227 266 429 547 |
  nice -n 15 "$training_replay" > "$CARGO_TARGET_DIR/reserve.json"
```

### Replay an interrupted training purchase

From the root, use the release extension built for these sources and run

```sh
(cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_training_menu.py tests/agent/test_training_debit.py tests/agent/test_shop_journey.py)
```

The debit tests use the normalized Rust fixture at `crates/gk-produce/tests/fixtures/training-debit.json`. The original unmodified image check additionally reads local `data/produce/reviews/20261212-w17debit.{json,jpg}` when available. Before continuing a real interrupted visit, verify the idle queue, no human input, the same open training review and the most recent stopped campaign ID. Use `produce-play` with `resume_campaign` set to that exact ID and the existing idol and preset. Check in dry run first. A changed title, cost, campaign, interrupted receipt chain or missing proof requires fresh diagnosis. Do not substitute a generic confirm command or reuse an older segment after a debit.

### Check the settled 200 P training menu

With the same shell and binary as the [two-card replay](#week-17-two-card-training-replay), run the following from the repository root. The first command reconstructs the recorded `20261212-w17post.jpg` picker from the earlier unchanged stage, with a single confirmed score addition. Only that copy is eligible. Use `--single` to restrict the replay to immediate choices. The guard tests use the original 70 P receipt, the captured 200 → 160 P confirmation in `crates/gk-produce/tests/fixtures/training-plus.json`, and synthetic further levels. Run `cargo test --offline -p gk-produce --test guard_tests training` to check the receipts. These tests never contact the game.

```bash
nice -n 15 server/.venv/bin/python tools/exam/training_visit.py --after-add --seed 45713000 --deals 256 |
  nice -n 15 "$training_replay" > "$CARGO_TARGET_DIR/after-add.json"
nice -n 15 cargo test -p gk-produce --test guard_tests -- --test-threads=1
```

### Verify repeated training levels

Use the same release and Python replay command as for the first debit above. Include `tests/agent/test_training_grid.py` and `tests/agent/test_training_evidence.py`. The short cumulative receipt fixture is `crates/gk-produce/tests/fixtures/training-plus.json`. Local captures `data/produce/reviews/20261212-w17{after,post,plus}.{jpg,json}` show success, the same-card menu and the proposed next level. A committed execution and a later acknowledgment must agree. If the game was interrupted after acknowledgment, resume only with the latest stopped campaign ID. Do not replay the payment to recover a missing completion popup.

### Check individual training copies

After a coordinated `cargo build --release --offline --locked -j 2 -p gk-py -p gk-produce --lib --bin produce_sim` from the root, verify that the extension exposes `CUSTOM_INSTANCES`. In `server/`, run `GK_RUST_WORKERS=1 uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_training_instances.py tests/agent/test_exam_checkpoint.py tests/agent/test_road_resume.py tests/agent/test_final_retry.py tests/exam/test_traces.py`. Use the matching `data/master/customs.json`. Tests covering the local 174250 archive skip when it is absent. The repeatable fixture covers a mixed pair and a base copy, reversed hand order and rejection of changed levels, unexpected effects, invalid slots or a changed HUD. Keep the action process on its verified Python and Rust versions as a unit.

### Replay a retained final level

Use `crates/gk-produce/tests/fixtures/training-retained.json` and the debit checks above. Local snapshots `data/produce/reviews/20261212-w17third.{jpg,json}` and `20261212-w17thirdreceipt.{jpg,json}` retain the two observed stages. The shared library and the desktop must both support the typed receipt. A controller running the earlier guard must stay paused on this presentation. Never add a synthesized HUD amount to the observed receipt.

For the typed checks, run `cargo test --offline --locked -p gk-produce --test training_receipt --test guard_tests` from the repository root. `crates/gk-produce/tests/fixtures/training-catalog.json` is the three-card subset used when the local catalog is missing. A real run requires the full catalog. Build the extension with `cargo build --release --offline --locked -j 2 -p gk-py --lib` and run `uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_training_guard.py tests/agent/test_training_debit.py tests/agent/test_produce_guard.py` from `server/`. Verify that the release-only cases actually ran. They skip on an older library.

### Replay the Week 16 Kampo choice

Regenerate the pinned extract using `server/.venv/bin/python tools/exam/masterdata.py` before recompiling the rules with `server/.venv/bin/python tools/exam/compile_rules.py`. Older `data/master/cards.json` extracts lack `search_tag`, and OCR-only compilation cannot infer it. Use the checked-in rules when the full extract is unavailable. Run `cargo test --offline --locked -j 1 -p gk-exam --test signature` and rebuild the Rust extension as in the individual copies check. In `server/`, run `uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/exam/test_signature.py tests/exam/test_rules.py tests/exam/test_drinks_lesson.py`.

With the local 164107 campaign snapshot and 1797094067 lesson trace present, run `GK_RUST_WORKERS=1 nice -n 15 server/.venv/bin/python tools/exam/kampo_replay.py --reserves` at the repo root. The first arm uses the installed extension, so preserving the old extension via `GK_PY_SO` reproduces the original error. The second arm uses a private copy of the rules with the single observed tagged name as a control, including in the final carry forecast. The fixed engine should agree with that control. Pass `--blocks 0` and omit `--reserves` for draw counts only. No campaign data or live rules are written.

The zero-cost checks use the observed OCR fixture `crates/gk-produce/tests/fixtures/training-zero.json` and measured digit bounds from the 183019 payment image. Run the typed receipt checks above and verify that `tests/agent/test_training_guard.py::test_zero_cost_requires_measured_current_glyph_and_full_receipt` actually runs on a host with `data/produce/reviews/20261212-w17presence3.{jpg,json}`. Use matched card rules, controller sources and extension. Release builds lacking `TRAINING_ZERO_TILE` must remain paused on that presentation.

### Check zero-turn training receipts

After building the matching release extension, run from the root

```sh
(cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_training_zero.py tests/agent/test_training_guard.py tests/agent/test_training_debit.py tests/agent/test_training_menu.py)
```

The local image cases use `data/produce/reviews/20261212-w17{remaining,presence,presence2,presence3}.jpg` and their paired JSON files. The small digit template comes from the OCR box labeled 0 on the second tile of `presence2`. Read its source box relative to the detected tile and keep its original grayscale pixels. Never infer a missing digit from a requested cost change.

The two-receipt regression in `tests/agent/test_training_instances.py` uses the local 184231 snapshot. It checks the final combined result against the master, including the ordinary twin and unchanged effects on the card with zero cost. The synchronized extension matched the Week 16 exact-name control on all 48 shuffles, 512 continuations per action and all three reserve sample sizes.

### Check the Agitato final entry

Run `server/.venv/bin/python tools/agent/verify_exam_entry.py 20261212-184654 20261212-w18 --cutoffs` from the repository root. The grade option requires `cargo build --offline -p gk-produce --example grade_observation`. Local evidence consists of the linked campaign, previous weekly samples and `data/produce/reviews/20261212-w18opening.{jpg,json}`, `20261212-w18judge.json`, and `20261212-w18hud.json`. The opening JSON supplies timing only. Use `--write-sidecar` to publish only the verified later W18 forecast. Run `uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_exam_entry.py tests/agent/test_weekly_forecasts.py tests/agent/test_final_retry.py` in `server/` to check chronology, conflicts and idempotence.

### Replay delayed exam transitions

Run `cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_exam_resume.py tests/agent/test_inventory_reentry.py tests/agent/test_road_drink_targets.py`. Use the linked W18 final campaign in `resume_exam` only if the exact previous segment is stopped in its matching exam or inventory. If the current run is active, monitor its result without submitting another job.

### Check final coffee timing

For the recorded final, run `GK_RUST_WORKERS=1 server/.venv/bin/python tools/exam/coffee_timing.py` from the root with trace `data/road/traces/*-produce-final-1797101489.jsonl` and its config. This compares two timing choices on 64 identical shuffled piles and reprices the actual card sequence. From `server/`, run `uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_battle_inventory_live.py tests/agent/test_road_drink_targets.py tests/agent/test_drink_recovery.py tests/agent/test_road_resume.py tests/agent/test_road.py`. The real-frame regressions use the saved W18 drink, drink3, drink3new and drinkobs-10554 captures.

### Second Agitato run review

From the repository root run `python tools/exam/archive/agitato/agitato_second_review.py` with the archived data root in `GK_DATA` (default `data`). This offline report uses `produce/runs/20261212-*-初-legend-*Agitato*.json` from 101342 through 184231, excluding the 133938 dry run, and `road/traces/*Agitato*-produce-*` pairs (`.config.json`, `.jsonl`) ending in 1797071374, 1797072730, 1797084408, 1797087333, 1797091626, 1797093340, 1797094067 and 1797101489. These are the two W4 fragments and W7, W10, W12, W14, W16 and the original W18. Keep resumes in timestamp order. Compare with `journalctl --user -u gk-actions --since '@1797070422' -o cat --no-pager` on the recording host. Journal times are JST. Use completed actions and receipts to resolve conflicting proposals.

For the [review](../about/agitato-second-review.md), inspect `produce/reviews/20261212-*.jpg` with suffixes `101537-class`, `110428-shop`, `reopen-w5_delete_modal`, `reopen-w6`, `reopen-w7start`, `reopen-w9start`, `reopen-w10ranking`, `w10reward15`, `w10postitem`, `w12smoothie`, `w13delete`, `w16post`, `w17zeroresult`, `w18opening` `w18t11` and `w18t11b`. Check the W5 offer against `master/cards.json`, the three rewards against `master/items.json` and the schedule, lesson limits, audition difficulty for `i_card-kllj-3-022` and grade thresholds against `master/produce_hajime_legend.json`. A trace's estimated ending score, forecast, historical rival list or running rank cannot substitute for the accepted ranking and grade.

### Replay the second Agitato medal

Use the archive from the second run review, including segments 134007, 135100, 184231 and 190334, `produce/reviews/20261212-reopen-shop_after_cancel.jpg`, and both files for the original final trace ending in 1797101489. From the repository root, with the release extension supporting individual trained copies and q_v2 installed, run the following offline checks. The archived sample needs no game input. Use an unused path for new output.

```sh
cargo build --locked -j 1 -p gk-produce --example grade_observation
server/.venv/bin/python tools/exam/archive/agitato/agitato_medal.py --audit
server/.venv/bin/python tools/exam/archive/agitato/agitato_medal.py --reports tools/exam/archive/agitato/agitato_medal_trials.jsonl
server/.venv/bin/python tools/exam/archive/agitato/agitato_medal.py --reports tools/exam/archive/agitato/agitato_medal_trials.jsonl --observed-field
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 GK_RUST_WORKERS=1 nice -n 19 server/.venv/bin/python tools/exam/archive/agitato/agitato_medal.py --pairs 20 --seed 12911000 --rollouts 128 --seconds 600 --extra 情熱ターン --output /tmp/gk-medal-replay.jsonl
```

The optional `--observed-field` report uses the five opponent scores in the original final trace after the battle ended. It reprices the stored simulations without changing the plays. Check the player’s clipped sixth row in `produce/reviews/20261212-final-evidence-11032-1797104034.jpg` and the last pre-play score in `20261212-w18t12.jpg`.

The [comparison](../about/agitato-medal.md) used a 205-second soft limit for the initial four arms, completing 20 full seeds. An additional `--extend <four-arm.jsonl> --extra 情熱ターン --output <new.jsonl>` run used the same seeds and fields for the fifth arm. The command above generates all five at once. Each JSONL row contains seed, rollout budget, five rival scores and score, place and evaluation per simulated deck. The extra card is an exam-only sensitivity and leaves previous weeks unchanged.

### Replay delayed battle observations

Run `cd server && uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_late_hud.py`. The archived cases require `$GK_DATA/produce/reviews/20261212-<name>.{jpg,json}` for `105104-t5`, `reopen-w10t2`, `reopen-w10t3`, `reopen-w10t4dial`, `w14t2`, `w18t11`, `w18t11b` and `w18t12`, plus `$GK_DATA/road/traces/*Agitato*1797101489.jsonl` and `$GK_DATA/road/traces/*Agitato*1797101489.lift-1797103056695111168.{jpg,json}`. Missing archived files skip their cases. The tests replay actual labels, status anchors, shield and turn glyphs with saved numeric fields and simulated fresh delivery times. For a separate local OCR check use `tools/agent/exam_hud_profile.py` on the 1797101489 config and both T11 frames, and `tools/agent/lesson_hud_check.py` on W4 and W14 using eight turns and target pairs 85/250 and 280/550 respectively. These checks use no running service or game controls.

### Verify resumed final retry evidence

With the W18 source chain including segments 185005, 190334 and 192336 under `$GK_DATA/produce/runs` and the original `*Agitato*1797101489.jsonl` plus `.config.json` in `$GK_DATA/road/traces`, run `cd server && uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_final_retry.py`. The [linked final check](architecture.md#linked-final-retry-after-a-resumed-battle) accepts a recorded T12 view with eleven past turns hidden only when all eleven match the ordered plays. It also checks wrong identities, missing turns, resource conflicts and interrupted chains. Missing archives skip the recording-specific tests. This does not spend a retry.

For clipped failing rankings, add `produce/reviews/20261212-final-evidence-11031-1797104032.{json,jpg}` and `11032-1797104034` with the same path prefix and suffixes. Run the same `test_final_retry.py` command. It tests the ordered scores, last-place upper bound, distinct payment control, fresh Next OCR and suppression of repeated advancement.

### Verify late battle reads

From the repository root run `cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_late_hud.py tests/agent/test_exam_resume.py tests/agent/test_training_instances.py tests/agent/test_final_retry.py`. Local regression evidence uses archived `data/produce/reviews/20261212-w18{t11,t11b,t12,copy,variant}.jpg` plus the paired JSON files. A normal controller runs these checks in process. A fresh campaign must never be used to recover a delayed turn.


To verify the free confirmation and transition branch, include `tests/agent/test_review_resume.py` with `tests/agent/test_final_retry.py`. The local captured confirmation is `data/produce/reviews/20261212-afterretry.json`. Before resuming an interrupted final review through `resume_campaign`, verify the latest stopped ID and the same live review or confirmation. Never remove a claim or submit a new retry to clear an incomplete confirmation. The controller rechecks the campaign, reservation, original battle, observed balance and current screen.

### Check retry inventory reconciliation

Keep the original `*Agitato*1797101489.config.json` and retry `*Agitato*1797104494.config.json` in `$GK_DATA/road/traces`. Run `cd server && uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_retry_variants.py tests/agent/test_final_retry.py tests/agent/test_pile_scan.py`. The retry fixture observed 25 cards on a 26-card tab. The tests check two upgrades, unchanged duplicates, rejection of generated cards and that a missing + never comes from the previous battle alone.

### Recover a day change after the final exam

From the project root, the command `(cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q tests/agent/test_day_reset.py tests/agent/test_card_read_recovery.py tests/agent/test_late_hud.py tests/agent/test_training_instances.py)` replays the control checks. Use `cargo test --locked -p gk-produce --test screen_tests` for result parsing and rebuild the release extension before expecting new Rust behavior in the desktop controller.

When the server interrupts the final result with 日付変更, use the same `produce-play` action with the existing exact idol, preset and `resume_campaign` set to the latest failed final segment. The normal idle and manual-play checks apply. The controller records the trace and prior attempt in `data/produce/reviews/<segment>.rollover.json`. Keep this receipt for any continuation through the title, login bonus and in-progress campaign. Do not use a new Produce, retry or manual game input to clear the interruption. If the latest segment stopped on a completed summary after verified memory generation, the exact `resume_campaign` source can acknowledge the remaining Next button. Stop at Home.

### Validate Agitato slot 20 offline

Use the repository root, Python 3.10+ (standard library), the Rust toolchain and the locked workspace dependencies. Restore `data/master/{produce_hajime_legend,cards,supports,memories,customs}.json`, `data/models/q_v2.npz`, the four compiled rules files in `server/gk/exam/rules/` and the checked-in Agitato fixtures. The runner checks the resolved second formation against the observed HUD. No service, Python extension, live connection or controller is required.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 12 cargo build -j 1 --locked --release --target-dir "$out" -p gk-produce --example agitato_validation --bin produce_sim
runner="$out/release/examples/agitato_validation"
tool=tools/exam/agitato_validation.py
python3 -m unittest discover -s tools/exam -p test_agitato_validation.py
"$runner" Current config
nice -n 12 python3 "$tool" run "$runner" smoke Current "$out/smoke"
nice -n 12 python3 "$tool" run "$runner" baseline Current "$out/baseline"
python3 "$tool" report "$out/baseline" --export "$out/baseline.jsonl"
for arm in Current Cheapest Evaluation Projected; do
  nice -n 12 python3 "$tool" run "$runner" pilot "$arm" "$out/$arm" || break
done
python3 "$tool" report "$out/Current" --compare "$out/Cheapest" --compare "$out/Evaluation" --compare "$out/Projected" --export "$out/pilot.jsonl"
```

The generic `produce_sim` binary also accepts `--rank-by-evaluation` for opt-in W11+ scoring. Use `--legacy-mechanics` only to reproduce historical mechanics. Both options default off. Its `agitato-live` preset is a different lineup. Use the example above for slot 20. For a single replay, give the runner the arm name and a decimal seed instead of `config`. The trial JSON includes every week, exam, final deck rarity count, threshold and solver time.

Use fresh output directories on a filesystem supporting hard links. The default is five outer workers with one solver worker each. Use `--workers N` (1–6) to reduce contention. Each seed has a 30-second process limit. If interrupted, rerun the same command with `--resume` to validate the immutable design and existing complete trials before running missing seeds. The command reports progress every 16 completions and timing for this invocation. A timeout, crash, wrong item or incomplete trace blocks the batch. Never replace a troublesome seed or count a partial batch as validation.

For a candidate passing the [pilot criteria](architecture.md#held-out-agitato-campaigns), run the same two `run` commands for Current and that arm with `confirmation` in place of `pilot`, in fresh directories. Use `report CONTROL --compare CANDIDATE` on those two directories. Keep the executable and inputs unchanged across matched arms. The confirmation schedule is single use. Reserve a new versioned seed schedule before testing subsequent tuned policies.

The recorded confirmation pairs Current with Cheapest. For the separate post-hoc check run `python3 "$tool" run "$runner" exploratory Current "$out/explore-current" --workers 1`, then repeat with `Evaluation` and a fresh `"$out/explore-evaluation"` folder. Compare them with `python3 "$tool" report "$out/explore-current" --compare "$out/explore-evaluation"`. This exploratory check does not qualify an arm for promotion.

For the [recorded results](../about/agitato-validation.md), the compact evidence needs Python alone. Run `python3 tools/exam/agitato_validation.py replay tools/exam/agitato_validation_baseline.jsonl` and repeat with `agitato_validation_pilot.jsonl`, `agitato_validation_confirmation.jsonl` or `agitato_validation_exploratory.jsonl`. Run `python3 tools/exam/archive/agitato/agitato_validation_chart.py "$out/baseline.html"` to create a T3 chart of the 512 baseline outcomes against the targets. Use `--confirmation` with a fresh output path to include the second set of 512 pairs. Check the stored configuration and input digests before attributing differences to a policy change. Rebuilding the executable can change its digest.

### Offline first shop pilot

Use the repository root, the same master data, compiled rules, q_v2 model and recorded Agitato formation as the matched reroll study. Also supply the 20261212-085909 Agitato run JSON with the three verified grant receipts under `$GK_DATA/produce/runs`. The setup helper reads those receipts and the earlier formation segments. It needs only Python 3.10+ and the standard library. Build the example and tests in an isolated target directory. No extension install or service is needed.

```sh
export GK_DATA="$PWD/data"
out=$(mktemp -d)
nice -n 12 cargo test --release --locked -j 1 --target-dir "$out" -p gk-produce --lib -- --test-threads=1
nice -n 12 cargo build --release --locked -j 1 --target-dir "$out" -p gk-produce --example agitato_pair
python3 tools/exam/archive/agitato/agitato_early_shop.py --setup > "$out/setup.json"
nice -n 12 "$out/release/examples/agitato_pair" 13164000 --early-shops 4 < "$out/setup.json" > "$out/first.jsonl"
nice -n 12 "$out/release/examples/agitato_pair" 13165000 --early-shops 4 < "$out/setup.json" > "$out/holdout.jsonl"
python3 tools/exam/archive/agitato/agitato_early_shop.py "$out/holdout.jsonl"
python3 tools/exam/archive/agitato/agitato_early_shop.py "$out/first.jsonl" "$out/holdout.jsonl"
python3 tools/exam/archive/agitato/agitato_early_shop.py --compact "$out/first.jsonl" "$out/holdout.jsonl" > "$out/compact.jsonl"
python3 tools/exam/archive/agitato/agitato_early_shop.py tools/exam/archive/agitato/agitato_early_shop_trials.jsonl
```

Each process uses one simulation worker. Keep the starting seed and four-start batch boundaries for exact reproduction. The example rotates the three compatible items by seed and withholds the removal reward on every fourth start in each batch. The full JSONL check verifies common initial evidence, opponent draws before Challenge scaling, item scenarios, purchase receipts and identical runs when plans coincide. Compact rows retain the measured outcomes and timings for [the report](../about/agitato-medal.md#early-shop-pilot). The pilot used optimized battle and rules libraries with unoptimized simulator code and up to two simultaneous single-worker batches on a shared host. Release times will differ.

### Replay the retry through its next action

From `server/`, run `uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_exam_recovery_journey.py tests/agent/test_card_read_recovery.py tests/agent/test_training_instances.py tests/agent/test_late_hud.py tests/agent/test_road_resume.py tests/agent/test_exam_checkpoint.py tests/agent/test_preview_matrix.py tests/agent/test_road.py::test_play_battle_wrong_lift_updates_verified_slot_and_researches`. The retry sequence needs the `1797104494` final trace and configuration plus the local `retrytail` JPEG and JSON pairs numbered 11369–11371, 11383, 11407 and 11409–11412. The 195427 test recreates the missing first dismissal anchor between the archived hand and the held preview, then verifies the subsequent play. Treat a skipped recording as missing evidence. The test writes only to pytest's temporary folder and uses a simulated transport.

### Replay the archived Agitato ending offline

From the project root, with the release extension and original local campaign archive, run

```sh
(cd server && GK_DATA="$PWD/../data" uv run --with pytest -- python -m pytest -q -rs tests/agent/test_post_exam_run.py)
```

The checks need both final traces under `data/road/traces`, the linked segments in `data/produce/runs` and the original `20261212-*` review images, OCR and rollover receipt. Missing local captures cannot be counted as a passing replay. The test uses a temporary ledger and an inert driver. It performs no network requests, game actions, service changes or writes to the original campaign. The first decision uses its archived forecast. The battle itself is an explicit gap before the post-battle replay.

### Replay the W9 training confirmation

From `server/` with the typed release extension loaded, run `uv run --no-sync --with pytest python -m pytest -q tests/agent/test_training_debit.py::test_opening_panel_wait_requires_matching_pending_review tests/agent/test_produce_guard.py::test_training_opening_wait_then_two_verified_receipts`. The tests use `server/tests/agent/fixtures/training_review.json` for the selected card's master entry, action history and three recorded OCR views. They use temporary data directories, stub tile pixels and ranking for the settled reads, and run the real payment guard. No live service or saved account is needed.

### Replay W17 training through final entry

From `server/` run `uv run --no-sync --with pytest -- python -m pytest -q tests/agent/test_training_journey.py tests/agent/test_training_debit.py tests/agent/test_training_guard.py tests/agent/test_produce.py::test_tokubetsu_shido_end_to_end_customizes_records_and_exits`. Use a release extension with the training and zero-cost glyph guards, the master customization table and the recorded 20261212 Agitato runs listed in `server/tests/agent/fixtures/training_journey.json`. The paired `$GK_DATA/produce/reviews/20261212-w17<name>.json` and `.jpg` inputs have suffixes `custom`, `picker`, `selected`, `debit`, `after`, `post`, `plus`, `third`, `thirdreceipt`, `remaining`, `presence`, `presence2`, `presence3` and `zeroresult`. Add `20261212-w18hud` in the same directory. Missing archives skip the sequence. No game or controller service is needed.

The test replays recorded ranking estimates against the 26-card checkpoint. It runs the controller, actual charge checks and guarded taps on a fake transport, replacing battle execution at the final handoff. The fixture lists reconstructed transitions. These include the opening and exhausted grids, intermediate picker states, three completion overlays and removal of the last transient fee. All four payment views use their own original captures. Their fresh rereads are simulated copies with distinct timestamps. The test verifies the action sequence and receipts, not camera reliability or which choice a new search would make.

### Compare post-midterm evaluation ranking

Use the December 12 UTC Agitato summaries in `$GK_DATA/produce/runs` for 162346, 162741, 163243, 164107, 170708 and 171938. Supply the Legend master, compiled rules, server environment and `$GK_DATA/models/q_v2.npz` (SHA-256 `f3e04206618bc4d8c359dacaaa7ed3660842c5ac4c05c724bb632c2d59018fb2`). From the repository root use an isolated build.

```bash
export GK_DATA="$PWD/data" CARGO_TARGET_DIR="$HOME/.cache/gk-eval-pick-target"
export GK_PY_SO="$CARGO_TARGET_DIR/release/libgk_py.so" GK_RUST_WORKERS=1 RAYON_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
cargo build --locked --release -j1 -p gk-py
cargo test --locked -j1 -p gk-produce --lib pick::forecast -- --test-threads=1
(cd server && uv run --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_produce_forecast.py)
nice -n 15 server/.venv/bin/python tools/exam/archive/agitato/agitato_grade_picks.py
```

The [offline comparison](../tools/exam/archive/agitato/agitato_grade_picks.py) uses the W13 logged shortlists and quoted prices, W15 and W16 offer decks and the W17 first training menu. W15–16 reconstruct drinks from earlier rewards and use pre-choice HUD stats even if stale. W16 counts the W15 confirmation once. Each menu gets 16 paired 32-deal choices and 32 fresh deals per pair, seeded from 41300000 plus 10000 per menu, 100 per block and 50 for the holdout. Report the average change in evaluation across blocks with a two-sided 95% Student interval. This tests simulation choices on fresh draws within five recorded menus. It cannot estimate campaign improvement.

### Check the observed shop budget

Run `server/.venv/bin/python tools/exam/archive/agitato/agitato_shop_budget.py` to compare the receipts in segments 134007, 162741, 163243, 171938 and 184231. The default is arithmetic only. Add `--forecast` to repeat the previously measured 32-deal, one-worker conditional Week 13 shelf comparison using the release extension. It combines observed prices across visits within that shop and assumes the later offer and rewards remain available. It does not infer their probabilities or change the live policy.

### Smoke test paired card rewards

Use the [owned formation inputs](#compare-owned-agitato-formations), including the dated inventory, q_v2 and extracted Legend data. From the repository root, with Python 3.10+ and Rust, run the following offline.

```sh
export GK_DATA="$PWD/data" CARGO_TARGET_DIR="$(mktemp -d)" CARGO_BUILD_JOBS=2
cargo test --locked --release -p gk-produce --lib deck_ -- --test-threads=1
cargo build --locked --release -p gk-produce --example agitato_formations
python3 tools/exam/archive/agitato/agitato_deck_smoke.py "$CARGO_TARGET_DIR/release/examples/agitato_formations"
```

The smoke test runs the first two archived Dance seeds and two fresh seeds in a separate sampling range. It prints four JSON lines, each with a new Control and Deck result from the same binary. It checks the configurations, matching first six weeks, rivals, grant, redraw budget, active planner and zero failures. The Deck arm enables only `plan_deck`. Check the [decision policy](decision-policy.md#paired-card-rewards) before interpreting this small sample. The game and services can stay closed.

### Project future decks offline

From the root, use the Legend master files, supports, memories, customization data, compiled rules and q_v2 model described above. The [second formation](../crates/gk-produce/fixtures/agitato/second.json) must contain seven opening cards before the memory grant and no preloaded 眠気. The example rejects legacy mechanics. It needs no running service. Python 3.10+ with the standard library is enough for the reporting tool.

```sh
export GK_DATA="$PWD/data" CARGO_BUILD_JOBS=2 RAYON_NUM_THREADS=1
out=$(mktemp -d)
export CARGO_TARGET_DIR="$out"
cargo build --locked --release -p gk-produce --example future_deck
cargo test --locked --release -p gk-produce --test future_deck --test shop_forecast -- --test-threads=1
cargo test --locked --release -p gk-produce --lib sim::early_shop -- --test-threads=1
exe="$out/release/examples/future_deck"
fixtures=crates/gk-produce/fixtures/agitato
"$exe" snapshot 8 < "$fixtures/future_w5.json" > "$out/w5"
python3 tools/exam/archive/agitato/agitato_future_deck.py --one-sleepy < "$fixtures/future_w5.json" | "$exe" snapshot 8 > "$out/one"
"$exe" snapshot 32 < "$fixtures/future_w13.json" > "$out/w13"
"$exe" snapshot 128 < "$fixtures/future_w17.json" > "$out/w17"
python3 tools/exam/archive/agitato/agitato_future_deck.py --without-item < "$fixtures/future_w17.json" | "$exe" snapshot 128 > "$out/none"
python3 tools/exam/archive/agitato/agitato_future_deck.py --estimates "$out/w5" "$out/one" "$out/w13" "$out/w17" "$out/none"
nice -n 12 "$exe" projected 13177000 4 > "$out/projected" &
projected_pid=$!
nice -n 12 "$exe" controls 13177000 4 > "$out/controls"
wait "$projected_pid"
python3 tools/exam/archive/agitato/agitato_future_deck.py --pair "$out/controls" "$out/projected" > "$out/paired.jsonl"
python3 tools/exam/archive/agitato/agitato_future_deck.py "$out/paired.jsonl"
python3 tools/exam/archive/agitato/agitato_future_deck.py tools/exam/archive/agitato/agitato_future_deck_trials.jsonl
```

To regenerate the three small decision snapshots, use `python3 tools/exam/archive/agitato/agitato_future_deck.py --snapshot 5`, substituting 13 or 17 as needed. This requires the 20261212 UTC Agitato run JSONs for 134007, 162741 and 171938 in `$GK_DATA/produce/runs`. Check semantic JSON equality against the fixtures. W5 takes the logged service targets and purchase from step 1. The one-copy sensitivity drops the two extra 眠気 that first appear in the resumed W4 battle read. W13 uses step 4's card label and step 8's two service targets after the drink purchase, assuming the same card is still available. The later upgraded receipt is excluded. W17 pairs the saved deck with a hypothetical extra card for a boundary check. No W17 shelf was observed. Reproduction limits and results are in the [medal review](../about/agitato-medal.md#projected-deck-pilot).

### Measure the battle read changes

Run `OPENBLAS_NUM_THREADS=1 server/.venv/bin/python tools/agent/battle_speed.py` at the repository root. The offline benchmark schedules stored remote responses from `data/produce/reviews/20261212-final-tail-11337-*.json` through sequence 11348 using their recorded durations and the X11 wheel delays. At normal speed it compares one and two in-flight page reads and checks identical consumed pages and wheel count. The last result may end the pass before the end of the available tape. No OCR server or game is contacted. To recover the Week 12 and aggregate timing windows, save `journalctl --user -u gk-actions --since '2026-12-12 19:13:42' --until '2026-12-13 05:13:00' -o cat --no-pager` on the JST host to a file and supply its path with `--journal`.

From `server/` run `OPENBLAS_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 GK_RUST_WORKERS=1 uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_battle_speed.py tests/agent/test_timeout_journey.py tests/agent/test_speed.py tests/agent/test_road.py tests/agent/test_exam_settle.py tests/agent/test_late_hud.py tests/agent/test_w7_recovery.py tests/agent/test_inventory_reentry.py tests/agent/test_exam_checkpoint.py tests/agent/test_exam_recovery_journey.py tests/agent/test_road_resume.py tests/agent/test_pile_scan.py tests/agent/test_lesson_hud.py`. Keep the local campaign archive. This includes segment 160414, the W12 grid and turn-three captures, lesson traces 1797072730, 1797091626 and 1797093340, midterm 1797087333 and final 1797101489 with matching configs. A skipped recording supplies no evidence.

### Verify direct HUD recording offline

From the repository root, `OPENBLAS_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 server/.venv/bin/python tools/agent/battle_speed.py --evidence` times the caller under the default enabled recording settings using `data/produce/reviews/20261212-105104-t5.jpg`. Only the archived image and inert sample hand are used. The recorder writes 12 images inside a private temporary directory and drains its encoder outside each timed interval. The directory is deleted automatically.

From `server/` run `uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q -rs tests/agent/test_battle_evidence.py tests/agent/test_produce_evidence.py`. Include the corresponding Week 4 JSON and the `20261212-reopen-w10t2` JPEG and JSON pair. The tests verify one grab per observation, exact image bytes after source reuse, the image cap, exclusions for nonbattle and sensitive scenes, and linkage only after a successful trace write. Missing local archives yield skips instead of evidence.

### Regenerate the simulator's class and outing menus

The Rust build embeds the ordered suggestion IDs in `crates/gk-produce/fixtures/event_menus.json`. Normal builds use the checked-in file. To reproduce it at the current master pin, run these commands in the repository root with the usual `GK_DATA` and Python environment.

```sh
server/.venv/bin/python -I tools/exam/masterdata.py --keep-yaml
server/.venv/bin/python tools/exam/event_menus.py --check
cargo test --offline --locked -j 2 -p gk-produce --lib event_menu -- --test-threads=1
```

The checker reads `ProduceStepEventDetail.yaml` and `ProduceStepEventSuggestion.yaml` from the retained master YAML directory. An explicit `--yaml DIR` may point to those two files from the same pin. After a reviewed pin update, omit `--check` to regenerate, review new IDs and effect types, rerun the checks and rebuild. Keep the raw YAML local. The current pin yields 15 groups, 120 distinct menus and 132 referenced effects. The Rust cases require the Legend and card master extracts. They also check the original W11 evidence if the private 091931 archive is present.

### Compare weekly activities offline

From the project root, use the [second Agitato formation inputs](../about/agitato-validation.md), `data/master/`, `server/gk/exam/rules/`, `data/models/q_v2.npz` and the pinned event menu fixture. Use `GK_DATA` to override the data root. To check the saved [W11 comparison](../about/agitato-activities.md) without a new simulation run `python tools/exam/archive/agitato/agitato_activity_report.py`. The commands below build the Python extension, simulator and optional comparator together and regenerate the two independent sample blocks.

```sh
PYO3_PYTHON="$PWD/server/.venv/bin/python" cargo build --release --offline --locked -j 4 -p gk-py -p gk-produce --lib --bin produce_sim --example activity_compare
out=$(mktemp -d)
target/release/examples/activity_compare 11 13110000 17031200 12 > "$out/w11-a.json"
target/release/examples/activity_compare 11 13110000 17031300 12 > "$out/w11-b.json"
python tools/exam/archive/agitato/agitato_activity_report.py "$out/w11-a.json" "$out/w11-b.json"
cargo test --offline --locked -j 1 -p gk-produce --lib sim::activity -- --test-threads=1
(cd server && GK_PY_SO="$PWD/../target/release/libgk_py.so" GK_RUST_WORKERS=1 uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_activity_schedule.py tests/agent/test_campaign_replay.py tests/agent/test_selected_schedule.py)
```

Arguments are activity week, simulated campaign seed, independent future seed and number of futures per scenario (at least two). The example uses one worker, two deals per pick, eight lesson rollouts and 128 exam rollouts per decision. Scenarios before the midterm can cost several times more because they cover every compatible removal reward separately. For a small W8 menu smoke test run `target/release/examples/activity_compare 8 13110000 17031400 2`. The Python summary is for reached, three-option W11 checkpoints with the outing as the aligned baseline. It checks matching worlds, unique seeds, unchanged midterm and paired statistics. Intervals are paired mean ±1.96 standard errors. The raw outputs include host-dependent timing.

### Replay battle SKIP detection offline

With the server environment and extension from setup, run the commands below from the repository root in Bash. Keep the original archived evidence directories and their image files together. Each command reads saved observations only. The exclusions remove images sampled for prototype calibration. See [Wave 75H](waves/wave-75h.md) for the labels and counts.

```bash
export GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so"
e="$GK_DATA/produce/evidence"
plate_replay() { uv run --project server --no-sync python tools/agent/replay_skip_plate.py "$@"; }
plate_replay "$e"/20261219-213714-*
plate_replay "$e"/20261225-153654-* --exclude hud-{003,018,019,110} scene-{018,051,127,182,345}
plate_replay "$e"/20261225-173829-* --exclude hud-{086,096,111,129} scene-{031,3681,3701,3703,3723}
plate_replay "$e"/20261229-115118-* --exclude hud-{003,013,070,177} scene-{003,114,117,135,182}
plate_replay "$e"/20261229-123354-* --exclude hud-{016,046,137,140} scene-{001,007,021,025,3705}
```

### Measure Produce controller latency offline

For completed campaigns, run `python3 tools/run_timings.py --runs-dir "$GK_DATA/produce/runs" --since 20261230-143608` from the repository root. The cutoff selects final run IDs and includes their earlier segments. The summary splits Wait by transition and Scene by wait action or screen. Add `--json` for each campaign’s `wait_detail_s`, `scene_detail_s` and `dialogue_waits_s`. The last list records consecutive wait intervals following each planned dialogue skip, including zero when none follow. It ends at another planned tap, a non-wait decision or the segment boundary. Its sum is already included in Wait. These intervals include observation time. The logs cannot isolate tap settle or card lift verification.

Run from the root on the original host or provide the equivalent archived `journalctl -o cat` files from the same local timezone. Use the complete first campaign snapshots, the Agitato battle traces ending in 1797064890, 1797066028 and 1797067443, and the sparse campaign, timeout and inventory captures under `$GK_DATA`. The journal commands only export existing records. Keep them private.

```sh
export GK_DATA="$PWD/data" OPENBLAS_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 GK_RUST_WORKERS=1
journalctl --user -u gk-actions --since '2026-12-12 17:25:00' --until '2026-12-12 18:54:00' -o cat > /tmp/gk-latency-first.log
journalctl --user -u gk-actions --since '2026-12-12 19:13:41' --until '2026-12-13 05:15:00' -o cat > /tmp/gk-journey-second.log
uv run --offline --project server --no-sync --with pytest --with httpx2 -- python tools/agent/produce_latency.py --journal /tmp/gk-latency-first.log --second-journal /tmp/gk-journey-second.log --route --parser
(cd server && uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_{produce_latency,exam_settle,timeout_journey,late_hud,battle_speed,exam_recovery_journey,road,road_resume,speed}.py)
```

Only `--journal` is required. The separate second journal counts inventory passes, including retries. The `--route` option uses local OCR and inert delivery for the sparse campaign, then five separate timeout replays. The `--parser` option compares each saved inventory page with the frozen matcher in `server/tests/agent/latency_reference.py` and rejects differing entries. An archived timing ledger can be built without the private images by omitting both replay options. [Read the measurements and bounds](../about/produce-timing-review.md#offline-controller-latency-check).

### Check the bounded weekly simulation

Run `cargo test --locked --offline -j 1 -p gk-produce --lib sim::activity -- --test-threads=1` from the repository root with the normal master data. Set `ProduceSimConfig.plan_activities = true` in an offline nonlegacy simulation with `record_trace = true` and the same seed and formation as its control. Use `formation::second`, two deals per picker, eight lesson rollouts, 128 exam rollouts and one inner worker for the second Agitato campaign comparison. Check identical W1–W10 traces, retained midterm score and placement, and the presence of `trace[].activity` only on reached eligible menus. The independent full-budget `activity_compare` example above still accepts earlier activity weeks. No live setting changes.

The [timing probe](../about/agitato-activities.md#timing-check-on-the-second-formation) used the ordinary second formation, distinct from the separate Dance benchmark. `tools/exam/archive/agitato/agitato_activity_timing.jsonl` contains one line per seed with control and planner grades, simulator wall seconds, a shared W1–W10 SHA-256, the simulated midterm and every trial grade by venue. To repeat the workload use `formation::second` with the budgets above and `sim::early_shop::run` with `Policy::Current` and `unavailable=false` for seeds 13110000 through 13110002. Run each seed twice, switching only `plan_activities`. Compare the two trace prefixes as JSON values before hashing the first ten weeks with Python `json.dumps(prefix, sort_keys=True, ensure_ascii=False).encode()`. The measurements used an isolated optimized build while other work was running. Later changes to item handling or costs can affect results. The three seeds are unsuitable for deciding whether to promote the planner.

### Prepare one monitored Agitato campaign

Run from the main checkout, with the game stopped. This workflow has no launch or input command. A separate decision to use AP is required. The durable private plan on this machine is `/home/shedaniel/.t3/projects/gakumas/tmp/agitato-supervised/plan.json`. It contains the absolute path to `tools/exam/agitato_dance_early.json`, target preset 20, 初 Legend, 葛城リーリヤ【Agitato】, センス, 32 deals, one second of search and 3,000 steps. It specifies dry-run mode. Neither the default loadout nor a game preset is modified by preparing it.

1. On a fresh installation create `tmp/` and a new private plan. If the directory already exists use `--check-stage` instead. If sources, compiled library, rules or lineup change, create a new private directory and restage before applying. Have 32 GiB free per segment on the data filesystem, covering 16 GiB for recording plus a 16 GiB reserve. No automatic pruning occurs.

```sh
mkdir -p tmp
server/.venv/bin/python tools/agent/produce_preflight.py --stage tmp/agitato-supervised
```

2. A blocked result listing only Actions and Perception configuration mismatches is expected on an unstaged host. Verify game off, no viewers or human input, no active procedure, empty queue and passing Dance, guard, storage, capture and staged-file checks. After explicit deployment approval, use temporary user unit overrides. These commands assume no existing overrides of the same names. Preserve unrelated files.

```sh
for role in actions perception; do
  dir="$XDG_RUNTIME_DIR/systemd/user/gk-$role.service.d"
  mkdir -p "$dir"
  install -m 600 "tmp/agitato-supervised/gk-$role.conf" "$dir/95-agitato-supervised.conf"
done
systemctl --user daemon-reload
systemctl --user restart gk-perception.service gk-actions.service
```

3. The verification and alert workflow below is read-only. It emits an offline report, then listens for a separately authorized run. The watcher has no input connection to the game. Keep the listener under active supervision, using one listener per run segment. No controller run starts from this command.

```sh
cd /home/shedaniel/.t3/projects/gakumas
server/.venv/bin/python tools/agent/produce_preflight.py --check-stage tmp/agitato-supervised &&
  server/.venv/bin/python tools/agent/watch_produce_stop.py --next --require-full --quiet 120
```

Require `prepared_offline` and an armed listener before any separately authorized setup. Check the actual rental, Challenge items and both boost controls on the setup screen. The user confirmed the gray boxes with white ticks next to both 使う labels mean off. Require two separate matching controls in the exact captured setup image. Gray artwork alone is inconclusive. A missing or active boost state blocks the AP start. Stop for investigation if recording never begins, an action stops, or the watcher reports a quiet period or incomplete recording. Do not submit a second launch or manually clear dialogs. A verified terminal receipt is a limited recording check. Use the replay and unattended-readiness tools separately.

After the monitored campaign or to roll back under the same idle conditions, remove only these two runtime files and restart only these two units.

```sh
for role in actions perception; do
  rm -f "$XDG_RUNTIME_DIR/systemd/user/gk-$role.service.d/95-agitato-supervised.conf"
done
systemctl --user daemon-reload
systemctl --user restart gk-perception.service gk-actions.service
```

Runtime overrides expire when the user manager's runtime directory is discarded. The private plan survives. Revalidate it against current files before reapplying. Run the inert checks with `(cd server && GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_produce_preflight.py tests/agent/test_boost_evidence.py tests/agent/test_watch_produce_stop.py tests/agent/test_full_evidence.py tests/agent/test_slot20.py tests/agent/test_produce_guard.py tests/agent/test_final_visit.py tests/agent/test_final_retry.py)`.

On a monitored fresh launch, Produce waits for two independently observed title or login-bonus controls before advancing. A hidden title prompt is not a tap target. The supervisor must not use the legacy empty-space Home action to get past the title. If Actions alone is patched during supervised recovery, stage its updated fingerprint separately and attest the unchanged Perception invocation against its original snapshot.

### Replay memory preview order

After the existing catalog scrape, the memory shortcut uses `$GK_DATA/zukan/zukan.json` and `$GK_DATA/zukan/icons/card/NNNN.png`. Run from server with `uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_memory_thumbnail.py tests/agent/test_slot20.py`. The archived setup test uses the private December 13 sup-after JPG/JSON pair under data/produce/reviews and optionally the linked 110514 scene-026 image. It skips if the private setup image is absent.

Replay passive rewards from the server directory with `GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_reward_transitions.py -k passive`. Archived cases use the private December 13 segments 113350 and 114313 under data/produce/{evidence,runs} and skip when unavailable. The control checks run without those captures.

Replay the merged W8 deletion panel from the repo root with `(cd server && GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_shop_journey.py tests/agent/test_controller_recovery_chain.py)`. The private December 13 segment 114945 and its evidence log enable the merged-panel test.

Check the equipped orange medal in the live picker without game input using
`(cd server && uv run --offline --no-sync --with pytest -- python -m pytest -q tests/exam/test_produce_pick.py -k medal_rechecks)`.
The synthetic decks isolate 20, 21 and 22 R+ copies. The test compares deletion and upgrade of 視線の基本 and checks the reduced deck after deleting a qualifying card against a no-item control.

Run training guard and recovery checks with `(cd server && GK_DATA="$PWD/../data" uv run --offline --no-sync --with pytest --with httpx2 -- python -m pytest -q tests/agent/test_training*.py)`. Pre-midterm training recovery uses the latest exact resume_campaign and requires the typed training guard extension.
Use the matching release extension for the W9 confirmation variants. Run `cargo test -p gk-produce --test training_receipt` before the training guard suite. The paired private December 13 W9 scenes 120505 and 120658 enable the footnote and currency checks.

### Compare campaign card pool reuse

With the local master extract and compiled rules used by the Produce emulator, run `nice -n 15 cargo test --release -j 1 -p gk-produce --lib sim::battle_pool::tests -- --include-ignored --nocapture` from the repository root. This offline test compares the original rebuild and cached paths, including per-copy training and deck changes. It times 256 opening pool preparations and four pairs of Agitato campaigns (seeds 42–45, one worker, default search budgets, heuristic battle rollouts). The campaign check alternates arm order and compares every serialized result including week and exam traces. Repeat on an idle machine before drawing conclusions about total runtime.

### Check Produce settlement comparisons

With the normal master extract in `data/master` and compiled rules in `server/gk/exam/rules`, run `cargo test --release -p gk-produce --lib sim::terminal::tests -- --nocapture` from the repository root. The fixture uses a synthetic Week 8 shop and a specified possible orange medal. It compares saving, buying and deleting, and checks the saved branch against the ordinary remaining campaign. The master-dependent tests return early without the extract. No game or controller is needed.

Run `nice -n 15 cargo test --release -j 1 -p gk-produce --lib battle_branches_reach_campaign_result -- --nocapture` with the same local master extract to compare all first midterm decision actions in Agitato seed 42. The test compares the ordinary action's full record with unmodified simulation and checks all alternatives reach failure or the final week. Without the extract this fixture skips its checks.

### Isolated controller continuation checks

From the repository root use `cargo build --release --target-dir tmp/terminal-live -p gk-py` and `export GK_DATA="$PWD/data" GK_PY_SO="$PWD/tmp/terminal-live/release/libgk_py.so" PYTHONPATH="$PWD/server"`. The test extension is independent of the normal release. With the archived run logs and inventory installed, `server/.venv/bin/python -P tools/agent/replay_terminal.py` compares holding and the recorded deletion at W8 across 32 seeds. The replay reads the pre-debit checkpoint and never drives the game. The archived origin is mapped to the confirmed formation in `tools/exam/campaign_setups.json`. New runs retain the requested setup JSON at launch. A setup must include the five leveled supports, rental, four memory cards with inventory indices, challenge names, producer level and exact idol. Keeping an unrecorded preset cannot supply this evidence.

For a deliberate version migration only after replay verification, supply `GK_TERMINAL_ORIGIN` equal to the exact campaign origin to the guarded controller for its normal verified resume with the tested extension. Use the latest segment as the ordinary resume ID. Remove the variable after that resume. The version persists across later segments. Missing extension, setup or lineage blocks migration. Run `cd server && uv run --no-project --with pytest -- python -m pytest tests/agent/test_terminal.py` for the glue checks.
The December 13 midterm segment 124035 enables the full-HP warning test in tests/agent/test_drink_recovery.py. Use resume_exam with the exact failed run ID as for any interrupted exam.
For supervised terminal deployment set GK_PY_SO to the absolute path of tmp/terminal-live/release/libgk_py.so during preflight and staging. Only that path selects the alternate Actions fingerprint. Include GK_TERMINAL_ORIGIN with the exact stored origin for the first migration only. Keep the extension path on subsequent resumes and re-stage Actions without the origin.

The W8 replay needs the configured distilled model and the original December 13 archive. The isolated release with SHA256 `bf764bf5d7ef3013d6d5ca5fc0de0eac16f7fafe2cc4bb3106b8433f9cb9963b` took 322.497 seconds on this busy host, including Python startup. Allow for multi-minute comparisons. A `campaign simulation` step in the running action every ten seconds indicates ongoing computation and grants no permission for input. Wait for the fresh post-simulation reading or an explicit stop. Verify with `GK_DATA="$PWD/data" PYTHONPATH="$PWD/server" GK_PY_SO="$PWD/tmp/terminal-live/release/libgk_py.so" server/.venv/bin/python -P tools/agent/replay_terminal.py` from the repository root.
Replay the archived Legend grid with tests/agent/test_legend_reward.py in the training test environment. The December 13 segment 130306 uses its paired 20261213-130306-legend JSON and JPEG under data/produce/reviews.

Venue comparisons run in memory. Old `produce/reviews/venue-*.json` files are ignored. Build a release exposing `guard_check_training` before enabling training. An older build cannot authorize any training debit.

For offline controller verification, set `GK_DATA` to the existing data directory containing the master extracts, reviews and recorded campaigns. The December 13 run starting at 17:20:35 supplies the ordered 550 → 450 P upgrade receipt and selected shelf. Run from the repository root with the server environment installed. A separate checkout can point `GK_PY_SO` and `UV_PROJECT_ENVIRONMENT` at its existing release and environment. Production preflight still requires its configured library path.

```sh
export GK_DATA="${GK_DATA:-$PWD/data}"
export GK_PY_SO="${GK_PY_SO:-$PWD/target/release/libgk_py.so}"
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-$PWD/server/.venv}"
cd server
PYTHONPATH="$PWD" uv run --offline --no-sync --with pytest --with httpx -- python -m pytest -q \
  tests/agent/test_{produce,terminal,shop_journey,final_visit,drink_recovery,reward_transitions,produce_preflight,event_review}.py \
  tests/exam/test_produce_pick.py tests/agent/test_{training,supply,growth,legend}*.py
```

For live battle pile restoration, run `cd server && uv run --no-sync --with pytest pytest tests/agent/test_challenge_battle.py -q` after installing the server environment. This uses synthetic scans and does not touch the game.

### Verify terminal comparisons against Wave 4

Use the saved Wave 4 results from `/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline` or a restored copy. Each JSON needs the original request and setup, master and rules paths, model path and SHA-256, worker count, elapsed and CPU seconds, winner and complete ranked rows. Restore the corresponding inventory beside the master directory. On another machine relocate the three paths in a copy of the JSON. The verifier reads these paths directly. Use the results files without the `_profile` suffix.

From the repository root, with the server Python environment installed, run the following offline.

```bash
export GK_DATA=/media/gakumas/data
export UV_PROJECT_ENVIRONMENT=/home/shedaniel/.t3/projects/gakumas/server/.venv
export GK_PY_SO="$PWD/target/release/libgk_py.so"
baseline=/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline
cargo build --release -p gk-py
"$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/bench_terminal.py "$baseline/w17_venue.json" --workers 12
"$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/bench_terminal.py "$baseline/w17_venue.json" --workers 1
"$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/bench_terminal.py "$baseline/w8_shop.json" --workers 12
"$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/bench_terminal.py "$baseline/w17_shop.json" --workers 12
cargo test -p gk-produce
```

The [verifier](../tools/exam/bench_terminal.py) defaults to the saved worker count and `--effort lossless`. In lossless mode it checks the model digest and fails on any changed winner, rank order, pass count or individual integer grade. Pass `--effort {high,balanced,semifast,fast,turbofast}` to benchmark toggleable approximate speed tiers and report both wall/CPU speedups and exact true lossless EV regret (`baseline_best_mean - tier_pick_true_mean`, in Wave 4 評価値 points) alongside `stage1_survivors`, `seeds_evaluated`, and `exam_rollouts_used`. Pass `--race-choices` to measure lossless paired sequential racing or `--value-model <path>` to attach `produce_value.json` control-variate diagnostics without changing raw grades. The timed interval covers request serialization and the extension call. Wall and process CPU ratios use the saved timings, even for the single-worker run. Compare speed at matched worker counts and account for host load and profiling overhead in the originals.

Runtime environment toggles (code defaults are `lossless`/`0` when unset; live production runs set `GK_TERMINAL_EFFORT=semifast`, with W10 `legend_pick`, W17 `consult`, and W17 `final_visit` automatically raising `effort_floor("balanced")`):
- `GK_TERMINAL_EFFORT=lossless|high|balanced|semifast|fast|turbofast` (code default `lossless`, live production default `semifast`): selects `sim::terminal::Request.effort` in `server/gk/agent/terminal.py` (included in session cache keys when non-default; W10 `legend_pick`, W17 `consult`, and W17 `final_visit` raise `effort_floor("balanced")`; multi-choice live comparisons also enable adaptive paired-SE / EVPI deal refinement with W1–W12 caps `24`/`32` & `evpi=120.0` Eval and W13–W17 caps `32`/`48`/`128` & `evpi=50.0` Eval, and `gk-py` persists a process-level 8-entry LRU of `SharedCaches` across `produce_terminal` calls); in `server/gk/agent/road.py`, `semifast` and `balanced` also cap produce battle search at `r=16` (`SEMIFAST_ROLLOUTS`) for lessons, `race:endgame=2` (`EXAM_RACE_SOLVER`, `r=256` `EXAM_ROLLOUTS` on turns `>2` + exact endgame on `rem_turns <= 2`, Wave 48B) for Sense/Anomaly Midterm & Final Exams, and `nested2:worlds=32,rollouts=4,stage1=64,topk=3,endgame=2` (`LOGIC_EXAM_SOLVER`, Wave 47B + Wave 48B) for live Logic (`ロジック`) Midterm & Final Exams (`lossless`/unset stays time-budgeted).
- `GK_DISTILL_POLICY=<path>|none|0`: optional opt-in path to a distilled `.npz`/`.json` rollout model (`none`/`0` or unset uses pure Rust heuristic across all 3 plans via `POLICY[BATTLE-12]` / `POLICY[PICK-03]` as of Wave 72A; no automatic `q_v2.npz` discovery).
- `GK_INTRA_TURN_EXPAND=0|1` (default `0`): enables draw-safe intra-turn root expansion in `server/gk/exam/search.py` for `race` when `intra_turn_expand` is not explicitly overridden in the solver string (`solver="race:intra_turn_expand=1"`).

Example effort-tier benchmark loop (or run the pure-Rust matched suite via `GK_DATA=/media/gakumas/data cargo test --release --offline --locked -p gk-produce --test wave10d_schedule bench_ -- --ignored --nocapture --test-threads=1`):

```bash
export GK_DATA=/media/gakumas/data
export UV_PROJECT_ENVIRONMENT=/home/shedaniel/.t3/projects/gakumas/server/.venv
export GK_PY_SO="$PWD/target/release/libgk_py.so"
baseline=/home/shedaniel/.t3/projects/gakumas/tmp/wave4-baseline
for effort in lossless high balanced semifast fast turbofast; do
  for b in w17_venue.json w8_shop.json w17_shop.json; do
    "$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/bench_terminal.py "$baseline/$b" --workers 12 --effort "$effort"
  done
done
```

Additional offline Wave 7 verification & benchmark commands:

```bash
# Pinned P-core 0 distill.rs AVX2+FMA release microbenchmark (bit-exact vs scalar)
taskset -c 0 env GK_DATA=/media/gakumas/data \
  cargo test --release -p gk-exam --lib microbench_qv2_distill_eval -- --ignored --nocapture

# Matched 32-seed Agitato final evaluation of opt-in 6B intra_turn_expand
GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH=server:tools/exam \
  "$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/eval_intra_turn.py --seeds 32 --workers 2

# W17 550P sequential multi-buy optimization until Save wins
GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH=server \
  "$UV_PROJECT_ENVIRONMENT/bin/python" tools/exam/w17_multibuy.py --workers 12
```

### Fast Rust iteration (`GK_PY_PROFILE=dev-release`)

`tools/exam/build_rust.py --fast` compiles `gk-py` with the Cargo `dev-release` profile (`opt-level=3`, `lto=false`, `codegen-units=16`) into `target/dev-release/libgk_py.so` without overwriting the shipping ThinLTO `target/release/libgk_py.so`. In `server/gk/exam/_rust.py`, loader precedence is `GK_PY_SO` > `GK_PY_PROFILE` (`release` or `dev-release`) > `target/release/`.

To make `gk-actions.service` load `dev-release` builds automatically during rapid iteration, install a user drop-in and restart `gk-actions`:

```bash
mkdir -p ~/.config/systemd/user/gk-actions.service.d
cat <<'EOF' > ~/.config/systemd/user/gk-actions.service.d/20-dev-release.conf
[Service]
Environment=GK_PY_PROFILE=dev-release
EOF
systemctl --user daemon-reload
server/.venv/bin/python tools/exam/build_rust.py --fast
systemctl --user restart gk-actions.service
```

Remove `20-dev-release.conf` (and reload/restart `gk-actions.service`) to return to `target/release/libgk_py.so`.

### Loadout search & `produce-play` for non-Agitato / Logic idols

`GK_SUPERVISED_AGITATO=1` restricts `gk-actions` to the staged Agitato Dance candidate and slot-20 settings. Before running another idol (for example, Logic `好印象` `葛城リーリヤ【白線】`), clear any `95-agitato-supervised.conf` drop-in (or ensure `GK_SUPERVISED_AGITATO` is unset on `gk-actions.service`) and restart `gk-actions`:

```bash
rm -f "$XDG_RUNTIME_DIR/systemd/user/gk-actions.service.d/95-agitato-supervised.conf"
systemctl --user daemon-reload
systemctl --user restart gk-actions.service
```

Run offline loadout search against the scraped inventory (`$GK_DATA/inventory/{supports,memories}.json`) to write the idol's loadout report:

```bash
cargo build --profile dev-release --bin produce_sim -p gk-produce
GK_DATA=/media/gakumas/data ./target/dev-release/produce_sim \
  --search-loadout \
  --idol "葛城リーリヤ【白線】" \
  --out data/produce/loadouts/lilja_hakusen.json
```

After each inventory scan, check the saved formations offline from the repository root. Use the installed Python environment and release extension. This mode creates disposable campaign logs, verifies slot 20 and `terminal.setup_for`, then runs one Rust `produce_terminal` rollout per file. It never contacts a service. An empty `blocked` object and exit code 0 mean each formation passed. Rental availability still needs verification during setup. The separate supervised Dance trial retains its original inventory checksums.

```bash
export GK_DATA=/media/gakumas/data GK_PY_SO="$PWD/target/release/libgk_py.so"
uv run --project server --no-sync python tools/agent/produce_preflight.py --check-loadout \
  "$GK_DATA"/produce/loadout_{hakusen,metamorphose,agitato,kotone_garakuta,kotone_sekaiichi}.json
```

For another team pass its report path instead. Keep `card.id`, `card.name` (including `+`), `card.after_midterm`, `idol_card_id` and `abilities` from the search. A saved `phase` must agree with the drop timing. Back up reports outside the automatic loadout directory before repairing them. Compare the original card, timing, signature and abilities against the current inventory. If a match is missing or ambiguous, regenerate the report or supply the verified missing identity fields and repeat the check. Never remove identity fields to force an index match. The [Wave 76A report](waves/wave-76a.md) lists the five verified formations and the corrections to old scans.

Historical CRN results use the inventory numbers from the original trial.
- `葛城リーリヤ【Agitato】` (`センス`): `/media/gakumas/data/produce/loadout_agitato.json` (Arm C: `#115 シュプレヒコール+`, `#9`, `#10`, `#21`; `19,261` mean, `70% >=SS+`, `44% >=SSS`).
- `葛城リーリヤ【白線】` (`ロジック 好印象`): `/media/gakumas/data/produce/loadout_hakusen.json` (Wave 33A Arm H2: `#35`, `#38`, `#113 オトメゴコロ+`, `#121`; `+559.0 ± 236.9`, `t=+2.36`, `p=0.0223`, `33W–17L`, `98%` Final pass).

Then start `produce-play` (from the web console or API) with `idol="葛城リーリヤ【白線】"` (and the matching loadout/preset, `dry_run=0` once verified); `produce.py` automatically resolves the idol's plan (`ロジック`), specialty (`好印象`), starter deck, and Vo/Da/Vi target weights from `$GK_DATA/master/produce_hajime_legend.json`.

### Public Static Computed Wiki & WASM Optimizer (`site/`)

The 100% static client-side site under `site/` requires no backend services or DMM account:

```bash
cd <repo>/site && pnpm install
npm test                  # unit tests for #box=v1.<payload> codec vs tools/box_v1.py
npm run typecheck         # tsc --noEmit
npm run build             # builds static bundle to site/dist/
npm run dev               # local Vite dev server
```

To populate live CRN wiki datasets and optional WASM optimizer artifacts before `npm run build` (both output directories are gitignored):

```bash
python3 tools/build_computed_wiki.py --quick --out-dir site/public/data
bash site/scripts/build_wasm.sh   # requires wasm-pack or wasm-bindgen-cli + wasm32-unknown-unknown
```

Deploy `site/dist/` directly to any static host (GitHub Pages / Cloudflare Pages). See [docs/public-release.md](public-release.md) §5.2 for details.

### Offline memory farm checks

Use the ordinary masterdata extract and Python environment. From the checkout root set
`GK_DATA` to the extracted data directory. Build and test inside this checkout.

```sh
export GK_DATA=/media/gakumas/data
cargo build --release -p gk-py
export CARGO_PROFILE_TEST_OPT_LEVEL=3 CARGO_PROFILE_TEST_DEBUG=0
CARGO_BUILD_JOBS=3 cargo test -p gk-produce --no-fail-fast
CARGO_BUILD_JOBS=3 cargo test -p gk-produce-ui --test screen_tests
GK_PY_SO="$PWD/target/release/libgk_py.so" PYTHONPATH="$PWD/server" \
  uv run --project server --with pytest python -m pytest -q \
  server/tests/agent/test_farm_mode.py server/tests/agent/test_memory_finish.py server/tests/agent/test_handlers.py
cargo run --profile test -p gk-produce --example farm_bench
python3 tools/check_policy_tags.py
```

The benchmark uses synthetic W17 snapshots, the Rust simulator and the checked-in
card rules. It needs no game, service, account input or saved campaign. See
[the argument schema](architecture.md#memory-farm-mode) before using farm mode.

### Optional memory targets and Kotone replay

For automatic memory comparisons, optionally create
`$GK_DATA/produce/memory_targets.json` as a UTF-8 JSON object. Use exact
catalog spellings and positive whole evaluation points. This example reflects
the Wave 76B account hypotheses for 白線, かなえ and ガラクタロード respectively.

```json
{"星屑センセーション+": 993, "脚光+": 874, "せのびの魔法+": 794}
```

Review ownership first. The controller filters marked Produce cards in
`$GK_DATA/inventory/memories.json` at comparison time. An incomplete scan cannot
exclude unseen copies. Remove acquired entries or refresh the inventory after
a hit. Omit the file for the original scoring. For a dedicated farm run use
`targets` in the existing [farm policy](architecture.md#memory-farm-mode)
instead. Include the trailing `+` to require an upgrade.

Reproduce the [Wave 76B experiment](waves/wave-76b.md) from the repo root with
the same inventory, master extract and saved `produce/loadout_hakusen.json`
and `produce/loadout_kotone_garakuta.json`. The latter must retain its search
report's `candidates.memories` records. Use a fresh output directory.
The tool writes only local simulation reports and seed traces.

```sh
export GK_DATA=/media/gakumas/data
cargo build --release -p gk-produce --bin produce_sim
python3 tools/kotone_loadout.py target/kotone-76b
python3 tools/kotone_loadout.py target/kotone-76b --report-only
```

Reproduce the [Wave 78J `白線` loadout & rental CRN study](waves/wave-78j.md) (reusing `tools/loadout_crn.py`, read-only on `loadout_hakusen.json`, with 16-seed `--resume` checkpoints):

```sh
python3 tools/hakusen_loadout_study.py target/wave-78j --workers 4 --nice 10
python3 tools/hakusen_loadout_study.py target/wave-78j --report-only
```

Reproduce the [Wave 78K multi-idol loadout & rental study](waves/wave-78k.md)
(Stage 1 16-seed screen + Stage 2 64-seed held-out advisor-budget CRN on
`78110000..78110063`, CPU-polite `--workers 4 --nice 10`) without touching live
`produce/loadout_*.json`:

```sh
python3 tools/loadout_crn_study.py target/wave-78k --stage all --workers 4 --nice 10
python3 tools/loadout_crn_study.py target/wave-78k --stage report
```
