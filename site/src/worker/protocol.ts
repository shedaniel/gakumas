import type {
  BoxV1ValidationReport,
  SearchLoadoutRequest,
  SearchReport,
} from "../lib/types.ts";

export type EnginePhase = "idle" | "loading" | "ready" | "unavailable" | "error";

export interface EngineStatus {
  phase: EnginePhase;
  version?: string;
  hasModel?: boolean;
  message?: string;
}

export type WorkerRequest =
  | {
      id: number;
      type: "init";
      wasmJsUrl: string;
      bundleUrl: string;
      modelUrl?: string;
    }
  | {
      id: number;
      type: "validate_box_v1";
      boxJson: string;
    }
  | {
      id: number;
      type: "search_loadout_box_v1";
      boxJson: string;
      request: SearchLoadoutRequest;
    };

export type WorkerResponse =
  | {
      id: number;
      type: "status";
      status: EngineStatus;
    }
  | {
      id: number;
      type: "validate_result";
      report: BoxV1ValidationReport;
    }
  | {
      id: number;
      type: "search_result";
      report: SearchReport;
      elapsedMs: number;
    }
  | {
      id: number;
      type: "error";
      error: string;
    };
