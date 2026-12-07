"""Encoder pipeline latency: x11grab pts is wall-clock; compare to when each packet reaches us."""
import json, subprocess, sys, time, statistics, urllib.request
extra = sys.argv[1:]
r = json.load(urllib.request.urlopen("http://127.0.0.1:7000/api/status"))["status"]["payload"]["capture"]["region"]
cmd = ["ffmpeg","-loglevel","error","-nostdin","-f","x11grab","-draw_mouse","0","-framerate","30",
       "-video_size",f"{r['w']}x{r['h']}","-grab_x",str(r["x"]),"-grab_y",str(r["y"]),"-i",":101","-copyts",
       "-vaapi_device","/dev/dri/renderD128","-vf","format=nv12,hwupload",
       "-c:v","h264_vaapi","-profile:v","constrained_baseline","-bf","0","-g","120","-rc_mode","VBR","-b:v","2500k",
       *extra, "-enc_time_base","1:1000000","-flush_packets","1","-f","framecrc","-"]
p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
lat = []
t0 = time.time()
for line in p.stdout:
    now = time.time()
    if line.startswith("#"): continue
    f = [x.strip() for x in line.split(",")]
    pts = int(f[2]) / 1e6
    lat.append((now - pts) * 1000)
    if now - t0 > 6: break
p.kill()
lat = lat[10:]
print(extra, f"n={len(lat)} median={statistics.median(lat):.1f}ms p90={sorted(lat)[int(len(lat)*.9)]:.1f}ms min={min(lat):.1f}")
