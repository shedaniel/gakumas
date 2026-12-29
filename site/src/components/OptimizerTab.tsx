import { useEffect, useMemo, useState, type DragEvent } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  FileUp,
  Link2,
  Loader2,
  Play,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import {
  buildStructuralReport,
  decodeBoxV1Fragment,
  parseBoxV1Json,
  summarizeMemoriesByPlan,
} from "../lib/boxV1.ts";
import { deltaToneClass, fmtEval, fmtPct, fmtSignedDelta } from "../lib/format.ts";
import type {
  BoxV1,
  BoxV1ValidationReport,
  IdolEntry,
  SearchLoadoutRequest,
  SearchReport,
} from "../lib/types.ts";
import type { EngineStatus } from "../worker/protocol.ts";

interface OptimizerTabProps {
  idolsCatalog: IdolEntry[];
  importedBox: BoxV1 | null;
  importedBoxJson: string | null;
  importSource: string | null;
  validationReport: BoxV1ValidationReport | null;
  importError: string | null;
  engineStatus: EngineStatus;
  onImportBox: (box: BoxV1, rawJson: string, source: string) => Promise<void>;
  onClearBox: () => void;
  onRunSearch: (
    boxJson: string,
    request: SearchLoadoutRequest
  ) => Promise<{ report: SearchReport; elapsedMs: number }>;
}

export function OptimizerTab({
  idolsCatalog,
  importedBox,
  importedBoxJson,
  importSource,
  validationReport,
  importError,
  engineStatus,
  onImportBox,
  onClearBox,
  onRunSearch,
}: OptimizerTabProps) {
  const [pasteText, setPasteText] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const [targetIdol, setTargetIdol] = useState(() => idolsCatalog[0]?.full_name ?? "");
  const [fastMode, setFastMode] = useState(true);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchResult, setSearchResult] = useState<{
    report: SearchReport;
    elapsedMs: number;
  } | null>(null);

  useEffect(() => {
    if (idolsCatalog.length === 0) return;
    setTargetIdol((cur) => {
      if (cur && idolsCatalog.some((i) => i.full_name === cur)) {
        return cur;
      }
      return idolsCatalog[0].full_name;
    });
  }, [idolsCatalog]);

  const memByPlan = useMemo(
    () => (importedBox ? summarizeMemoriesByPlan(importedBox) : null),
    [importedBox]
  );

  const effectiveReport = useMemo(() => {
    if (validationReport) return validationReport;
    return importedBox ? buildStructuralReport(importedBox) : null;
  }, [validationReport, importedBox]);

  const handlePasteImport = async () => {
    const trimmed = pasteText.trim();
    if (!trimmed) return;
    setLocalError(null);
    setSearchResult(null);
    try {
      const box = trimmed.startsWith("{")
        ? parseBoxV1Json(trimmed)
        : await decodeBoxV1Fragment(trimmed);
      await onImportBox(box, JSON.stringify(box), "Pasted share string");
      setPasteText("");
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleFile = async (file: File) => {
    setLocalError(null);
    setSearchResult(null);
    try {
      const text = await file.text();
      const box = text.trim().startsWith("{")
        ? parseBoxV1Json(text)
        : await decodeBoxV1Fragment(text);
      await onImportBox(box, JSON.stringify(box), `File: ${file.name}`);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDrop = async (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) {
      await handleFile(file);
    }
  };

  const handleRunSearch = async () => {
    if (!importedBoxJson || !targetIdol.trim()) return;
    setSearching(true);
    setSearchError(null);
    try {
      const req: SearchLoadoutRequest = {
        config: {
          idol: targetIdol.trim(),
          deals: fastMode ? 1 : 2,
          exam_rollouts: fastMode ? 8 : 16,
          lesson_rollouts: fastMode ? 4 : 8,
        },
        options: {
          first_rung_runs: fastMode ? 4 : 6,
          rungs: fastMode ? 2 : 3,
          swap_rounds: fastMode ? 0 : 1,
          confirm_runs: fastMode ? 8 : 16,
          final_runs: fastMode ? 12 : 24,
          workers: 1,
        },
        fast: fastMode,
      };
      const res = await onRunSearch(importedBoxJson, req);
      setSearchResult(res);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  const displayError = localError ?? importError;

  return (
    <div className="space-y-6">
      {/* Privacy + Engine Status Bar */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="flex items-start gap-3 rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-4">
          <ShieldCheck className="h-5 w-5 shrink-0 text-emerald-400 mt-0.5" />
          <div className="text-xs space-y-1">
            <div className="font-semibold text-emerald-200">
              100% Client-Side · Zero Backend Compute
            </div>
            <p className="text-slate-300 leading-relaxed">
              Your <code className="font-mono text-emerald-300">box_v1</code> inventory is decoded
              locally using <code className="font-mono">DecompressionStream(&apos;deflate-raw&apos;)</code>{" "}
              and searched in a browser Web Worker. URL fragments (
              <code className="font-mono">#box=v1....</code>) are never transmitted over HTTP.
            </p>
          </div>
        </div>

        <div className="flex items-start gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
          <Cpu className="h-5 w-5 shrink-0 text-sky-400 mt-0.5" />
          <div className="text-xs space-y-1 min-w-0">
            <div className="flex items-center gap-2 font-semibold text-slate-100">
              <span>WASM Engine Worker</span>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] uppercase tracking-wider ${
                  engineStatus.phase === "ready"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : engineStatus.phase === "loading"
                      ? "bg-sky-500/20 text-sky-300"
                      : "bg-amber-500/20 text-amber-300"
                }`}
              >
                {engineStatus.phase}
              </span>
              {engineStatus.version && (
                <span className="font-mono text-slate-400">v{engineStatus.version}</span>
              )}
            </div>
            <p className="text-slate-400 leading-relaxed break-words">
              {engineStatus.message ??
                "Initializing gk-wasm Web Worker off the main thread..."}
            </p>
          </div>
        </div>
      </div>

      {/* 1-Click Import Panel (Strictly Zero Manual Card Ticking UI) */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-100">
              Import Account Box (<code className="font-mono text-sky-300">box_v1</code>)
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Open via a <code className="font-mono">#box=v1.&lt;payload&gt;</code> link from the
              companion scanner / CLI, paste a share string, or drop a{" "}
              <code className="font-mono">box_v1.json</code> file.
            </p>
          </div>
          {importedBox && (
            <button
              type="button"
              onClick={() => {
                onClearBox();
                setSearchResult(null);
                setSearchError(null);
                setLocalError(null);
              }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs text-slate-300 hover:border-rose-500/40 hover:text-rose-200 cursor-pointer"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clear Box
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Paste Fragment / Share String */}
          <div className="lg:col-span-2 space-y-2">
            <label className="block text-xs font-medium text-slate-300">
              <Link2 className="inline h-3.5 w-3.5 mr-1 text-sky-400" />
              Paste <code className="font-mono">#box=v1....</code>, <code className="font-mono">v1....</code>, or JSON
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handlePasteImport();
                }}
                placeholder="#box=v1.eJz... or v1.eJz..."
                className="flex-1 rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-600 focus:border-sky-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handlePasteImport()}
                disabled={!pasteText.trim()}
                className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-40 cursor-pointer"
              >
                Import
              </button>
            </div>
          </div>

          {/* Drop .json File */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => void handleDrop(e)}
            className={`flex flex-col items-center justify-center rounded-lg border border-dashed p-3 text-center transition ${
              isDragging
                ? "border-sky-400 bg-sky-500/10"
                : "border-slate-700 bg-slate-950/50 hover:border-slate-600"
            }`}
          >
            <FileUp className="h-5 w-5 text-slate-400 mb-1" />
            <label className="text-xs text-slate-300 cursor-pointer">
              <span className="text-sky-400 hover:underline">Choose box_v1.json</span> or drop here
              <input
                type="file"
                accept=".json,.txt,application/json,text/plain"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleFile(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </div>

        {displayError && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-rose-400" />
            <span>{displayError}</span>
          </div>
        )}
      </div>

      {/* Parsed Box Summary & Search Controls */}
      {importedBox && effectiveReport && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-semibold text-slate-100">
                Imported Box Summary
              </h3>
              {importSource && (
                <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                  {importSource}
                </span>
              )}
              <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-mono text-slate-400">
                validated via {effectiveReport.source ?? "structural"}
              </span>
            </div>
            <div className="text-xs text-slate-400 font-mono">
              {effectiveReport.exported_at ? `exported ${effectiveReport.exported_at}` : ""}
              {effectiveReport.master_rev ? ` · master ${effectiveReport.master_rev}` : ""}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-[11px] uppercase tracking-wider text-slate-400">Idols</div>
              <div className="mt-1 text-xl font-bold tabular-nums text-slate-100">
                {effectiveReport.idols}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-[11px] uppercase tracking-wider text-slate-400">Supports</div>
              <div className="mt-1 text-xl font-bold tabular-nums text-slate-100">
                {effectiveReport.supports}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-[11px] uppercase tracking-wider text-slate-400">Memories</div>
              <div className="mt-1 text-xl font-bold tabular-nums text-slate-100">
                {effectiveReport.memories}
              </div>
              {memByPlan && (
                <div className="text-[11px] text-slate-400 tabular-nums">
                  S:{memByPlan.S} · L:{memByPlan.L} · A:{memByPlan.A}
                </div>
              )}
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-[11px] uppercase tracking-wider text-slate-400">
                Friend Rentals
              </div>
              <div className="mt-1 text-xl font-bold tabular-nums text-slate-100">
                {effectiveReport.friend_rentals}
              </div>
            </div>
          </div>

          {effectiveReport.warnings && effectiveReport.warnings.length > 0 && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 space-y-1">
              <div className="font-semibold flex items-center gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
                Validation Warnings ({effectiveReport.warnings.length})
              </div>
              <ul className="list-disc pl-5 space-y-0.5 text-amber-100/90">
                {effectiveReport.warnings.slice(0, 8).map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Loadout Search Controls */}
          <div className="border-t border-slate-800 pt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
            <div className="flex-1">
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Target P-Idol
              </label>
              {idolsCatalog.length > 0 ? (
                <select
                  value={targetIdol}
                  onChange={(e) => setTargetIdol(e.target.value)}
                  className="w-full rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                >
                  {idolsCatalog.map((i) => (
                    <option key={i.id} value={i.full_name}>
                      {i.full_name} ({i.plan} / {i.specialty || i.rarity})
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type="text"
                  value={targetIdol}
                  onChange={(e) => setTargetIdol(e.target.value)}
                  placeholder="Enter idol full name or i_card-... ID"
                  className="w-full rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              )}
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Search Effort
              </label>
              <select
                value={fastMode ? "fast" : "standard"}
                onChange={(e) => setFastMode(e.target.value === "fast")}
                className="rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 text-sm text-slate-100 focus:border-sky-500 focus:outline-none"
              >
                <option value="fast">Fast Shortlist (WASM)</option>
                <option value="standard">Standard CRN Race</option>
              </select>
            </div>

            <button
              type="button"
              disabled={searching || engineStatus.phase !== "ready"}
              onClick={() => void handleRunSearch()}
              className="inline-flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-40 cursor-pointer"
            >
              {searching ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Searching...
                </>
              ) : (
                <>
                  <Play className="h-4 w-4" />
                  Optimize Loadout
                </>
              )}
            </button>
          </div>

          {searchError && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-rose-400" />
              <span>{searchError}</span>
            </div>
          )}
        </div>
      )}

      {/* Ranked Personalized Loadout Result */}
      {searchResult && (
        <div className="rounded-xl border border-emerald-500/30 bg-slate-900/60 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-base font-semibold text-slate-100">
                Recommended Loadout — {searchResult.report.idol}
              </h3>
              <div className="text-xs text-slate-400">
                Plan: {searchResult.report.plan} · {searchResult.report.search_runs} search runs ·{" "}
                {searchResult.report.final_runs} final eval runs ·{" "}
                {(searchResult.elapsedMs / 1000).toFixed(2)}s in Web Worker
              </div>
            </div>
            <div className="text-right tabular-nums">
              <div className="text-lg font-bold text-emerald-300">
                {fmtEval(searchResult.report.expected.mean)}{" "}
                <span className="text-xs font-normal text-slate-400">
                  ± {fmtEval(searchResult.report.expected.se)}
                </span>
              </div>
              <div className="text-xs text-slate-400">
                P90: {fmtEval(searchResult.report.expected.p90)} · Pass:{" "}
                {fmtPct(searchResult.report.expected.final_pass)}
              </div>
            </div>
          </div>

          {searchResult.report.delta_vs_preset.runs > 0 && (
            <div className="rounded-lg bg-slate-950/60 px-3 py-2 text-xs tabular-nums text-slate-300">
              vs Preset ({searchResult.report.preset_label}):{" "}
              <strong className={deltaToneClass(searchResult.report.delta_vs_preset.mean)}>
                {fmtSignedDelta(searchResult.report.delta_vs_preset.mean)} ±{" "}
                {fmtEval(searchResult.report.delta_vs_preset.se)}
              </strong>{" "}
              ({searchResult.report.delta_vs_preset.wins}W–
              {searchResult.report.delta_vs_preset.losses}L–
              {searchResult.report.delta_vs_preset.ties}T)
            </div>
          )}

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Supports ({searchResult.report.supports.length}) + Rental
              </h4>
              <ul className="space-y-1.5 text-xs">
                {searchResult.report.supports.map((s) => (
                  <li
                    key={s.id}
                    className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2"
                  >
                    <span className="text-slate-100 font-medium">{s.name}</span>
                    <span className="font-mono text-slate-400">
                      Lv{s.level}
                      {s.limit_break !== undefined ? ` · LB${s.limit_break}` : ""}
                    </span>
                  </li>
                ))}
                {searchResult.report.rental_support && (
                  <li className="flex items-center justify-between rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-2">
                    <span className="text-sky-200 font-medium">
                      [Rental] {searchResult.report.rental_support.name}
                    </span>
                    <span className="font-mono text-sky-300">
                      Lv{searchResult.report.rental_support.level}
                    </span>
                  </li>
                )}
              </ul>
            </div>

            <div className="space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Memories ({searchResult.report.memories.length})
              </h4>
              <ul className="space-y-1.5 text-xs">
                {searchResult.report.memories.map((m) => (
                  <li
                    key={m.idx}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 space-y-0.5"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-100">
                        #{m.idx} {m.card?.name ?? "(No card)"}
                      </span>
                      <span className="font-mono text-slate-400 tabular-nums">
                        {m.stats.join("/")}
                      </span>
                    </div>
                    {m.abilities.length > 0 && (
                      <div className="text-[11px] text-slate-400 truncate">
                        {m.abilities.join(" · ")}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
