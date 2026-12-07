#!/bin/bash
R=$(curl -s localhost:7000/api/status | python3 -c 'import json,sys;r=json.load(sys.stdin)["status"]["payload"]["capture"]["region"];print("%dx%d %d,%d"%(r["w"],r["h"],r["x"],r["y"]))')
set -- $R ${1:-5}
DISPLAY=:101 timeout $(( $3 + 5 )) ffmpeg -loglevel error -f x11grab -framerate 30 -video_size $1 -i :101+$2 -t $3 -f framemd5 - | grep -v '^#' | cut -d, -f6 | sort -u | wc -l
