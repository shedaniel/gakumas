"""Gateway: the message hub on loopback plus the web server for the UI.

Endpoints
  /ws/bus    loopback only; layers (gamehost, later perception/agent/recorder) connect here
  /ws/rpc    browser, JSON envelopes both ways
  /ws/media  browser, binary media frames (see gk.proto); one encoder per connected viewer
  /api/frame.jpg  latest frame, handy for scripts
  /api/exam/...   game-free stage battle emulator (gk.exam.stage; docs/architecture.md, Exam emulator)
  /api/exam/live  the battle the agent is playing, in the emulator's shapes (gk.exam.live; Exam live feed)
  /api/road/traces...  the road agent's battle traces and their replay in the engine (gk.exam.traces)
No auth: the gateway is meant for a trusted network (tailnet). /ws/bus only accepts loopback peers.
"""

import asyncio
import collections
from contextlib import asynccontextmanager
import json
import logging
import time

from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from gk.config import CONFIG
from gk.exam import customs, gbench, live, master, traces
from gk.gateway import hostweb, labweb, memweb, produceweb, roadweb
from gk.exam import stage as exam
from gk.exam.compiler import ensure_compiled
from gk.proto import (BUS_STREAM, FLAG_KEY, KIND_JPEG, KIND_OPUS, MEDIA_HEADER, SNAPSHOT_STREAM, envelope,
                      unpack_media_header)

log = logging.getLogger("gk.gateway")

WEB_DIST = CONFIG.root / "web" / "dist"
LOOPBACK = {"127.0.0.1", "::1"}
WS_PING_INTERVAL = 30.0
WS_PING_TIMEOUT = 60.0


def _clear(q: asyncio.Queue) -> None:
    while True:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            return


class MediaClient:
    """One browser's media socket. JPEG: latest frame wins. Video: frames depend on each other,
    so a congested client skips ahead to the next keyframe instead of dropping single frames.
    Audio (Opus) packets ride the same socket and are dropped while the link is behind.

    Congestion is judged from the browser's acks ({"ack": <frame ts>} per frame), because a
    proxy in between (tailscale serve) accepts data at loopback speed and hides a slow link.
    `lag` is how long the oldest unacknowledged frame has been in flight."""

    H264_BACKLOG = 45
    JUMP_AT_KEY = 6
    LAG_DROP = 0.5  # in flight this long: drop delta frames and wait for a keyframe
    LAG_KEY = 1.5  # even keyframes wait until the link has drained this far

    IDLE_AFTER = 20.0  # a viewer that acks but has not acked for this long is gone or frozen

    def __init__(self, ws: WebSocket, sid: int, settings: dict):
        self.ws = ws
        self.id = sid
        self.settings = settings
        self.kind: int | None = None
        self.q: asyncio.Queue[bytes] = asyncio.Queue()
        self.need_key = True
        self.skipping = False  # waiting for a keyframe because of congestion: skipped frames count as drops
        self.drops = 0
        self.acks = False
        self.last_ack = time.monotonic()
        # (frame ts, sent at, bytes) for frames sent but not acked yet
        self.in_flight: collections.deque[tuple[float, float, int]] = collections.deque()
        self.acked_bytes = 0  # since the last report: what actually got through
        self.max_lag = 0.0  # since the last report

    def lag(self) -> float:
        return time.monotonic() - self.in_flight[0][1] if self.acks and self.in_flight else 0.0

    def sent(self, data: bytes) -> None:
        self.in_flight.append((unpack_media_header(data)[4], time.monotonic(), len(data)))
        while len(self.in_flight) > 2000:
            self.in_flight.popleft()

    def ack(self, ts: float) -> None:
        self.acks = True
        self.last_ack = time.monotonic()
        while self.in_flight and self.in_flight[0][0] <= ts:
            self.acked_bytes += self.in_flight.popleft()[2]

    def report(self, interval: float) -> dict:
        """Congestion report for the game host; resets the window."""
        r = {
            "id": self.id,
            "drops": self.drops,
            "lagMs": round(max(self.max_lag, self.lag()) * 1000),
            "goodputKbps": round(self.acked_bytes * 8 / interval / 1000) if self.acks else None,
        }
        self.drops = 0
        self.acked_bytes = 0
        self.max_lag = 0.0
        return r

    def idle(self) -> bool:
        return self.acks and time.monotonic() - self.last_ack > self.IDLE_AFTER

    def offer(self, data: bytes, kind: int, flags: int) -> None:
        key = bool(flags & FLAG_KEY)
        if kind == KIND_OPUS:
            if self.lag() > self.LAG_DROP:
                return
            self.q.put_nowait(data)
            return
        if kind != self.kind:
            self.kind = kind
            _clear(self.q)
            self.need_key = True
        lag = self.lag()
        self.max_lag = max(self.max_lag, lag)
        if kind == KIND_JPEG:
            if self.q.qsize() >= 2 or lag > self.LAG_DROP:
                _clear(self.q)
                self.drops += 1
                if lag > self.LAG_DROP:
                    return
            self.q.put_nowait(data)
            return
        if lag > (self.LAG_KEY if key else self.LAG_DROP):
            self.drops += 1
            self.need_key = self.skipping = True
            return
        if key:
            if self.q.qsize() > self.JUMP_AT_KEY:
                self.drops += self.q.qsize()
                _clear(self.q)
            self.need_key = self.skipping = False
        if self.need_key:
            self.drops += self.skipping
            return
        if self.q.qsize() >= self.H264_BACKLOG:
            self.drops += self.q.qsize()
            _clear(self.q)
            self.need_key = self.skipping = True
            return
        self.q.put_nowait(data)


class Hub:
    def __init__(self):
        self.rpc: set[WebSocket] = set()
        self.media: dict[int, MediaClient] = {}
        self.next_stream = 1
        self.layers: dict[str, WebSocket] = {}
        self.last_status: dict | None = None
        self.last_snapshot: bytes | None = None
        self.last_scene: dict | None = None
        self.last_actions: dict | None = None  # the procedure list from gk-actions
        self.last_run: dict | None = None  # the latest action-run report
        self.last_queue: dict | None = None  # the latest action-queue snapshot from gk-actions
        self.last_exam_live: dict | None = None  # the latest exam-live message (a real battle's assist feed)
        self.last_produce: dict | None = None  # the latest produce live telemetry snapshot from gk-actions

    RPC_SEND_TIMEOUT = 2.0  # drop a stalled browser /ws/rpc socket instead of blocking bus forwarding
    LAYER_SEND_TIMEOUT = 5.0  # bound loopback layer writes so one wedged layer cannot stall another

    async def _send_browser(self, ws: WebSocket, text: str) -> WebSocket | None:
        try:
            await asyncio.wait_for(ws.send_text(text), timeout=self.RPC_SEND_TIMEOUT)
            return None
        except Exception:
            return ws

    async def to_browsers(self, text: str) -> None:
        clients = list(self.rpc)
        if not clients:
            return
        results = await asyncio.gather(*(self._send_browser(ws, text) for ws in clients))
        for ws in results:
            if ws is not None:
                self.rpc.discard(ws)
                try:
                    await asyncio.wait_for(ws.close(code=1011), timeout=0.5)
                except Exception:
                    pass

    async def to_layer(self, role: str, text: str) -> bool:
        ws = self.layers.get(role)
        if ws is None:
            return False
        try:
            await asyncio.wait_for(ws.send_text(text), timeout=self.LAYER_SEND_TIMEOUT)
            return True
        except Exception:
            return False

    REPORT_EVERY = 1.0

    async def congestion_loop(self) -> None:
        while True:
            await asyncio.sleep(self.REPORT_EVERY)
            for c in list(self.media.values()):
                if c.idle():
                    log.info("stream %d: no acks for %.0f s, closing", c.id, MediaClient.IDLE_AFTER)
                    await c.ws.close(code=4000, reason="idle")
                    continue
                await self.to_layer("gamehost", envelope("congestion", c.report(self.REPORT_EVERY)))

    def layer_status(self) -> dict:
        return {role: True for role in self.layers}


hub = Hub()


def is_local(conn: HTTPConnection) -> bool:
    """A loopback peer that is not a proxy (tailscale serve also connects from loopback)."""
    return (conn.client is not None and conn.client.host in LOOPBACK
            and "x-forwarded-for" not in conn.headers and "tailscale-user-login" not in conn.headers)


async def bus_endpoint(ws: WebSocket):
    if not is_local(ws):
        await ws.close(code=1008)
        return
    role = ws.query_params.get("role", "anon")
    await ws.accept()
    hub.layers[role] = ws
    log.info("layer connected: %s", role)
    if role in ("actions", "perception") and hub.last_status:
        await ws.send_text(json.dumps(hub.last_status))
    if role == "gamehost":
        for c in hub.media.values():
            await hub.to_layer("gamehost", envelope("stream-open", {"id": c.id, "settings": c.settings}))
    await hub.to_browsers(envelope("layers", hub.layer_status()))
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                sid = BUS_STREAM.unpack_from(msg["bytes"])[0]
                data = msg["bytes"][BUS_STREAM.size:]
                if sid == SNAPSHOT_STREAM:
                    hub.last_snapshot = data
                elif client := hub.media.get(sid):
                    kind, flags, _w, _h, _ts = unpack_media_header(data)
                    client.offer(data, kind, flags)
            elif msg.get("text") is not None:
                text = msg["text"]
                try:
                    env = json.loads(text)
                except ValueError:
                    continue
                if env.get("topic") == "status" and role == "gamehost":
                    hub.last_status = env
                    await hub.to_layer("actions", text)
                    await hub.to_layer("perception", text)
                if env.get("topic") == "scene" and role == "perception":
                    hub.last_scene = env
                    await hub.to_layer("actions", text)
                if env.get("topic") == "perceive":
                    await hub.to_layer("perception", text)
                    continue
                if env.get("topic") == "actions" and role == "actions":
                    hub.last_actions = env
                if env.get("topic") == "action-run" and role == "actions":
                    hub.last_run = env
                if env.get("topic") == "action-queue" and role == "actions":
                    hub.last_queue = env
                if env.get("topic") == "exam-live" and role == "actions":
                    hub.last_exam_live = env
                if env.get("topic") == "produce" and role == "actions":
                    payload = env.get("payload")
                    if isinstance(payload, dict) and payload.get("campaign_parent") and not payload.get("weekly_forecasts"):
                        env["payload"] = await asyncio.to_thread(produceweb.with_weekly, DATA, payload)
                        text = json.dumps(env, ensure_ascii=False)
                    hub.last_produce = env
                if env.get("topic") == "input" and role != "gamehost":
                    await hub.to_layer("gamehost", text)
                await hub.to_browsers(text)
    finally:
        if hub.layers.get(role) is ws:
            del hub.layers[role]
            if role == "actions":
                hub.last_queue = None
                await hub.to_browsers(envelope("action-queue", {"items": []}))
        log.info("layer disconnected: %s", role)
        await hub.to_browsers(envelope("layers", hub.layer_status()))


async def rpc_endpoint(ws: WebSocket):
    await ws.accept()
    hub.rpc.add(ws)
    await ws.send_text(envelope("hello", {"serverTime": time.time()}))
    await ws.send_text(envelope("layers", hub.layer_status()))
    if hub.last_status:
        await ws.send_text(json.dumps(hub.last_status))
    if hub.last_scene:
        await ws.send_text(json.dumps(hub.last_scene))
    for cached in (hub.last_actions, hub.last_run, hub.last_queue, hub.last_exam_live, hub.last_produce):
        if cached:
            await ws.send_text(json.dumps(cached))
    try:
        while True:
            text = await ws.receive_text()
            try:
                env = json.loads(text)
            except ValueError:
                continue
            topic, payload = env.get("topic"), env.get("payload") or {}
            if topic == "ping":
                await ws.send_text(envelope("pong", {"t": payload.get("t"), "serverTime": time.time()}))
            elif topic == "input":
                payload["source"] = "human"
                out = envelope("input", payload)
                await hub.to_layer("gamehost", out)
                await hub.to_browsers(out)
            elif topic == "action":
                if not await hub.to_layer("actions", envelope("action", payload)):
                    await ws.send_text(envelope("error", {"message": "actions service is not connected"}))
            elif topic == "control":
                if not await hub.to_layer("gamehost", envelope("control", payload)):
                    await ws.send_text(envelope("error", {"message": "game host is not connected"}))
    except WebSocketDisconnect:
        pass
    finally:
        hub.rpc.discard(ws)


def _settings_param(raw: str | None) -> dict:
    try:
        v = json.loads(raw or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


async def media_endpoint(ws: WebSocket):
    """One viewer, one stream: the game host runs an encoder with this viewer's settings.

    In: ?s=<settings json> on connect; text {"settings": {...}} to change them; {"ack": ts} per frame.
    Out: text {"stream": id} first, then media frames. Close code 4000 means idle."""
    await ws.accept()
    sid = hub.next_stream
    hub.next_stream += 1
    client = MediaClient(ws, sid, _settings_param(ws.query_params.get("s")))
    hub.media[sid] = client
    await ws.send_text(json.dumps({"stream": sid}))
    await hub.to_layer("gamehost", envelope("stream-open", {"id": sid, "settings": client.settings}))

    async def pump():
        while True:
            data = await client.q.get()
            await ws.send_bytes(data)
            client.sent(data)

    task = asyncio.create_task(pump())
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if not msg.get("text"):
                continue
            try:
                body = json.loads(msg["text"])
            except ValueError:
                continue
            if not isinstance(body, dict):
                continue
            if "ack" in body:
                try:
                    client.ack(float(body["ack"]))
                except (TypeError, ValueError):
                    pass
            if isinstance(body.get("settings"), dict):
                client.settings.update(body["settings"])
                await hub.to_layer("gamehost", envelope("stream-settings", {"id": sid, "settings": body["settings"]}))
    finally:
        task.cancel()
        hub.media.pop(sid, None)
        await hub.to_layer("gamehost", envelope("stream-close", {"id": sid}))


async def frame_jpg(request: Request):
    if not hub.last_snapshot:
        return PlainTextResponse("no frame yet", status_code=404)
    return Response(hub.last_snapshot[MEDIA_HEADER.size:], media_type="image/jpeg")


async def open_url(request: Request):
    """The game's xdg-open shim posts here; browsers get the link instead of a window on the display."""
    if not is_local(request):
        return PlainTextResponse("forbidden", status_code=403)
    url = (await request.body()).decode(errors="replace").strip()
    if not url.startswith(("http://", "https://")):
        return PlainTextResponse("bad url", status_code=400)
    log.info("game opened %s", url)
    await hub.to_browsers(envelope("open-url", {"url": url}))
    return PlainTextResponse("ok")


async def scene_json(_req: Request):
    """The latest scene from perception: every element it recognised on screen."""
    return JSONResponse(hub.last_scene)


ZUKAN = CONFIG.data / "zukan"


async def zukan_json(_req: Request):
    """The P図鑑 catalogue from the last scrape (`zukan` action), or 404 before the first one."""
    f = ZUKAN / "zukan.json"
    if not f.is_file():
        return PlainTextResponse("no P図鑑 scrape yet", status_code=404)
    return FileResponse(f, media_type="application/json", headers={"Cache-Control": "no-cache"})


async def zukan_file(request: Request):
    """Icons and detail panels the catalogue points at, e.g. /zukan/icons/card/0001.png."""
    target = (ZUKAN / request.path_params["path"]).resolve()
    if target.suffix != ".png" or not target.is_file() or ZUKAN.resolve() not in target.parents:
        return PlainTextResponse("not found", status_code=404)
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


STATUS = CONFIG.data / "status"


async def statuses_json(_req: Request):
    """Exam statuses: official explanation segments and icon paths (tools/exam/status_icons.py); 404 before its first run."""
    f = STATUS / "status.json"
    if not f.is_file():
        return PlainTextResponse("no status catalogue yet", status_code=404)
    return FileResponse(f, media_type="application/json", headers={"Cache-Control": "no-cache"})


async def status_icon(request: Request):
    """A status icon the catalogue points at, e.g. /status/icons/ExamParameterBuff.png."""
    target = (STATUS / request.path_params["path"]).resolve()
    if target.suffix != ".png" or not target.is_file() or (STATUS / "icons").resolve() not in target.parents:
        return PlainTextResponse("not found", status_code=404)
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


DATA = CONFIG.data
ROAD = DATA / "road"


async def road_overview(_req: Request):
    """Aggregated アイドルへの道 progress across all idols and stages 1–27 (gk.gateway.roadweb)."""
    def _build():
        master_path = DATA / "master" / "road.json"
        mroad = master.load_road(master_path) if master_path.is_file() else None
        return roadweb.overview(ROAD, mroad)
    return JSONResponse(await asyncio.to_thread(_build), headers={"Cache-Control": "no-cache"})


async def lab_summary(_req: Request):
    """Read-only diagnostics summary: master pin/constants, rule DB, gakumas-bench, traces (gk.gateway.labweb)."""
    return JSONResponse(await asyncio.to_thread(labweb.summary, DATA), headers={"Cache-Control": "no-cache"})


async def host_status(request: Request):
    """Read-only host & systemd user unit diagnostics + optional allowlisted journal tail (gk.gateway.hostweb)."""
    unit = request.query_params.get("unit")
    if unit is not None:
        unit = unit.strip()
        if not unit:
            unit = None
        elif not hostweb.valid_unit(unit):
            return _bad(f"unknown unit: {unit!r}", 400)
    lines_raw = request.query_params.get("lines")
    lines = hostweb.DEFAULT_LOG_LINES
    if lines_raw is not None and lines_raw.strip():
        try:
            lines = int(lines_raw)
        except ValueError:
            return _bad("lines: an integer", 400)
        lines = max(1, min(hostweb.MAX_LOG_LINES, lines))
    payload = await asyncio.to_thread(
        hostweb.status,
        DATA,
        CONFIG.root,
        unit=unit,
        lines=lines,
        last_queue=hub.last_queue,
        layers=hub.layer_status(),
        last_status=hub.last_status,
    )
    return JSONResponse(payload, headers={"Cache-Control": "no-cache"})


async def produce_live(_req: Request):
    """The produce run the agent is playing (or last played), from gk-actions' `produce` bus topic."""
    env = hub.last_produce
    if env:
        live = await asyncio.to_thread(produceweb.with_weekly, DATA, env["payload"])
    else:
        live = await asyncio.to_thread(produceweb.latest_weekly, DATA)
    return JSONResponse(live, headers={"Cache-Control": "no-cache"})


async def produce_runs(_req: Request):
    """List persisted M4 produce runs from `$GK_DATA/produce/runs/*.json` (gk.gateway.produceweb)."""
    return JSONResponse(await asyncio.to_thread(produceweb.list_runs, DATA), headers={"Cache-Control": "no-cache"})


async def produce_run(request: Request):
    """Full produce run snapshot + parsed `.jsonl` event stream (gk.gateway.produceweb)."""
    run_id = request.path_params["run_id"]
    if not produceweb._valid_run_id(run_id):
        return _bad("invalid run_id", 400)
    detail = await asyncio.to_thread(produceweb.run_detail, DATA, run_id)
    if detail is None:
        return _bad("no such produce run", 404)
    return JSONResponse(detail, headers={"Cache-Control": "no-cache"})


async def memories_list(_req: Request):
    """Idols with a memory catalogue (gk.gateway.memweb.idols)."""
    return JSONResponse(await asyncio.to_thread(memweb.idols, ROAD), headers={"Cache-Control": "no-cache"})


async def memories_idol(request: Request):
    c = await asyncio.to_thread(memweb.catalogue, ROAD, request.path_params["idol"])
    if c is None:
        return PlainTextResponse("no catalogue for that idol", status_code=404)
    return JSONResponse(c, headers={"Cache-Control": "no-cache"})


async def memories_rankings(request: Request):
    try:
        top = max(1, min(500, int(request.query_params.get("top", memweb.TOP))))
    except ValueError:
        return _bad("top: an integer")
    r = await asyncio.to_thread(memweb.rankings, ROAD, request.path_params["idol"], top)
    if r is None:
        return PlainTextResponse("no catalogue for that idol", status_code=404)
    return JSONResponse(r, headers={"Cache-Control": "no-cache"})


async def memories_image(request: Request):
    """Memory thumbs and preview panels: /road/memories/<idol>/<key>.png, /road/memories/<idol>/preview/<key>.png."""
    target = memweb.image(ROAD, request.path_params["path"])
    if target is None:
        return PlainTextResponse("not found", status_code=404)
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


# ───────────────────────────── exam emulator ─────────────────────────────
# Game-free stage battles (gk.exam.stage). Sessions live in memory, least recently used dropped past 50.

EXAM_SESSIONS: collections.OrderedDict[str, tuple[asyncio.Lock, exam.Session]] = collections.OrderedDict()
EXAM_MAX_SESSIONS = 50


def _bad(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def _session(request: Request):
    sid = request.path_params["sid"]
    got = EXAM_SESSIONS.get(sid)
    if got is not None:
        EXAM_SESSIONS.move_to_end(sid)
    return got


async def exam_cards(_req: Request):
    try:
        return JSONResponse(await asyncio.to_thread(exam.card_list))
    except FileNotFoundError:
        return PlainTextResponse("no card rule DB (tools/exam/compile_rules.py)", status_code=404)


async def exam_rules(_req: Request):
    try:
        return JSONResponse(await asyncio.to_thread(exam.rule_db), headers={"Cache-Control": "no-cache"})
    except FileNotFoundError:
        return PlainTextResponse("no card rule DB (tools/exam/compile_rules.py)", status_code=404)


async def exam_stages(_req: Request):
    out = []
    d = exam.stages_dir()
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            c = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        out.append({"key": f.stem, "idol": c.get("idol"), "stage": c.get("stage"), "turns": len(c.get("turns") or []),
                    "deck_size": len(c.get("deck") or []), "saved": c.get("saved")})
    return JSONResponse(out)


async def exam_stage(request: Request):
    d = exam.stages_dir().resolve()
    f = (d / (request.path_params["key"] + ".json")).resolve()
    if f.parent != d or not f.is_file():
        return PlainTextResponse("not found", status_code=404)
    try:
        c = json.loads(f.read_text())
        c.update(exam.stage_turns(c))  # an old per-turn file comes back as {mults, turns: [type]}
        c["custom"], c["custom_effects"] = customs.as_lines(c.get("custom") or {})
    except (OSError, ValueError) as e:
        return _bad(f"bad stage file: {e}")
    return JSONResponse(c, headers={"Cache-Control": "no-cache"})


async def exam_new(request: Request):
    b = await _body(request)
    config, seed = b.get("config"), b.get("seed")
    if not isinstance(config, dict):
        return _bad("config: an object")
    if seed is not None and not isinstance(seed, int):
        return _bad("seed: an integer")
    try:
        config = await asyncio.to_thread(ensure_compiled, config)  # a hand-built or stale config
        s = await asyncio.to_thread(exam.Session, config, seed)
    except FileNotFoundError:
        return _bad("no card rule DB", 404)
    except (ValueError, TypeError, KeyError) as e:
        return _bad(f"bad config: {e}")
    EXAM_SESSIONS[s.id] = (asyncio.Lock(), s)
    while len(EXAM_SESSIONS) > EXAM_MAX_SESSIONS:
        EXAM_SESSIONS.popitem(last=False)
    return JSONResponse(s.view())


async def exam_get(request: Request):
    got = _session(request)
    if got is None:
        return _bad("no such session", 404)
    lock, s = got
    async with lock:
        return JSONResponse(s.view())


def _objective(b: dict) -> tuple[str | None, float | None]:
    """recommend / autoplay's optional {objective: mean | target | upside | safe, target: score}."""
    from gk.exam.search import OBJECTIVES
    obj, target = b.get("objective"), b.get("target")
    if obj is not None and obj not in OBJECTIVES:
        raise ValueError(f"objective: one of {', '.join(OBJECTIVES)}")
    if target is not None and (isinstance(target, bool) or not isinstance(target, (int, float))):
        raise ValueError("target: a score")
    return obj, target


def _budget(b: dict, default: float = 1.0) -> float:
    try:
        return max(0.05, min(5.0, float(b.get("budget", default))))
    except (TypeError, ValueError):
        return default


async def exam_op(request: Request):
    """play / undo / hand / stage / recommend / autoplay on one session; one at a time per session."""
    got = _session(request)
    if got is None:
        return _bad("no such session", 404)
    lock, s = got
    op = request.path_params["op"]
    b = await _body(request)
    async with lock:
        try:
            if op == "play":
                choice = b.get("choice")
                if choice is not None and (not isinstance(choice, list)
                                           or not all(c is None or isinstance(c, str) for c in choice)):
                    return _bad("choice: a list of card names (null for none)")
                s.play(b.get("action"), choice)
            elif op == "undo":
                s.undo()
            elif op == "hand":
                names = b.get("names")
                if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                    return _bad("names: a list of card names")
                s.set_hand(names)
            elif op == "stage":
                mults, turns = b.get("mults"), b.get("turns")
                if mults is not None and not isinstance(mults, dict):
                    return _bad("mults: {vo, da, vi}")
                s.set_stage(mults, turns)
            elif op == "recommend":
                obj, target = _objective(b)
                return JSONResponse(await asyncio.to_thread(s.recommend, _budget(b), True, obj, target))
            elif op == "autoplay":
                obj, target = _objective(b)
                await asyncio.to_thread(s.autoplay, _budget(b), objective=obj, target=target)
            else:
                return _bad("unknown operation", 404)
        except ValueError as e:
            return _bad(str(e))
        return JSONResponse(s.view())


# ───────────────────────────── road traces ─────────────────────────────
# The road agent's battle traces (gk.exam.traces), read-only: the list, the rows, and a replay in the engine.

def _trace_error(e: traces.TraceError) -> JSONResponse:
    return JSONResponse({"error": str(e), **({"config": e.info} if e.info else {})}, status_code=e.code)


def _trace_key(b: dict) -> str | None:
    k = b.get("config")
    return k if isinstance(k, str) and k else None


async def road_traces(_req: Request):
    return JSONResponse(await asyncio.to_thread(traces.listing, traces.traces_dir()),
                        headers={"Cache-Control": "no-cache"})


async def road_trace(request: Request):
    d = traces.traces_dir()
    p = traces.find(d, request.path_params["name"])
    if p is None:
        return _bad("no such trace", 404)
    rows, marks = await asyncio.to_thread(traces.read_file, p)
    return JSONResponse({"name": p.name, "summary": traces.summarize(p, rows, marks), "rows": rows, "marks": marks},
                        headers={"Cache-Control": "no-cache"})


async def road_trace_replay(request: Request):
    b = await _body(request)
    try:
        r = await asyncio.to_thread(traces.replay_trace, traces.traces_dir(), exam.stages_dir(),
                                    request.path_params["name"], _trace_key(b))
    except traces.TraceError as e:
        return _trace_error(e)
    except FileNotFoundError:
        return _bad("no card rule DB", 404)
    return JSONResponse(r)


async def road_trace_session(request: Request):
    b = await _body(request)
    step = b.get("step")
    if not isinstance(step, int) or isinstance(step, bool):
        return _bad("step: an integer")
    try:
        s = await asyncio.to_thread(traces.session_at, traces.traces_dir(), exam.stages_dir(),
                                    request.path_params["name"], step, _trace_key(b))
    except traces.TraceError as e:
        return _trace_error(e)
    except FileNotFoundError:
        return _bad("no card rule DB", 404)
    EXAM_SESSIONS[s.id] = (asyncio.Lock(), s)
    while len(EXAM_SESSIONS) > EXAM_MAX_SESSIONS:
        EXAM_SESSIONS.popitem(last=False)
    config = dict(s.config)   # the web console reads `custom` as lines (exam_stage)
    config["custom"], config["custom_effects"] = customs.as_lines(config.get("custom") or {})
    return JSONResponse({**s.view(), "config": config})


# gakumas-bench problems (gk.exam.gbench): fetched from gakumas.wiki once, on the first request for a set (or by
# tools/exam/gbench.py fetch), then served from $GK_DATA/gbench/. Evaluation only; the road agent never reads it.
GBENCH_LOCK = asyncio.Lock()


async def gbench_sets(_req: Request):
    return JSONResponse(await asyncio.to_thread(gbench.sets), headers={"Cache-Control": "no-cache"})


async def _gbench_cached(set_name: str) -> JSONResponse | None:
    """Fetch a set that is not cached yet (one fetch at a time); a JSON error response when that fails."""
    if set_name not in gbench.SETS:
        return _bad(f"unknown set {set_name!r}", 404)
    if gbench.load(set_name) is not None:
        return None
    async with GBENCH_LOCK:
        if gbench.load(set_name) is None:
            try:
                await asyncio.to_thread(gbench.fetch, set_name, log.info)
            except (OSError, ValueError) as e:
                return _bad(f"fetching {set_name} from {gbench.SERVER} failed: {e}", 502)
    return None


async def gbench_set(request: Request):
    set_name = request.path_params["set"]
    if (err := await _gbench_cached(set_name)) is not None:
        return err
    return JSONResponse(await asyncio.to_thread(gbench.summary, set_name), headers={"Cache-Control": "no-cache"})


async def gbench_problem(request: Request):
    set_name, pid = request.path_params["set"], request.path_params["id"]
    try:
        slot = int(request.query_params.get("slot", "0"))
    except ValueError:
        return _bad("slot: an integer 0–31")
    if (err := await _gbench_cached(set_name)) is not None:
        return err
    conv = await asyncio.to_thread(gbench.problem, set_name, pid, slot)
    if conv is None:
        return _bad(f"no problem {pid} in {set_name}", 404)
    if conv["config"] is None:
        return JSONResponse({"error": "not convertible", "reasons": conv["reasons"]}, status_code=409)
    c = conv["config"]
    c.update(exam.stage_turns(c))
    return JSONResponse(c, headers={"Cache-Control": "no-cache"})


async def exam_live(_req: Request):
    """The real battle the agent is playing (or last played), in the emulator's shapes (gk.exam.live)."""
    env = hub.last_exam_live
    return JSONResponse(env["payload"] if env else live.idle(), headers={"Cache-Control": "no-cache"})


async def status_json(request: Request):
    return JSONResponse({"layers": hub.layer_status(), "status": hub.last_status})


async def actions_queue_get(_req: Request):
    """Pending action jobs from gk-actions' latest `action-queue` broadcast."""
    env = hub.last_queue
    payload = env.get("payload") if isinstance(env, dict) and isinstance(env.get("payload"), dict) else {"items": []}
    return JSONResponse(payload, headers={"Cache-Control": "no-cache"})


async def actions_queue_add(request: Request):
    """Enqueue a procedure (or start immediately if idle) via the actions bus."""
    b = await _body(request)
    proc = b.get("proc")
    if not isinstance(proc, str) or not proc.strip():
        return _bad("proc: a procedure id")
    args = b.get("args", {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return _bad("args: an object")
    if not await hub.to_layer("actions", envelope("action", {"queue_add": proc.strip(), "args": args})):
        return _bad("actions service is not connected", 503)
    return JSONResponse({"ok": True, "proc": proc.strip(), "args": args})


async def actions_queue_remove(request: Request):
    """Remove a single queued item by id without affecting any active run."""
    item_id = request.path_params["item_id"]
    if not await hub.to_layer("actions", envelope("action", {"queue_remove": item_id})):
        return _bad("actions service is not connected", 503)
    return JSONResponse({"ok": True, "id": item_id})


async def actions_queue_clear(_req: Request):
    """Clear all pending queued items without killing the active run."""
    if not await hub.to_layer("actions", envelope("action", {"queue_clear": True})):
        return _bad("actions service is not connected", 503)
    return JSONResponse({"ok": True})


async def spa(request: Request):
    rel = request.path_params.get("path", "")
    target = (WEB_DIST / rel).resolve()
    if rel and target.is_file() and WEB_DIST.resolve() in target.parents:
        return FileResponse(target)
    index = WEB_DIST / "index.html"
    if not index.exists():
        return PlainTextResponse("web UI not built: run `pnpm build` in web/", status_code=503)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(hub.congestion_loop())
    yield
    task.cancel()


app = Starlette(
    lifespan=lifespan,
    routes=[
        WebSocketRoute("/ws/bus", bus_endpoint),
        WebSocketRoute("/ws/rpc", rpc_endpoint),
        WebSocketRoute("/ws/media", media_endpoint),
        Route("/api/frame.jpg", frame_jpg),
        Route("/api/status", status_json),
        Route("/api/scene", scene_json),
        Route("/api/actions/queue", actions_queue_get, methods=["GET"]),
        Route("/api/actions/queue", actions_queue_add, methods=["POST"]),
        Route("/api/actions/queue", actions_queue_clear, methods=["DELETE"]),
        Route("/api/actions/queue/{item_id}", actions_queue_remove, methods=["DELETE"]),
        Route("/api/open-url", open_url, methods=["POST"]),
        Route("/api/zukan", zukan_json),
        Route("/zukan/{path:path}", zukan_file),
        Route("/api/statuses", statuses_json),
        Route("/status/{path:path}", status_icon),
        Route("/api/memories", memories_list),
        Route("/api/memories/{idol}", memories_idol),
        Route("/api/memories/{idol}/rankings", memories_rankings),
        Route("/road/memories/{path:path}", memories_image),
        Route("/api/exam/cards", exam_cards),
        Route("/api/exam/rules", exam_rules),
        Route("/api/exam/stages", exam_stages),
        Route("/api/exam/stages/{key}", exam_stage),
        Route("/api/exam/live", exam_live),
        Route("/api/exam/gbench", gbench_sets),
        Route("/api/exam/gbench/{set}", gbench_set),
        Route("/api/exam/gbench/{set}/{id}", gbench_problem),
        Route("/api/exam/sessions", exam_new, methods=["POST"]),
        Route("/api/exam/sessions/{sid}", exam_get),
        Route("/api/exam/sessions/{sid}/{op}", exam_op, methods=["POST"]),
        Route("/api/road/overview", road_overview),
        Route("/api/lab/summary", lab_summary),
        Route("/api/host/status", host_status),
        Route("/api/produce/live", produce_live),
        Route("/api/produce/runs", produce_runs),
        Route("/api/produce/runs/{run_id}", produce_run),
        Route("/api/road/traces", road_traces),
        Route("/api/road/traces/{name}", road_trace),
        Route("/api/road/traces/{name}/replay", road_trace_replay, methods=["POST"]),
        Route("/api/road/traces/{name}/session", road_trace_session, methods=["POST"]),
        Route("/{path:path}", spa),
    ]
)


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    log.info("gateway on http://%s:%d", CONFIG.gateway_host, CONFIG.gateway_port)
    uvicorn.run(app, host=CONFIG.gateway_host, port=CONFIG.gateway_port, log_level="warning",
                ws_max_size=64 * 1024 * 1024, ws_per_message_deflate=False,
                ws_ping_interval=WS_PING_INTERVAL, ws_ping_timeout=WS_PING_TIMEOUT)


if __name__ == "__main__":
    main()
