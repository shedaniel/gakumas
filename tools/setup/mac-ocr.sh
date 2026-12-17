#!/bin/bash
# Install gk-ocr on the Mac helper as a launchd agent (docs/setup.md §8). Run from anywhere in the clone.
#   mac-ocr.sh          install or reinstall, then start
#   mac-ocr.sh remove   stop and uninstall
set -euo pipefail
LABEL=com.gakumas.ocr
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
LOGS="$HOME/Library/Logs/gakumas"
# Port: GK_OCR_PORT, else the one the installed agent already uses, else 7001.
PORT="${GK_OCR_PORT:-$(/usr/libexec/PlistBuddy -c "Print :EnvironmentVariables:GK_OCR_PORT" "$PLIST" 2>/dev/null || echo 7001)}"
# Threads: GK_OCR_THREADS if set (empty clears), else preserve any installed value.
if [ "${GK_OCR_THREADS+set}" = set ]; then
  THREADS="$GK_OCR_THREADS"
else
  THREADS="$(/usr/libexec/PlistBuddy -c "Print :EnvironmentVariables:GK_OCR_THREADS" "$PLIST" 2>/dev/null || true)"
fi
THREADS_XML=""
if [ -n "$THREADS" ]; then
  THREADS_XML=$'\n    <key>GK_OCR_THREADS</key><string>'"$THREADS"'</string>'
fi

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
# bootout returns before the old agent is gone, and bootstrapping over it fails.
for _ in $(seq 30); do launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break; sleep 0.5; done
if [ "${1:-}" = remove ]; then rm -f "$PLIST"; echo "removed"; exit 0; fi

(cd "$REPO/server" && uv sync)
mkdir -p "$LOGS" "$(dirname "$PLIST")"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$REPO/server/.venv/bin/gk-ocr</string></array>
  <key>WorkingDirectory</key><string>$REPO/server</string>
  <key>EnvironmentVariables</key><dict><key>GK_OCR_PORT</key><string>$PORT</string>
    <key>GK_OCR_WORKERS</key><string>${GK_OCR_WORKERS:-2}</string>$THREADS_XML</dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOGS/ocr.log</string>
  <key>StandardErrorPath</key><string>$LOGS/ocr.log</string>
</dict></plist>
PL
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for _ in $(seq 60); do curl -sf "localhost:$PORT/health" && echo && exit 0; sleep 1; done
echo "gk-ocr did not answer; see $LOGS/ocr.log" >&2; exit 1
