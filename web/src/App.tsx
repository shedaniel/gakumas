import {
  Bot,
  Boxes,
  ChevronRight,
  Database,
  Eye,
  Film,
  ScanSearch,
  SlidersHorizontal,
  Tags,
  Wifi,
  WifiOff,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { ActivityTable } from "@/components/ActivityTable";
import { StatusBadge } from "@/components/common";
import { Inspector } from "@/components/Inspector";
import { LiveView, type StreamStats } from "@/components/LiveView";
import { OpenedLink } from "@/components/OpenedLink";
import { ActionsPanel } from "@/components/Actions";
import { SceneOverlay, SceneTable } from "@/components/Scene";
import { Sidebar, type ViewId } from "@/components/Sidebar";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Toggle } from "@/components/ui/toggle";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useGateway } from "@/lib/gateway";
import type { SceneElement } from "@/lib/proto";
import { useStreamPrefs } from "@/lib/streamPrefs";

function useMedia(query: string) {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const update = () => setMatches(mq.matches);
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, [query]);
  return matches;
}

const titles: Record<ViewId, [string, string]> = {
  live: ["Game", "Live"],
  perception: ["Layers", "Perception"],
  agent: ["Layers", "Agent"],
  recorder: ["Layers", "Recorder"],
  sessions: ["Data", "Sessions"],
  pages: ["Data", "Pages"],
  models: ["Data", "Models"],
  logs: ["Also", "Activity"],
};

const planned: Partial<Record<ViewId, [string, LucideIcon]>> = {
  perception: ["M3", Eye],
  agent: ["M3", Bot],
  recorder: ["M2", Film],
  sessions: ["M2", Database],
  pages: ["M2", Tags],
  models: ["M4", Boxes],
};

export default function App() {
  const gw = useGateway();
  const [view, setView] = useState<ViewId>("live");
  const [stats, setStats] = useState<StreamStats | null>(null);
  const [settings, setSettings] = useStreamPrefs();
  const [streamId, setStreamId] = useState<number | null>(null);
  const wide = useMedia("(min-width: 1024px)");
  const [showOverlay, setShowOverlay] = useState(true);
  const [highlight, setHighlight] = useState<SceneElement | null>(null);
  const scene = gw.layers.perception ? gw.scene : null;
  const hostUp = !!gw.layers.gamehost;
  const ownStream = streamId === null ? null : (gw.status?.capture.streams[String(streamId)] ?? null);
  const inspector = (className: string) => (
    <Inspector
      className={className}
      status={gw.status}
      stats={stats}
      hostUp={hostUp}
      clockOffset={gw.clockOffset}
      onControl={gw.sendControl}
      stream={ownStream}
      settings={settings}
      onSettings={setSettings}
    />
  );
  const [group, title] = titles[view];

  return (
    <div className="grid h-full grid-cols-[220px_minmax(0,1fr)] max-md:grid-cols-1 max-md:grid-rows-[auto_minmax(0,1fr)]">
      <Sidebar view={view} onView={setView} layers={gw.layers} />
      <div className="flex min-h-0 min-w-0 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b bg-muted px-4">
          <div className="flex items-center gap-1.5 font-semibold">
            <span className="font-normal text-muted-foreground">{group}</span>
            <ChevronRight className="size-3.5 text-muted-foreground" />
            <span>{title}</span>
          </div>
          <div className="flex-1" />
          <Tooltip>
            <TooltipTrigger asChild>
              <span>
                {gw.connected ? (
                  <StatusBadge tone="ok">
                    <Wifi /> connected
                  </StatusBadge>
                ) : (
                  <StatusBadge tone="warn">
                    <WifiOff /> reconnecting
                  </StatusBadge>
                )}
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {location.host}
            </TooltipContent>
          </Tooltip>
          {view === "live" && !wide && (
            <Sheet>
              <Tooltip>
                <TooltipTrigger asChild>
                  <SheetTrigger asChild>
                    <Button size="icon" variant="ghost" aria-label="Inspector" className="size-8">
                      <SlidersHorizontal />
                    </Button>
                  </SheetTrigger>
                </TooltipTrigger>
                <TooltipContent>Inspector</TooltipContent>
              </Tooltip>
              <SheetContent side="right" className="w-[300px] gap-0 p-0 sm:max-w-[300px]">
                <SheetTitle className="sr-only">Inspector</SheetTitle>
                {inspector("h-full pt-10")}
              </SheetContent>
            </Sheet>
          )}
        </header>

        {view === "live" ? (
          <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_280px] max-lg:grid-cols-1">
            <div className="flex min-h-0 flex-col">
              <div className="relative flex min-h-0 flex-1 flex-col">
                <LiveView
                  clockOffset={gw.clockOffset}
                  settings={settings}
                  onStreamId={setStreamId}
                  onInput={gw.sendInput}
                  onStats={setStats}
                  interactive={hostUp}
                  overlay={scene && (showOverlay || highlight) ? <SceneOverlay scene={scene} highlight={highlight} point={gw.run?.state === "running" ? gw.run.point : undefined} /> : null}
                />
                {gw.link && <OpenedLink url={gw.link} onDismiss={gw.dismissLink} />}
              </div>
              <Tabs defaultValue="audit" className="flex h-[220px] shrink-0 flex-col gap-0 border-t max-lg:h-[160px]">
                <div className="flex items-center gap-2 px-2 pt-1.5 pb-1">
                  <TabsList variant="line" className="h-7">
                    <TabsTrigger value="audit" className="text-[13px]">
                      Audit log
                    </TabsTrigger>
                    <TabsTrigger value="actions" className="text-[13px]">
                      Actions
                      {gw.run?.state === "running" && <span className="size-1.5 rounded-full bg-primary" />}
                    </TabsTrigger>
                    <TabsTrigger value="scene" className="text-[13px]">
                      Scene
                      {scene && <span className="text-xs text-muted-foreground tabular-nums">{scene.elements.length}</span>}
                    </TabsTrigger>
                  </TabsList>
                  <div className="flex-1" />
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Toggle
                        size="sm"
                        pressed={showOverlay}
                        onPressedChange={setShowOverlay}
                        disabled={!scene}
                        aria-label="Overlay"
                        className="h-7 gap-1.5 px-2 text-[13px]"
                      >
                        <ScanSearch data-icon="inline-start" /> Overlay
                      </Toggle>
                    </TooltipTrigger>
                    <TooltipContent>Boxes over the game for what perception sees</TooltipContent>
                  </Tooltip>
                </div>
                <TabsContent value="audit" className="min-h-0">
                  <ScrollArea className="h-full">
                    <ActivityTable rows={gw.log} limit={50} />
                  </ScrollArea>
                </TabsContent>
                <TabsContent value="actions" className="min-h-0">
                  <ScrollArea className="h-full">
                    <ActionsPanel
                      procedures={gw.procedures}
                      run={gw.run}
                      up={!!gw.layers.actions}
                      onRun={gw.runAction}
                      onCancel={gw.cancelAction}
                    />
                  </ScrollArea>
                </TabsContent>
                <TabsContent value="scene" className="min-h-0">
                  <ScrollArea className="h-full">
                    <SceneTable scene={scene} clockOffset={gw.clockOffset} onHighlight={setHighlight} />
                  </ScrollArea>
                </TabsContent>
              </Tabs>
            </div>
            {wide && inspector("border-l")}
          </div>
        ) : view === "logs" ? (
          <ScrollArea className="min-h-0 flex-1">
            <ActivityTable rows={gw.log} />
          </ScrollArea>
        ) : (
          <PlannedView title={title} entry={planned[view]} />
        )}
      </div>
    </div>
  );
}

function PlannedView({ title, entry }: { title: string; entry?: [string, LucideIcon] }) {
  const [milestone, Icon] = entry ?? ["", Eye];
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-3 text-muted-foreground animate-in fade-in-0 duration-200">
      <div className="grid size-14 place-items-center rounded-2xl border bg-muted">
        <Icon className="size-6" />
      </div>
      <div className="text-[15px] font-semibold text-foreground">{title}</div>
      {milestone && <StatusBadge tone="info">{milestone}</StatusBadge>}
    </div>
  );
}
