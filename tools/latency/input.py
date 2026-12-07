"""Input delivery latency: send a pointer move over /ws/rpc, poll X until the pointer is there."""
import asyncio, json, random, statistics, time, sys
import websockets
from Xlib import display
URL = sys.argv[1] if len(sys.argv) > 1 else "ws://127.0.0.1:7000/ws/rpc"
d = display.Display(":101")
root = d.screen().root
async def main():
    async with websockets.connect(URL) as ws:
        st = json.loads(await ws.recv())
        lat = []
        for i in range(40):
            x, y = random.uniform(0.3, 0.7), random.uniform(0.3, 0.7)
            t0 = time.perf_counter()
            await ws.send(json.dumps({"topic": "input", "payload": {"kind": "move", "x": x, "y": y}}))
            p0 = root.query_pointer()
            while True:
                p = root.query_pointer()
                if (p.root_x, p.root_y) != (p0.root_x, p0.root_y):
                    break
                if time.perf_counter() - t0 > 1: break
            lat.append((time.perf_counter() - t0) * 1000)
            await asyncio.sleep(0.05)
        lat.sort()
        print(URL, f"median={statistics.median(lat):.1f}ms p90={lat[int(len(lat)*.9)]:.1f}ms max={lat[-1]:.1f}ms")
asyncio.run(main())
