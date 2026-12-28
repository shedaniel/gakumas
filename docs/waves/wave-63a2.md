# Wave 63A-2: `Detector` OpenVINO `GPU` Offload & `perception._watch()` Settle/Passive-Read Speedup

1. **Goal**
   Cut `5.0–9.7 min` per produce run with 100% class parity by:
   - Offloading `Detector` (`server/gk/agent/detector.py`) to OpenVINO `GPU` with `CACHE_DIR` and automatic `CPU` fallback.
   - Eliminating redundant post-`perceive` settle stalls in `perception._watch()` when `actions._scene()` already settled locally (`settled_locally=True`, still failing closed on blank frames) and throttling passive background reads during active runs (`ACTIVE_PASSIVE_GRACE = 10.0s`).

2. **Commit SHA**
   - `pending` (branch `t3/wave-63a2-detector-gpu-and-watch`, local commit)

3. **Key Changes**
   - `server/gk/agent/detector.py`:
     - Added `_select_device()` reading `GK_DETECTOR_DEVICE` (defaults to `"GPU"` when `GPU` is in `core.available_devices`, else `"CPU"`).
     - Configured OpenVINO `CACHE_DIR` (`CONFIG.data / "cache" / "openvino"`, created automatically) and switched to `core.compile_model(path, target)` so warm restarts skip model parsing & shader compilation.
     - Added automatic fallback to `"CPU"` on both compile failure and runtime inference failure.
   - `server/gk/agent/perception.py` & `server/gk/agent/actions.py`:
     - `Actions.request_read(settled_locally=...)` sends `settled_locally: True` in `perceive` when `Run._scene()` verified a non-blank settled local frame (via backward-compatible `_call_request_read()` for frame-less/mock test services).
     - `Perception._watch()` reads the first non-blank grab immediately when `settled_locally=True` (skipping stale pre-tap `prev` diff stalls while still waiting out blank/black transition frames up to `FORCE_RESTLESS`), and suppresses passive background grabs/reads for `ACTIVE_PASSIVE_GRACE = 10.0` s after any `perceive` request while resuming automatically when idle for live Web Console updates.
   - `server/tests/agent/test_perception.py`:
     - Added unit tests for `GK_DETECTOR_DEVICE` selection, `CACHE_DIR`, compile/inference CPU fallback, `settled_locally=True` fast read + blank-frame fail-closed guard, passive-read throttling + idle resume, and `Actions.request_read(settled_locally=True)`.
   - `docs/setup.md`, `docs/architecture.md`, `docs/waves/README.md`: documented `GK_DETECTOR_DEVICE`, `data/cache/openvino`, `settled_locally`, and `ACTIVE_PASSIVE_GRACE`.

4. **Verification / CRN Results**
   - Offline parity & timing on saved frames (`/tmp/run21_agitato_w18c_end.jpg`, `/tmp/run21_agitato_w18final_end.jpg`, `/tmp/run22_agitato_end.jpg`, Intel Iris Xe OpenVINO 2026.5.0):
     - Class parity: **`21/21` (100%)**, `mean_iou = 0.9905`, `min_iou = 0.9565` (`max_px_diff = 1px`), `max_conf_diff = 0.000728`.
     - Per-frame wall-clock (5-run avg under live load): `w18c` `601.5ms → 429.1ms` (`1.40×`), `w18final` `596.5ms → 485.3ms` (`1.23×`), `run22` `1000.4ms → 413.1ms` (`2.42×`); overall avg `732.8ms → 442.5ms` (`1.66×` speedup + full CPU offload).
     - `CACHE_DIR` load time: GPU cold `3,531–4,115ms` → GPU warm `938–1,853ms` (2 `.blob` files cached).
   - Targeted pytest (`test_perception.py`, `test_scene_gating.py`, `test_produce_latency.py`, `test_bus_resilience.py`): all passing.
   - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
   - `git diff --check`: clean.

5. **Next Steps**
   - Merge into `main`, restart `gk-perception` and `gk-actions` on the live box when idle, and verify `icon model ... on GPU (cache=...)` in `gk-perception` logs.
