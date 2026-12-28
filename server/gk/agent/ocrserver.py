"""gk-ocr: the recogniser as an HTTP service, so a faster machine (the Mac helper) can do perception's reads.

  POST /recognise              body: one frame as BMP or PNG -> {"ms", "size", "misses", "elements": [...]} (boxes normalised)
  POST /recognise?ocr_only=1   same, skipping UI chrome vision (buttons/icons/badges/tiles/dialogs) for raw OCR text only
  GET  /health                 -> {"ok": true, "engine": ..., "workers": ...}

A pool of GK_OCR_WORKERS recognisers (default 4) serves reads in parallel, one read per recogniser at a
time, sharing one lock-protected text crop cache across workers. GK_OCR_KEEPALIVE sets the HTTP keep-alive
timeout in seconds (default 60). No auth, like the gateway: bind it to the tailnet only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager

import cv2
import numpy as np
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from gk.agent.vision import Recogniser

log = logging.getLogger("gk.ocr")

pool: asyncio.Queue[Recogniser] | None = None


def _read(recogniser: Recogniser, bgr: np.ndarray, *, ocr_only: bool = False) -> dict:
    started = time.perf_counter()
    elements = recogniser.ocr(bgr) if ocr_only else recogniser(bgr)
    h, w = bgr.shape[:2]
    return {"ms": round((time.perf_counter() - started) * 1000), "size": [w, h],
            "misses": recogniser.ocr.last_misses, "elements": [e.as_dict((w, h)) for e in elements]}


async def recognise(request: Request) -> JSONResponse:
    bgr = cv2.imdecode(np.frombuffer(await request.body(), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return JSONResponse({"error": "body is not an image"}, status_code=400)
    ocr_only = request.query_params.get("ocr_only", "").lower() in ("1", "true", "yes")
    recogniser = await pool.get()
    try:
        return JSONResponse(await asyncio.to_thread(_read, recogniser, bgr, ocr_only=ocr_only))
    finally:
        pool.put_nowait(recogniser)


async def health(_req: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "engine": os.environ.get("GK_OCR_ENGINE", "default"),
                         "workers": int(os.environ.get("GK_OCR_WORKERS", "4"))})


@asynccontextmanager
async def lifespan(_app):
    global pool
    pool = asyncio.Queue()
    shared_cache: OrderedDict[bytes, tuple[str, float]] = OrderedDict()
    shared_lock = threading.Lock()
    for _ in range(int(os.environ.get("GK_OCR_WORKERS", "4"))):
        rec = Recogniser(cache=shared_cache, cache_lock=shared_lock)
        rec(np.zeros((960, 540, 3), np.uint8))  # load the models before taking requests
        pool.put_nowait(rec)
    yield


def main() -> None:
    cv2.setNumThreads(2)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    app = Starlette(routes=[Route("/recognise", recognise, methods=["POST"]), Route("/health", health)],
                    lifespan=lifespan)
    uvicorn.run(app, host=os.environ.get("GK_OCR_HOST", "0.0.0.0"), port=int(os.environ.get("GK_OCR_PORT", "7001")),
                timeout_keep_alive=int(os.environ.get("GK_OCR_KEEPALIVE", "60")), log_level="warning")
