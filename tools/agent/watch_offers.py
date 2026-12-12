#!/usr/bin/env python3
"""Read-only capture of offer, reroll and special training scenes in one active produce."""
import asyncio
import json
from pathlib import Path
import sys
import urllib.request

import websockets


async def watch(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    async with websockets.connect("ws://127.0.0.1:7000/ws/rpc", max_size=None) as ws:
        run = None
        until = 0.0
        async for raw in ws:
            msg = json.loads(raw)
            body = msg["payload"]
            if msg["topic"] == "action-run":
                if body["proc"] != "produce-play" or body["state"] != "running":
                    return
                if run is not None and body["id"] != run:
                    return
                run = body["id"]
            if run is None or msg["topic"] != "scene":
                continue
            stamp = msg["ts"]
            text = "".join("".join(e.get("text", "").split()) for e in body["elements"])
            if any(k in text for k in ("抽選", "引き直", "特別指導", "カスタマイズ", "スキルカード獲得")):
                until = stamp + 6
            if stamp <= until:
                name = dest / str(round(stamp * 1000))
                name.with_suffix(".json").write_text(json.dumps(msg, ensure_ascii=False))
                try:
                    with urllib.request.urlopen("http://127.0.0.1:7000/api/frame.jpg", timeout=2) as f:
                        name.with_suffix(".jpg").write_bytes(f.read())
                except OSError as exc:
                    print(f"Frame unavailable for {name}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(watch(Path(sys.argv[1])))
