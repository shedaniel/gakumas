#!/usr/bin/env bash
set -euo pipefail

USAGE="usage: tools/switch-backend.sh [--dry-run] [--force] [--timeout SECS] {adb|x11}
Links/enables the backend's units, disables the other's, parks or restores ~/.config/gk/backend.env,
restarts gk-perception and gk-actions when anything changed, then waits for a live frame on :7000.
--dry-run prints the commands it would run. --force restarts anyway and skips the adb device check.
Details: docs/setup.md section 10."

REPO=${GK_REPO:-$HOME/.t3/projects/gakumas}   # the checkout the unit files hard-code
UNITS=$HOME/.config/systemd/user
GKCONF=$HOME/.config/gk
ENVF=$GKCONF/backend.env
ADB_ENV=$GKCONF/backend.env.adb               # where backend.env is parked while x11 runs
PORT=${GK_PORT:-7000}
DATA=${GK_DATA:-$REPO/data}
SOCK=${GK_ADB_FRAME_SOCKET:-$DATA/gamehost-frame.sock}

DRY=0 FORCE=0 TIMEOUT="" TARGET=""
while [ $# -gt 0 ]; do
  case $1 in
    --dry-run|-n) DRY=1 ;;
    --force|-f) FORCE=1 ;;
    --timeout) TIMEOUT=$2; shift ;;
    adb|x11) TARGET=$1 ;;
    -h|--help) echo "$USAGE"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$TARGET" ] || { echo "$USAGE" >&2; exit 2; }
# The x11 launcher waits up to 180 s for CrackProof to settle, then the title screen loads.
TIMEOUT=${TIMEOUT:-$([ "$TARGET" = x11 ] && echo 420 || echo 120)}

CHANGED=0
say() { printf '[switch-backend] %s\n' "$*"; }
change() { CHANGED=1; run "$@"; }
run() {
  local shown="$*"; shown=${shown/#sc /systemctl --user }
  if [ $DRY = 1 ]; then printf '  would run: %s\n' "$shown"; else printf '  + %s\n' "$shown"; "$@"; fi
}
sc() { systemctl --user "$@"; }
active() { [ "$(sc is-active "$1" 2>/dev/null)" = active ]; }
enabled() { [ "$(sc is-enabled "$1" 2>/dev/null)" = enabled ]; }

link_unit() {  # link_unit NAME: symlink ops/NAME.service into the user unit dir
  local src=$REPO/ops/$1.service dst=$UNITS/$1.service
  [ -f "$src" ] || { echo "missing unit file $src" >&2; exit 1; }
  if [ "$(readlink -f "$dst" 2>/dev/null)" != "$(readlink -f "$src")" ]; then
    run ln -sfn "$src" "$dst"
    NEED_RELOAD=1
  fi
}

backend_in() { sed -n 's/^[[:space:]]*GK_BACKEND=[[:space:]]*//p' "$1" 2>/dev/null | tail -n1 | tr -d '"'\'' '; }

# Live frame check: game running, a capture region, and a non-trivial JPEG on /api/frame.jpg.
frame_state() {
  local tmp; tmp=$(mktemp)
  local code
  code=$(curl -s -m 5 -o "$tmp" -w '%{http_code}' "http://127.0.0.1:$PORT/api/frame.jpg" || true)
  local size; size=$(stat -c %s "$tmp" 2>/dev/null || echo 0)
  rm -f "$tmp"
  curl -s -m 5 "http://127.0.0.1:$PORT/api/status" | python3 -c '
import json, sys
code, size, want = sys.argv[1], int(sys.argv[2]), sys.argv[3]
try:
    p = (json.load(sys.stdin).get("status") or {}).get("payload") or {}
except Exception:
    p = {}
d, g, c = p.get("display") or {}, p.get("game") or {}, p.get("capture") or {}
backend = d.get("backend") or ("x11" if d else "?")
r = c.get("region") or {}
region = "%sx%s" % (r.get("w"), r.get("h")) if r else "none"
live = code == "200" and size > 8000 and backend == want and g.get("state") == "running" and bool(r) and d.get("alive", False)
print("%s backend=%s game=%s region=%s frame=%s/%sB" % ("LIVE" if live else "WAIT", backend, g.get("state"), region, code, size))
' "$code" "$size" "$TARGET"
}

wait_frame() {
  local t0=$SECONDS line prev=""
  while :; do
    line=$(frame_state || echo "WAIT gateway unreachable")
    if [ "${line%% *}" = LIVE ] && [ "${line%% frame=*}" = "${prev%% frame=*}" ]; then say "live: ${line#* }"; return 0; fi
    prev=$line
    if [ $((SECONDS - t0)) -ge "$TIMEOUT" ]; then say "no live frame after ${TIMEOUT}s: ${line#* }"; return 1; fi
    printf '  waiting (%ss): %s\n' $((SECONDS - t0)) "${line#* }"
    sleep 5
  done
}

NEED_RELOAD=0
say "target=$TARGET repo=$REPO dry-run=$DRY"
[ -d "$REPO/server/.venv" ] || { echo "no $REPO/server/.venv; run uv sync (docs/setup.md §6)" >&2; exit 1; }
mkdir -p "$UNITS" "$GKCONF"

if [ "$TARGET" = adb ]; then
  if ! adb devices 2>/dev/null | awk 'NR>1 && $2=="device"' | grep -q .; then
    if [ $FORCE = 1 ]; then say "warning: no phone in 'device' state (--force given)"
    else echo "no phone in 'device' state in 'adb devices'; plug it in or pass --force" >&2; exit 1; fi
  fi
fi

for u in gk-gateway gk-perception gk-actions; do link_unit $u; done

if [ "$TARGET" = x11 ]; then
  for u in gk-compositor gk-display gk-gamehost; do link_unit $u; done
  # Every gk unit reads backend.env, so GK_BACKEND=adb in it would make gk-gamehost run the adb backend.
  if [ -f "$ENVF" ]; then
    dest=$ADB_ENV
    if [ -e "$dest" ] && ! cmp -s "$ENVF" "$dest"; then dest=$ADB_ENV.$(date +%Y%m%d-%H%M%S); fi
    change mv "$ENVF" "$dest"
  fi
else
  link_unit gk-gamehost-adb
  if [ "$(backend_in "$ENVF")" != adb ]; then
    [ -f "$ENVF" ] && change mv "$ENVF" "$ENVF.$(date +%Y%m%d-%H%M%S)"
    if [ -f "$ADB_ENV" ]; then change mv "$ADB_ENV" "$ENVF"
    else change cp "$REPO/ops/gk-gamehost-adb.env.example" "$ENVF"; fi
  fi
fi

[ $NEED_RELOAD = 1 ] && run sc daemon-reload

for u in gk-gateway gk-perception gk-actions; do enabled $u || run sc enable $u; done
active gk-gateway || run sc start gk-gateway

if [ "$TARGET" = x11 ]; then
  if active gk-gamehost-adb || enabled gk-gamehost-adb; then
    change sc disable --now gk-gamehost-adb   # clean stop runs `wm size reset` and restores gesture nav
  fi
  active gk-display-dummy && run sc stop gk-display-dummy
  enabled gk-gamehost || run sc enable gk-gamehost
  active gk-gamehost || change sc start gk-gamehost
else
  if active gk-gamehost || enabled gk-gamehost; then
    change sc disable --now gk-gamehost
  fi
  # The Linux game lives in transient gk-game on gk-display; nothing needs them on the phone.
  for u in gk-game gk-display gk-compositor gk-display-dummy; do active $u && run sc stop $u; done
  enabled gk-gamehost-adb || run sc enable gk-gamehost-adb
  active gk-gamehost-adb || change sc start gk-gamehost-adb
fi

if [ "$TARGET" = x11 ] && [ -S "$SOCK" ] && ! active gk-gamehost-adb; then
  change rm -f "$SOCK"
fi

if [ $CHANGED = 1 ] || [ $FORCE = 1 ]; then
  run sc restart gk-perception gk-actions
else
  for u in gk-perception gk-actions; do active $u || run sc start $u; done
fi

if [ $DRY = 1 ]; then
  say "dry run; current frame: $(frame_state || echo 'gateway unreachable')"
  exit 0
fi
[ $CHANGED = 1 ] || say "already on $TARGET; nothing changed"
wait_frame
