import asyncio, json, socket, struct, sys, time, websockets
KBPS, SECS, ACK = float(sys.argv[1]), float(sys.argv[2]), sys.argv[3] == "ack"
ip, host = sys.argv[4], "archlinux.tail804b7f.ts.net"
async def main():
    sock = socket.create_connection((ip, 7443))
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32768)
    async with websockets.connect(f"wss://{host}:7443/ws/media", sock=sock, server_hostname=host, max_size=None, max_queue=1) as ws:
        t0 = last = time.time(); ages = []; budget = 0.0
        async for m in ws:
            if isinstance(m, str):
                continue
            now = time.time()
            if now - t0 > SECS: break
            ts = struct.unpack_from("<BBHHd", m)[4]
            ages.append(now - ts)
            if ACK: await ws.send(json.dumps({"ack": ts}))
            await asyncio.sleep(len(m) * 8 / (KBPS * 1000))
            if now - last >= 5:
                print(f"t={now-t0:3.0f}s fps={len(ages)/(now-last):4.1f} age last={ages[-1]*1000:.0f}ms max={max(ages)*1000:.0f}ms", flush=True)
                ages = []; last = now
asyncio.run(main())
