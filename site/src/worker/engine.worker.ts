/// <reference lib="webworker" />

import { buildStructuralReport, parseBoxV1Json } from "../lib/boxV1.ts";
import type { BoxV1ValidationReport, SearchReport } from "../lib/types.ts";
import type { EngineStatus, WorkerRequest, WorkerResponse } from "./protocol.ts";

interface WasmGkEngine {
  version(): string;
  validate_box_v1(boxJson: string): string;
  search_loadout_box_v1(boxJson: string, requestJson: string): string;
}

interface WasmModuleExports {
  default: (moduleOrPath?: string | URL | RequestInfo | BufferSource) => Promise<unknown>;
  GkEngine: new (bundleJson: string, qModelBytes?: Uint8Array) => WasmGkEngine;
}

let engine: WasmGkEngine | null = null;
let currentStatus: EngineStatus = { phase: "idle" };

function post(msg: WorkerResponse): void {
  self.postMessage(msg);
}

async function fetchTextIfPresent(url: string): Promise<string | null> {
  const res = await fetch(url, { cache: "no-cache" });
  if (!res.ok) return null;
  const ct = res.headers.get("content-type") ?? "";
  if (ct.includes("text/html")) return null;
  return res.text();
}

async function fetchBytesIfPresent(url: string): Promise<Uint8Array | undefined> {
  try {
    const res = await fetch(url, { cache: "no-cache" });
    if (!res.ok) return undefined;
    const ct = res.headers.get("content-type") ?? "";
    if (ct.includes("text/html")) return undefined;
    return new Uint8Array(await res.arrayBuffer());
  } catch {
    return undefined;
  }
}

async function initEngine(
  id: number,
  wasmJsUrl: string,
  bundleUrl: string,
  modelUrl?: string
): Promise<void> {
  currentStatus = { phase: "loading", message: "Loading gk-wasm WebAssembly engine..." };
  post({ id, type: "status", status: currentStatus });

  let mod: WasmModuleExports;
  try {
    // Check that the static JS glue exists before dynamic import so missing artifacts report cleanly.
    const probe = await fetch(wasmJsUrl, { method: "HEAD", cache: "no-cache" });
    if (!probe.ok || (probe.headers.get("content-type") ?? "").includes("text/html")) {
      currentStatus = {
        phase: "unavailable",
        message:
          "WASM artifact not found at public/wasm/gk_wasm.js. Build with `bash site/scripts/build_wasm.sh` to enable in-browser loadout search.",
      };
      post({ id, type: "status", status: currentStatus });
      return;
    }
    mod = (await import(/* @vite-ignore */ wasmJsUrl)) as WasmModuleExports;
    await mod.default();
  } catch (err) {
    currentStatus = {
      phase: "unavailable",
      message: `WASM module could not be loaded (${String(err)}). Build with \`bash site/scripts/build_wasm.sh\`.`,
    };
    post({ id, type: "status", status: currentStatus });
    return;
  }

  const bundleJson = await fetchTextIfPresent(bundleUrl);
  if (!bundleJson) {
    currentStatus = {
      phase: "unavailable",
      message:
        "gk-wasm loaded, but masterdata bundle public/wasm/bundle.json is missing. Export the static masterdata bundle alongside gk_wasm_bg.wasm.",
    };
    post({ id, type: "status", status: currentStatus });
    return;
  }

  const modelBytes = modelUrl ? await fetchBytesIfPresent(modelUrl) : undefined;

  try {
    engine = new mod.GkEngine(bundleJson, modelBytes);
    currentStatus = {
      phase: "ready",
      version: engine.version(),
      hasModel: Boolean(modelBytes && modelBytes.byteLength > 0),
      message: "gk-wasm engine ready (100% client-side)",
    };
    post({ id, type: "status", status: currentStatus });
  } catch (err) {
    engine = null;
    currentStatus = {
      phase: "error",
      message: `Failed to initialize GkEngine: ${String(err)}`,
    };
    post({ id, type: "status", status: currentStatus });
  }
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
  const req = event.data;

  try {
    if (req.type === "init") {
      await initEngine(req.id, req.wasmJsUrl, req.bundleUrl, req.modelUrl);
      return;
    }

    if (req.type === "validate_box_v1") {
      if (engine) {
        const raw = engine.validate_box_v1(req.boxJson);
        const report = JSON.parse(raw) as BoxV1ValidationReport;
        report.source = "wasm";
        post({ id: req.id, type: "validate_result", report });
      } else {
        const box = parseBoxV1Json(req.boxJson);
        post({ id: req.id, type: "validate_result", report: buildStructuralReport(box) });
      }
      return;
    }

    if (req.type === "search_loadout_box_v1") {
      if (!engine) {
        post({
          id: req.id,
          type: "error",
          error:
            currentStatus.message ??
            "WASM engine is not ready. Build `public/wasm/gk_wasm.js` via `bash site/scripts/build_wasm.sh`.",
        });
        return;
      }
      const t0 = performance.now();
      const raw = engine.search_loadout_box_v1(req.boxJson, JSON.stringify(req.request));
      const report = JSON.parse(raw) as SearchReport;
      post({
        id: req.id,
        type: "search_result",
        report,
        elapsedMs: Math.round(performance.now() - t0),
      });
    }
  } catch (err) {
    post({
      id: req.id,
      type: "error",
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
