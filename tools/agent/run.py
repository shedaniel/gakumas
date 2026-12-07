#!/usr/bin/env python3
"""Run an action procedure through the gateway, as the console does, and print its steps.

  run.py <procedure id> [name=value ...]    e.g. daily, work, home; contest opponent=3 fights=1
"""
import asyncio
import json
import sys
import time

import websockets


async def main(proc: str, args: dict) -> None:
    async with websockets.connect("ws://127.0.0.1:7000/ws/rpc", max_size=None) as ws:
        sent = time.time() - 1  # the gateway replays its cached last run on connect: skip any older one
        await ws.send(json.dumps({"topic": "action", "payload": {"run": proc, "args": args}}))
        seen, run_id = 0, None
        async for raw in ws:
            env = json.loads(raw)
            if env["topic"] == "error":
                sys.exit(env["payload"]["message"])
            if env["topic"] != "action-run" or env["payload"]["proc"] != proc:
                continue
            r = env["payload"]
            if run_id is None and r["state"] == "running" and r["started"] >= sent:
                run_id = r["id"]
            if r["id"] != run_id:
                continue
            for s in r["steps"][seen:]:
                print(f"{s['ts'] % 1000:8.1f}  {s['kind']:5}  {s['text']}", flush=True)
            seen = len(r["steps"])
            if r["state"] != "running":
                print(r["state"])
                return


asyncio.run(main(sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:])))
