import { useCallback, useEffect, useRef, useState } from "react";
import type {
  BoxV1ValidationReport,
  SearchLoadoutRequest,
  SearchReport,
} from "../lib/types.ts";
import type { EngineStatus, WorkerRequest, WorkerResponse } from "./protocol.ts";

type DistributiveOmit<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never;
type WorkerRequestBody = DistributiveOmit<WorkerRequest, "id">;

interface PendingCall {
  resolve: (value: WorkerResponse) => void;
  reject: (err: Error) => void;
}

export function useEngineWorker() {
  const workerRef = useRef<Worker | null>(null);
  const nextIdRef = useRef(1);
  const pendingRef = useRef<Map<number, PendingCall>>(new Map());
  const [status, setStatus] = useState<EngineStatus>({ phase: "idle" });

  const spawnWorker = useCallback(() => {
    workerRef.current?.terminate();
    for (const [, pending] of pendingRef.current) {
      pending.reject(new Error("Worker restarted"));
    }
    pendingRef.current.clear();

    const worker = new Worker(new URL("./engine.worker.ts", import.meta.url), {
      type: "module",
    });

    worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
      const msg = event.data;
      if (msg.type === "status") {
        setStatus(msg.status);
      }
      const pending = pendingRef.current.get(msg.id);
      if (pending) {
        if (msg.type === "status" && msg.status.phase === "loading") {
          return;
        }
        pendingRef.current.delete(msg.id);
        if (msg.type === "error") {
          pending.reject(new Error(msg.error));
        } else {
          pending.resolve(msg);
        }
      }
    };

    worker.onerror = (event) => {
      setStatus({ phase: "error", message: event.message || "Web Worker error" });
      for (const [, pending] of pendingRef.current) {
        pending.reject(new Error(event.message || "Web Worker error"));
      }
      pendingRef.current.clear();
    };

    workerRef.current = worker;

    const id = nextIdRef.current++;
    const base = document.baseURI;
    worker.postMessage({
      id,
      type: "init",
      wasmJsUrl: new URL("./wasm/gk_wasm.js", base).href,
      bundleUrl: new URL("./wasm/bundle.json", base).href,
      modelUrl: new URL("./wasm/q_v2.npz", base).href,
    } satisfies WorkerRequest);
  }, []);

  useEffect(() => {
    spawnWorker();
    return () => {
      workerRef.current?.terminate();
      workerRef.current = null;
    };
  }, [spawnWorker]);

  const send = useCallback((req: WorkerRequestBody): Promise<WorkerResponse> => {
    const worker = workerRef.current;
    if (!worker) {
      return Promise.reject(new Error("Engine worker is not running"));
    }
    const id = nextIdRef.current++;
    return new Promise((resolve, reject) => {
      pendingRef.current.set(id, { resolve, reject });
      worker.postMessage({ ...req, id } as WorkerRequest);
    });
  }, []);

  const validateBoxV1 = useCallback(
    async (boxJson: string): Promise<BoxV1ValidationReport> => {
      const res = await send({ type: "validate_box_v1", boxJson });
      if (res.type !== "validate_result") {
        throw new Error(`Unexpected worker response: ${res.type}`);
      }
      return res.report;
    },
    [send]
  );

  const searchLoadout = useCallback(
    async (
      boxJson: string,
      request: SearchLoadoutRequest
    ): Promise<{ report: SearchReport; elapsedMs: number }> => {
      const res = await send({ type: "search_loadout_box_v1", boxJson, request });
      if (res.type !== "search_result") {
        throw new Error(`Unexpected worker response: ${res.type}`);
      }
      return { report: res.report, elapsedMs: res.elapsedMs };
    },
    [send]
  );

  return {
    status,
    validateBoxV1,
    searchLoadout,
    restart: spawnWorker,
  };
}
