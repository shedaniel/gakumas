import { useCallback, useEffect, useRef, useState } from "react";
import { ExamLive } from "./exam";
import { ProduceLive } from "./produce";
import {
  parseInMessage,
  type ActionQueueItem,
  type ActionRun,
  type BusInput,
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
  queue: ActionQueueItem[];
  runAction: (id: string, args: Record<string, string>) => void;
  queueAction: (id: string, args: Record<string, string>) => void;
  removeQueuedAction: (itemId: string) => void;
  clearActionQueue: () => void;
  cancelAction: (clearQueue?: boolean) => void;
  log: LogRow[];
  clockOffset: number; // server time minus local time, seconds
  link: string | null;
  dismissLink: () => void;
  sendInput: (ev: InputEvent) => void;
  sendControl: (c: ControlAction) => void;
  /** Calls `fn` with every input a procedure sends; returns the unsubscribe. */
  onActionInput: (fn: (p: BusInput) => void) => () => void;
  /** The real battle the agent is playing or last played (the `exam-live` push, replayed on connect). */
  examLive: ExamLive | null;
  setExamLive: (v: ExamLive) => void;
  /** The produce run the agent is playing or last played (the `produce` push, replayed on connect). */
  produceLive: ProduceLive | null;
  setProduceLive: (v: ProduceLive) => void;
};

function wsUrl(path: string) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}

const MAX_LOG = 200;
/** Action input further apart than this starts a new Audit log row. */
const ACTION_ROW_GAP = 5;
const ACTION_KINDS = ["tap", "down", "up", "wheel", "key", "text"] as const;

/** One Audit log row standing for a run of consecutive action input. */
type ActionRow = { id: number; at: number; counts: Partial<Record<BusInput["kind"], number>>; last: string };

function actionDetail(a: ActionRow) {
  const counts = ACTION_KINDS.flatMap((k) => (a.counts[k] ? [`${k} ×${a.counts[k]}`] : []));
  return [...counts, a.last].filter(Boolean).join(" · ");
}

type OutTopic = "input" | "control" | "action";
type OutPayload =
  | InputEvent
  | ControlAction
  | { run: string; args: Record<string, string> }
  | { queue_add: string; args: Record<string, string> }
  | { queue_remove: string }
  | { queue_clear: true }
  | { cancel: true; clear_queue?: boolean };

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
  const [queue, setQueue] = useState<ActionQueueItem[]>([]);
  const [examLive, setExamLive] = useState<ExamLive | null>(null);
  const [produceLive, setProduceLive] = useState<ProduceLive | null>(null);
  const loggedUntil = useRef(0);
  const wsRef = useRef<WebSocket | null>(null);
  const logId = useRef(0);
  const lastGameState = useRef<string | null>(null);
  const actionRow = useRef<ActionRow | null>(null);
  const actionListeners = useRef(new Set<(p: BusInput) => void>());

  const addLog = useCallback((topic: string, detail: string, source = "", ts = Date.now() / 1000) => {
    const row = { id: ++logId.current, ts, topic, detail, source };
    setLog((prev) => [row, ...prev].slice(0, MAX_LOG));
  }, []);

  /** Folds action input into one row that moves to the top and counts up, so a scrape doesn't flood the log. */
  const logActionInput = useCallback((p: BusInput, ts: number) => {
    let a = actionRow.current;
    if (!a || ts - a.at > ACTION_ROW_GAP) a = actionRow.current = { id: ++logId.current, at: ts, counts: {}, last: "" };
    a.at = ts;
    a.counts[p.kind] = (a.counts[p.kind] ?? 0) + 1;
    if (p.kind === "key") a.last = p.key;
    else if (p.kind === "text") a.last = p.text;
    else if (p.x !== undefined && p.y !== undefined) a.last = `${p.x.toFixed(3)}, ${p.y.toFixed(3)}`;
    const row = { id: a.id, ts, topic: "input", detail: actionDetail(a), source: "action" };
    setLog((prev) => [row, ...prev.filter((r) => r.id !== row.id)].slice(0, MAX_LOG));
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
            if (r.state !== "running") actionRow.current = null;
            // Each report repeats the run's recent steps; log only the ones not seen yet.
            for (const s of r.steps) {
              if (s.ts <= loggedUntil.current) continue;
              loggedUntil.current = s.ts;
              if (s.kind !== "info") addLog("action", s.text, r.label, s.ts);
            }
            break;
          }
          case "action-queue":
            setQueue(env.payload.items);
            break;
          case "scene":
            setScene(env.payload);
            break;
          case "exam-live": {
            const r = ExamLive.safeParse(env.payload);
            if (r.success) setExamLive(r.data);
            break;
          }
          case "produce": {
            const r = ProduceLive.safeParse(env.payload);
            if (r.success) setProduceLive(r.data);
            break;
          }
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
            if (p.source === "action") {
              for (const fn of actionListeners.current) fn(p);
              if (p.kind !== "move") logActionInput(p, env.ts);
              break;
            }
            actionRow.current = null;
            if (p.kind === "move") break;
            const where =
              p.kind === "key"
                ? p.key
                : p.kind === "text"
                  ? p.text
                  : p.kind === "wheel"
                    ? String(p.dy)
                    : `${p.x.toFixed(3)}, ${p.y.toFixed(3)}`;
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
  }, [addLog, logActionInput]);

  const send = useCallback((topic: OutTopic, payload: OutPayload) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ topic, payload }));
  }, []);

  const sendInput = useCallback((ev: InputEvent) => send("input", ev), [send]);
  const runAction = useCallback(
    (id: string, args: Record<string, string>) => send("action", { run: id, args }),
    [send],
  );
  const queueAction = useCallback(
    (id: string, args: Record<string, string>) => send("action", { queue_add: id, args }),
    [send],
  );
  const removeQueuedAction = useCallback(
    (itemId: string) => send("action", { queue_remove: itemId }),
    [send],
  );
  const clearActionQueue = useCallback(() => send("action", { queue_clear: true }), [send]);
  const cancelAction = useCallback(
    (clearQueue = false) => send("action", clearQueue ? { cancel: true, clear_queue: true } : { cancel: true }),
    [send],
  );
  const sendControl = useCallback(
    (c: ControlAction) => {
      send("control", c);
      addLog("control", c.action, "human");
    },
    [send, addLog],
  );

  const dismissLink = useCallback(() => setLink(null), []);
  const onActionInput = useCallback((fn: (p: BusInput) => void) => {
    actionListeners.current.add(fn);
    return () => void actionListeners.current.delete(fn);
  }, []);

  return {
    connected,
    status,
    layers,
    scene,
    procedures,
    run,
    queue,
    runAction,
    queueAction,
    removeQueuedAction,
    clearActionQueue,
    cancelAction,
    log,
    clockOffset,
    link,
    dismissLink,
    sendInput,
    sendControl,
    onActionInput,
    examLive,
    setExamLive,
    produceLive,
    setProduceLive,
  };
}
