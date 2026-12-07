#!/bin/bash
set -euo pipefail
KBPS=${1:-1000}
SECS=${2:-10}
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
read -r W H X Y < <(curl -s localhost:7000/api/status | python3 -c 'import json,sys;r=json.load(sys.stdin)["status"]["payload"]["capture"]["region"];print(r["w"],r["h"],r["x"],r["y"])')
DISPLAY=:101 ffmpeg -v error -f x11grab -framerate 30 -video_size "${W}x${H}" -i ":101+$X,$Y" -t "$SECS" -c:v ffv1 -pix_fmt yuv420p "$OUT/src.mkv"

score() {
  local name=$1; shift
  ffmpeg -v error -y -vaapi_device /dev/dri/renderD128 -i "$OUT/src.mkv" -vf format=nv12,hwupload "$@" \
    -async_depth 1 -low_power 1 -g 120 -rc_mode VBR -b:v "${KBPS}k" -maxrate "$((KBPS * 3 / 2))k" "$OUT/$name"
  local kbps vmaf ssim
  kbps=$(( $(ffprobe -v error -show_entries format=bit_rate -of csv=p=0 "$OUT/$name") / 1000 ))
  vmaf=$(ffmpeg -i "$OUT/$name" -i "$OUT/src.mkv" -lavfi "[0:v][1:v]libvmaf=n_threads=8" -f null - 2>&1 | grep -o 'VMAF score: [0-9.]*' | cut -d' ' -f3)
  ssim=$(ffmpeg -i "$OUT/$name" -i "$OUT/src.mkv" -lavfi "[0:v][1:v]ssim" -f null - 2>&1 | grep -o 'All:[0-9.]*' | cut -d: -f2)
  printf '%-22s %5s kbps  VMAF %6s  SSIM %s\n' "$name" "$kbps" "$vmaf" "$ssim"
}
score h264-baseline.mp4 -c:v h264_vaapi -profile:v constrained_baseline -bf 0
score h264-high.mp4 -c:v h264_vaapi -profile:v high -bf 0
score hevc.mp4 -c:v hevc_vaapi -bf 0
score vp9.webm -c:v vp9_vaapi
