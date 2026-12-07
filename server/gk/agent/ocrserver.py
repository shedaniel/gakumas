"""gk-ocr: the recogniser as an HTTP service, so a faster machine (the Mac helper) can do perception's reads.

  POST /recognise   body: one frame as PNG   ->  {"ms", "size", "misses", "elements": [...]} (boxes normalised)
  GET  /health      ->  {"ok": true, "engine": ...}

Reads run one at a time; the recogniser and its text cache are not thread-safe. No auth, like the gateway:
bind it to the tailnet only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

import cv2
import numpy as np
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from gk.agent.vision import Recogniser

log = logging.getLogger("gk.ocr")

recogniser: Recogniser | None = None
lock = asyncio.Lock()


def _read(bgr: np.ndarray) -> dict:
    started = time.perf_counter()
    elements = recogniser(bgr)
    h, w = bgr.shape[:2]
    return {"ms": round((time.perf_counter() - started) * 1000), "size": [w, h],
            "misses": recogniser.ocr.last_misses, "elements": [e.as_dict((w, h)) for e in elements]}


async def recognise(request: Request) -> JSONResponse:
    bgr = cv2.imdecode(np.frombuffer(await request.body(), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return JSONResponse({"error": "body is not an image"}, status_code=400)
    async with lock:
        return JSONResponse(await asyncio.to_thread(_read, bgr))


async def health(_req: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "engine": os.environ.get("GK_OCR_ENGINE", "default")})


def main() -> None:
    global recogniser
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    recogniser = Recogniser()
    recogniser(np.zeros((960, 540, 3), np.uint8))  # load the models before taking requests
    app = Starlette(routes=[Route("/recognise", recognise, methods=["POST"]), Route("/health", health)])
    uvicorn.run(app, host=os.environ.get("GK_OCR_HOST", "0.0.0.0"), port=int(os.environ.get("GK_OCR_PORT", "7001")),
                log_level="warning")
