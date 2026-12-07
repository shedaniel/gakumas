#!/bin/bash
# Install gk-ocr on the Mac helper as a launchd agent (docs/setup.md §8). Run from anywhere in the clone.
#   mac-ocr.sh          install or reinstall, then start
#   mac-ocr.sh remove   stop and uninstall
set -euo pipefail
LABEL=com.gakumas.ocr
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
LOGS="$HOME/Library/Logs/gakumas"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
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
  <key>EnvironmentVariables</key><dict><key>GK_OCR_PORT</key><string>${GK_OCR_PORT:-7001}</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOGS/ocr.log</string>
  <key>StandardErrorPath</key><string>$LOGS/ocr.log</string>
</dict></plist>
PL
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for _ in $(seq 60); do curl -sf "localhost:${GK_OCR_PORT:-7001}/health" && echo && exit 0; sleep 1; done
echo "gk-ocr did not answer; see $LOGS/ocr.log" >&2; exit 1
