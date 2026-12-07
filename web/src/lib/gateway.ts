import { useCallback, useEffect, useRef, useState } from "react";
import {
  parseInMessage,
  type ActionRun,
  type ControlAction,
  type HostStatus,
  type InputEvent,
  type Procedure,
  type Scene,
} from "./proto";

export type LogRow = { id: number; ts: number; topic: string; detail: string; source: string };

export type Gateway = {
  connected: boolean;
  status: HostStatus | null;
  layers: Record<string, boolean>;
  scene: Scene | null;
  procedures: Procedure[];
  run: ActionRun | null;
  runAction: (id: string) => void;
  cancelAction: () => void;
  log: LogRow[];
  clockOffset: number; // server time minus local time, seconds
  link: string | null;
  dismissLink: () => void;
  sendInput: (ev: InputEvent) => void;
  sendControl: (c: ControlAction) => void;
};

function wsUrl(path: string) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}

const MAX_LOG = 200;

type OutTopic = "input" | "control" | "action";
type OutPayload = InputEvent | ControlAction | { run: string } | { cancel: true };

export function useGateway(): Gateway {
  const [connected, setConnected] = useState(false);
  const [status, setStatus] = useState<HostStatus | null>(null);
  const [layers, setLayers] = useState<Record<string, boolean>>({});
  const [log, setLog] = useState<LogRow[]>([]);
  const [clockOffset, setClockOffset] = useState(0);
  const [link, setLink] = useState<string | null>(null);
  const [scene, setScene] = useState<Scene | null>(null);
  const [procedures, setProcedures] = useState<Procedure[]>([]);
  const [run, setRun] = useState<ActionRun | null>(null);
  const loggedUntil = useRef(0);
  const wsRef = useRef<WebSocket | null>(null);
  const logId = useRef(0);
  const lastGameState = useRef<string | null>(null);

  const addLog = useCallback((topic: string, detail: string, source = "", ts = Date.now() / 1000) => {
    const row = { id: ++logId.current, ts, topic, detail, source };
    setLog((prev) => [row, ...prev].slice(0, MAX_LOG));
  }, []);

  useEffect(() => {
    let stopped = false;
    let retry: number | undefined;
    let pinger: number | undefined;

    const connect = () => {
      const ws = new WebSocket(wsUrl("/ws/rpc"));
      wsRef.current = ws;
      ws.onopen = () => {
        setConnected(true);
        const ping = () => ws.send(JSON.stringify({ topic: "ping", payload: { t: Date.now() / 1000 } }));
        ping();
        pinger = window.setInterval(ping, 10_000);
      };
      ws.onmessage = (e) => {
        const env = parseInMessage(String(e.data));
        if (!env) return;
        switch (env.topic) {
          case "status": {
            const s = env.payload;
            setStatus(s);
            if (s.game.state !== lastGameState.current) {
              if (lastGameState.current !== null || s.game.state !== "stopped") {
                addLog("game", s.game.state + (s.game.lastExit && s.game.state !== "running" ? ` (${s.game.lastExit})` : ""), "", env.ts);
              }
              lastGameState.current = s.game.state;
            }
            break;
          }
          case "actions":
            setProcedures(env.payload.procedures);
            break;
          case "action-run": {
            const r = env.payload;
            setRun(r);
            // Each report repeats the run's recent steps; log only the ones not seen yet.
            for (const s of r.steps) {
              if (s.ts <= loggedUntil.current) continue;
              loggedUntil.current = s.ts;
              if (s.kind !== "info") addLog("action", s.text, r.label, s.ts);
            }
            break;
          }
          case "scene":
            setScene(env.payload);
            break;
          case "layers":
            setLayers(env.payload);
            break;
          case "pong": {
            const now = Date.now() / 1000;
            const rtt = now - env.payload.t;
            setClockOffset(env.payload.serverTime - (env.payload.t + rtt / 2));
            break;
          }
          case "input": {
            const p = env.payload;
            if (p.kind === "move") break;
            const where =
              p.kind === "key" ? p.key : p.kind === "wheel" ? String(p.dy) : `${p.x.toFixed(3)}, ${p.y.toFixed(3)}`;
            addLog("input", `${p.kind} ${where}`, p.source ?? "", env.ts);
            break;
          }
          case "open-url":
            setLink(env.payload.url);
            addLog("link", env.payload.url, "game", env.ts);
            break;
          case "error":
            addLog("error", env.payload.message, "", env.ts);
            break;
        }
      };
      ws.onclose = () => {
        setConnected(false);
        window.clearInterval(pinger);
        if (!stopped) retry = window.setTimeout(connect, 1500);
      };
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(retry);
      window.clearInterval(pinger);
      wsRef.current?.close();
    };
  }, [addLog]);

  const send = useCallback((topic: OutTopic, payload: OutPayload) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ topic, payload }));
  }, []);

  const sendInput = useCallback((ev: InputEvent) => send("input", ev), [send]);
  const runAction = useCallback((id: string) => send("action", { run: id }), [send]);
  const cancelAction = useCallback(() => send("action", { cancel: true }), [send]);
  const sendControl = useCallback(
    (c: ControlAction) => {
      send("control", c);
      addLog("control", c.action, "human");
    },
    [send, addLog],
  );

  const dismissLink = useCallback(() => setLink(null), []);

  return { connected, status, layers, scene, procedures, run, runAction, cancelAction, log, clockOffset, link, dismissLink, sendInput, sendControl };
}
