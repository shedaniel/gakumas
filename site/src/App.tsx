import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Cpu,
  Database,
  FlaskConical,
  Layers,
  Sparkles,
  Users,
} from "lucide-react";
import { CardsTab } from "./components/CardsTab.tsx";
import { DrinksTab } from "./components/DrinksTab.tsx";
import { IdolsTab } from "./components/IdolsTab.tsx";
import { OptimizerTab } from "./components/OptimizerTab.tsx";
import { SupportsTab } from "./components/SupportsTab.tsx";
import { FRAGMENT_PREFIX, decodeBoxV1Fragment } from "./lib/boxV1.ts";
import type { BoxV1, BoxV1ValidationReport, WikiDataset } from "./lib/types.ts";
import { loadWikiDataset } from "./lib/wikiData.ts";
import { useEngineWorker } from "./worker/useEngineWorker.ts";

type TabId = "supports" | "cards" | "drinks" | "idols" | "optimizer";

const TABS: Array<{ id: TabId; label: string; icon: typeof Layers }> = [
  { id: "supports", label: "Support Cards", icon: Layers },
  { id: "cards", label: "Skill Cards & 特別指導", icon: Sparkles },
  { id: "drinks", label: "P-Drinks", icon: FlaskConical },
  { id: "idols", label: "Idols", icon: Users },
  { id: "optimizer", label: "Personalized Optimizer", icon: Cpu },
];

export function App() {
  const [activeTab, setActiveTab] = useState<TabId>(() =>
    typeof window !== "undefined" && window.location.hash.startsWith(FRAGMENT_PREFIX)
      ? "optimizer"
      : "supports"
  );

  const [dataset, setDataset] = useState<WikiDataset | null>(null);
  const [dataLoading, setDataLoading] = useState(true);
  const [dataError, setDataError] = useState<string | null>(null);

  const [importedBox, setImportedBox] = useState<BoxV1 | null>(null);
  const [importedBoxJson, setImportedBoxJson] = useState<string | null>(null);
  const [importSource, setImportSource] = useState<string | null>(null);
  const [validationReport, setValidationReport] = useState<BoxV1ValidationReport | null>(null);
  const [importError, setImportError] = useState<string | null>(null);

  const { status: engineStatus, validateBoxV1, searchLoadout } = useEngineWorker();

  const loadData = useCallback(async (dir: "./data" | "./data-sample") => {
    setDataLoading(true);
    setDataError(null);
    try {
      const ds = await loadWikiDataset(dir);
      setDataset(ds);
    } catch (err) {
      setDataset(null);
      setDataError(err instanceof Error ? err.message : String(err));
    } finally {
      setDataLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData("./data");
  }, [loadData]);

  const handleImportBox = useCallback(
    async (box: BoxV1, rawJson: string, source: string) => {
      setImportError(null);
      setImportedBox(box);
      setImportedBoxJson(rawJson);
      setImportSource(source);
      try {
        const rep = await validateBoxV1(rawJson);
        setValidationReport(rep);
      } catch (err) {
        setValidationReport(null);
        setImportError(err instanceof Error ? err.message : String(err));
      }
    },
    [validateBoxV1]
  );

  // Auto-import `#box=v1.<payload>` on initial load or hashchange (100% client-side).
  useEffect(() => {
    const checkHash = async () => {
      const hash = window.location.hash;
      if (!hash.startsWith(FRAGMENT_PREFIX)) return;
      setActiveTab("optimizer");
      try {
        const box = await decodeBoxV1Fragment(hash);
        await handleImportBox(box, JSON.stringify(box), "URL #box=v1 fragment");
      } catch (err) {
        setImportError(
          `Failed to decode URL fragment: ${err instanceof Error ? err.message : String(err)}`
        );
      }
    };
    void checkHash();
    const onHashChange = () => {
      void checkHash();
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [handleImportBox]);

  const handleClearBox = useCallback(() => {
    setImportedBox(null);
    setImportedBoxJson(null);
    setImportSource(null);
    setValidationReport(null);
    setImportError(null);
    if (window.location.hash.startsWith(FRAGMENT_PREFIX)) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  }, []);

  const manifest = dataset?.manifest;

  return (
    <div className="min-h-screen flex flex-col">
      <header className="sticky top-0 z-20 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto max-w-7xl px-4 py-3 space-y-3">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-sky-500/30 to-rose-500/30 border border-sky-400/30 font-bold text-sky-200">
                学
              </div>
              <div>
                <h1 className="text-base font-bold tracking-tight text-slate-100">
                  学マス Computed Wiki &amp; WASM Optimizer
                </h1>
                <p className="text-xs text-slate-400">
                  CRN-simulated rankings (ΔEval ± SE) · 100% static client-side WebAssembly
                </p>
              </div>
            </div>

            {manifest && (
              <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-slate-400">
                <span className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5 text-slate-200">
                  {manifest.scenario}
                </span>
                <span className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5">
                  seeds={manifest.seeds} ({manifest.effort_tier})
                </span>
                <span className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5">
                  commit {manifest.commit_sha.slice(0, 7)}
                </span>
                {dataset?.source === "sample" && (
                  <span className="rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-amber-200">
                    SAMPLE PREVIEW
                  </span>
                )}
              </div>
            )}
          </div>

          <nav className="flex items-center gap-1 overflow-x-auto pb-0.5">
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const active = activeTab === tab.id;
              const hasBoxBadge = tab.id === "optimizer" && Boolean(importedBox);
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                    active
                      ? "bg-sky-500/20 text-sky-200 border border-sky-400/40"
                      : "text-slate-400 border border-transparent hover:bg-slate-900 hover:text-slate-200"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{tab.label}</span>
                  {hasBoxBadge && (
                    <span className="ml-0.5 rounded-full bg-emerald-500/25 px-1.5 py-0.2 text-[10px] text-emerald-300">
                      box
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6">
        {activeTab === "optimizer" ? (
          <OptimizerTab
            idolsCatalog={dataset?.idols.idols ?? []}
            importedBox={importedBox}
            importedBoxJson={importedBoxJson}
            importSource={importSource}
            validationReport={validationReport}
            importError={importError}
            engineStatus={engineStatus}
            onImportBox={handleImportBox}
            onClearBox={handleClearBox}
            onRunSearch={searchLoadout}
          />
        ) : dataLoading ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-10 text-center text-sm text-slate-400">
            Loading Computed Wiki static datasets...
          </div>
        ) : !dataset ? (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-6 space-y-4">
            <div className="flex items-start gap-3">
              <AlertCircle className="h-5 w-5 shrink-0 text-amber-400 mt-0.5" />
              <div className="space-y-1">
                <h2 className="text-sm font-semibold text-amber-200">
                  Computed Wiki datasets not found in <code className="font-mono">public/data/</code>
                </h2>
                <p className="text-xs text-slate-300">
                  Generate the CRN-simulated static JSON files from the Rust{" "}
                  <code className="font-mono">produce_sim</code> engine, or load the built-in sample
                  fixture to preview the UI:
                </p>
                {dataError && (
                  <div className="text-[11px] font-mono text-slate-400">({dataError})</div>
                )}
              </div>
            </div>

            <pre className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs font-mono text-slate-200">
              {`python3 tools/build_computed_wiki.py --quick --out-dir site/public/data`}
            </pre>

            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => void loadData("./data-sample")}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-500 cursor-pointer"
              >
                <Database className="h-3.5 w-3.5" />
                Load Built-in Sample Preview
              </button>
              <button
                type="button"
                onClick={() => void loadData("./data")}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-slate-600 cursor-pointer"
              >
                Retry public/data/
              </button>
            </div>
          </div>
        ) : (
          <>
            {activeTab === "supports" && <SupportsTab doc={dataset.supports} />}
            {activeTab === "cards" && <CardsTab doc={dataset.cards} />}
            {activeTab === "drinks" && <DrinksTab doc={dataset.drinks} />}
            {activeTab === "idols" && <IdolsTab doc={dataset.idols} />}
          </>
        )}
      </main>

      <footer className="border-t border-slate-900 py-4 text-center text-xs text-slate-500">
        100% static client-side site · Powered by shared Rust core (
        <code className="font-mono">gk-rules</code> / <code className="font-mono">gk-exam</code> /{" "}
        <code className="font-mono">gk-produce</code> / <code className="font-mono">gk-wasm</code>)
      </footer>
    </div>
  );
}

export default App;
