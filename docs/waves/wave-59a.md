# Wave 59A — Guarded `follow-friends` action & `kind: "text"` input

## Goal
Add strict, fail-closed, zero-hardcoded-coordinate automated friend following by 8-character alphanumeric Producer ID (`follow-friends`) and wire-level printable ASCII text input (`kind: "text"`) across X11 `gamehost`, Android ADB `gamehost`, `gk-actions`, and the web console protocol/log.

## Commit SHA
`pending`

## Key Changes
- **X11 input injection (`server/gk/gamehost/inputs.py`):** Added `KEY_HOLD = 0.025` to `kind == "key"` and added `kind == "text"` accepting strictly printable ASCII (`0x20..0x7E`, `<= 64` chars), resolving keysyms/keycodes upfront, wrapping uppercase/shifted ASCII symbols in `Shift_L`, and pacing with 25 ms hold / 30 ms inter-key gap + `d.sync()`.
- **ADB input injection (`server/gk/gamehost/adb.py`):** Added `SC_CONTROL_MSG_TYPE_INJECT_TEXT = 1` (`encode_text_event`, `>BI` + UTF-8 bytes) and `AdbInjector._handle` support for `kind == "text"` with strict printable-ASCII validation and shell-escaped `adb shell input text` fallback.
- **Actions runner (`server/gk/agent/actions.py`):** Added `Run.key()` and `Run.type_text()` emitting `envelope("input", {"kind": "key"|"text", ..., "source": "action"})` and registered `friends.procedures(Procedure, Param)` in `PROCEDURES`.
- **Guarded friend follower (`server/gk/agent/friends.py`):**
  - Strict pre-tap `parse_friend_ids()` validation (`^[A-Z0-9]{8}$`, deduplicated).
  - Per-scene `produce_guard.classify_danger(v)` gate aborting immediately on any danger/billing/jewel/delete/gacha screen.
  - Zero hardcoded coordinates: every target (`menu`, `フレンド`, `ID検索`, input field, `クリア`, `検索`, `フォロー`/`フォローする`, `フォロー確認` confirm, `閉じる`/`OK`) is located dynamically from OCR/icon elements, failing closed with scene diagnostics on any missing/ambiguous anchor, OCR mismatch, unfollow cue, or friend-limit error.
  - Returns Home and reports `followed=[...], already=[...], not_found=[...]`.
- **Web console (`web/src/lib/proto.ts`, `web/src/lib/gateway.ts`):** Added `{ kind: "text", text: string }` to `InputEvent`, `BusInput`, Zod `busInput`, and activity log formatting.
- **Docs (`docs/architecture.md`, `docs/waves/README.md`, `docs/waves/wave-59a.md`):** Documented `kind: "text"` wire input and `follow-friends` procedure.

## Verification / CRN Results
- `pytest tests/gamehost/test_inputs.py tests/gamehost/test_adb_backend.py tests/agent/test_friends.py tests/agent/test_actions_queue.py -q`: **60 passed** (0 failed).
- `python3 tools/check_policy_tags.py`: **81 policy IDs match the decision policy**.
- `npm --prefix web run typecheck` (`tsc -b`): **passed (exit 0)**.
- `git diff --check`: **clean**.

## Next Steps
- Merge `t3/guarded-follow-friends` and test `follow-friends` through the guarded controller when ready.
