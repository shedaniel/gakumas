import { PanelRight, ScanSearch, Swords } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { ActionCursor } from "@/components/ActionCursor";
import { ActionsPanel } from "@/components/Actions";
import { ActivityTable } from "@/components/ActivityTable";
import { Inspector } from "@/components/Inspector";
import { LiveBattle } from "@/components/LiveBattle";
import { LiveView, type StreamStats } from "@/components/LiveView";
import { OpenedLink } from "@/components/OpenedLink";
import { hitTest, SceneOverlay, SceneTable } from "@/components/Scene";
import { Button } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Toggle } from "@/components/ui/toggle";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ExamLive } from "@/lib/exam";
import type { SceneElement } from "@/lib/proto";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useStreamPrefs } from "@/lib/streamPrefs";
import { useMedia } from "@/lib/useMedia";
import type { ViewProps } from "./index";

/** Height of the bottom panel's tab strip; the panel collapses down to it. */
const STRIP = 36;

type Tab = "audit" | "actions" | "scene" | "battle";

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

/**
 * The game, with the bottom panel (Audit log / Actions / Scene) under it and the Inspector on the right.
 * Every split is resizable and remembered per browser. Dragging a panel small collapses it; double-clicking
 * its handle toggles it. Below 1024 px the Inspector moves into a sheet.
 *
 * Once the agent has played a battle (the `exam-live` feed), a Battle assist joins: a panel between the game
 * and the Inspector, or a Battle tab in the bottom panel below 1024 px. It opens when a battle starts and
 * folds away when it ends; the Battle toggle in the bottom strip (or the handle) brings it back.
 */
export function LivePage({ gw }: ViewProps) {
  const [stats, setStats] = useState<StreamStats | null>(null);
  const [settings, setSettings] = useStreamPrefs();
  const [streamId, setStreamId] = useState<number | null>(null);
  const wide = useMedia("(min-width: 1024px)");
  const [showOverlay, setShowOverlay] = useStored("live.overlay", true);
  const [tab, setTab] = useStored<Tab>("live.tab", "audit");
  const [highlight, setHighlight] = useState<SceneElement | null>(null);
  const [hover, setHover] = useState<SceneElement | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const bottomRef = usePanelRef();
  const inspectorRef = usePanelRef();
  const battleRef = usePanelRef();
  const [battleOpen, setBattleOpen] = useState(true);
  const mainLayout = useStoredLayout(wide ? "live.main" : "live.main.narrow");
  const sideLayout = useStoredLayout("live.side");

  const scene = gw.layers.perception ? gw.scene : null;
  const hostUp = !!gw.layers.gamehost;
  const ownStream = streamId === null ? null : (gw.status?.capture.streams[String(streamId)] ?? null);
  const running = gw.run?.state === "running";
  const overlayOn = !!scene && (showOverlay || !!highlight);

  const live = gw.examLive;
  const hasBattle = !!live?.view;
  const { setExamLive } = gw;
  useEffect(() => {
    if (live) return;
    fetch("/api/exam/live", { cache: "no-cache" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const r = ExamLive.safeParse(d);
        if (r.success && r.data.view) setExamLive(r.data);
      })
      .catch(() => {});
  }, []);
  // Open the assist when a battle starts, fold it when none is running (on load and on each change, so a manual
  // toggle sticks in between).
  const wasActive = useRef<boolean | null>(null);
  const active = !!live?.active;
  useEffect(() => {
    if (!hasBattle || wasActive.current === active) return;
    wasActive.current = active;
    const raf = requestAnimationFrame(() => {
      if (wide) {
        if (active) battleRef.current?.expand();
        else battleRef.current?.collapse();
      } else if (active) {
        setTab("battle");
        const b = bottomRef.current;
        if (b && b.getSize().asPercentage < 45) b.resize("50%");
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [active, hasBattle, wide, battleRef, bottomRef, setTab]);
  const battleTab = tab === "battle" && !hasBattle ? "audit" : tab;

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

  const inspectorButton = (
    <Button
      size="icon"
      variant="ghost"
      aria-label="Inspector"
      aria-pressed={wide ? inspectorOpen : undefined}
      className="size-7 text-muted-foreground aria-pressed:text-foreground"
      onClick={wide ? () => toggle(inspectorRef.current) : undefined}
    >
      <PanelRight />
    </Button>
  );

  const main = (
    <ResizablePanelGroup orientation="vertical" id={wide ? "live.main" : "live.main.narrow"} {...mainLayout}>
      <ResizablePanel id="stage" minSize={120} collapsible className="relative flex flex-col">
        <LiveView
          clockOffset={gw.clockOffset}
          settings={settings}
          onStreamId={setStreamId}
          onInput={gw.sendInput}
          onStats={setStats}
          interactive={hostUp}
          onHover={(p) => setHover(p && overlayOn && scene ? hitTest(scene, p) : null)}
          overlay={
            <>
              {overlayOn && scene && (
                <SceneOverlay
                  scene={scene}
                  highlight={highlight}
                  hover={hover && scene.elements.includes(hover) ? hover : null}
                />
              )}
              <ActionCursor subscribe={gw.onActionInput} target={running ? gw.run?.point : undefined} />
            </>
          }
        />
        {gw.link && <OpenedLink url={gw.link} onDismiss={gw.dismissLink} />}
      </ResizablePanel>
      <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(bottomRef.current)} />
      <ResizablePanel
        id="bottom"
        panelRef={bottomRef}
        defaultSize={wide ? 220 : 180}
        minSize={STRIP + 84}
        maxSize="85%"
        collapsible
        collapsedSize={STRIP}
        groupResizeBehavior="preserve-pixel-size"
      >
        <Tabs value={battleTab} onValueChange={(v) => setTab(v as Tab)} className="flex h-full flex-col gap-0">
          <div className="flex h-9 shrink-0 items-center gap-1 border-b px-2">
            <TabsList
              variant="line"
              className="h-7"
              onClick={() => bottomRef.current?.isCollapsed() && bottomRef.current.expand()}
            >
              <TabsTrigger value="audit" className="text-[13px]">
                Audit log
              </TabsTrigger>
              <TabsTrigger value="actions" className="text-[13px]">
                Actions
                {running && <span className="size-1.5 rounded-full bg-primary" />}
              </TabsTrigger>
              <TabsTrigger value="scene" className="text-[13px]">
                Scene
                {scene && <span className="text-xs text-muted-foreground tabular-nums">{scene.elements.length}</span>}
              </TabsTrigger>
              {!wide && hasBattle && (
                <TabsTrigger value="battle" className="text-[13px]">
                  Battle
                  {active && <span className="size-1.5 rounded-full bg-primary" />}
                </TabsTrigger>
              )}
            </TabsList>
            <div className="flex-1" />
            {wide && hasBattle && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Toggle
                    size="sm"
                    pressed={battleOpen}
                    onPressedChange={() => toggle(battleRef.current)}
                    aria-label="Battle"
                    className="h-7 gap-1.5 px-2 text-[13px]"
                  >
                    <Swords data-icon="inline-start" /> Battle
                    {active && <span className="size-1.5 rounded-full bg-primary" />}
                  </Toggle>
                </TooltipTrigger>
                <TooltipContent>The battle the agent is playing: the solver's ranking and predictions</TooltipContent>
              </Tooltip>
            )}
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
                  <ScanSearch data-icon="inline-start" /> <span className="max-sm:sr-only">Overlay</span>
                </Toggle>
              </TooltipTrigger>
              <TooltipContent>Boxes over the game for what perception sees</TooltipContent>
            </Tooltip>
            {wide ? (
              <Tooltip>
                <TooltipTrigger asChild>{inspectorButton}</TooltipTrigger>
                <TooltipContent>{inspectorOpen ? "Hide Inspector" : "Show Inspector"}</TooltipContent>
              </Tooltip>
            ) : (
              <Sheet>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <SheetTrigger asChild>{inspectorButton}</SheetTrigger>
                  </TooltipTrigger>
                  <TooltipContent>Inspector</TooltipContent>
                </Tooltip>
                <SheetContent side="right" className="w-[300px] gap-0 p-0 sm:max-w-[300px]">
                  <SheetTitle className="sr-only">Inspector</SheetTitle>
                  {inspector("h-full pt-10")}
                </SheetContent>
              </Sheet>
            )}
          </div>
          <TabsContent value="audit" className="min-h-0">
            <ScrollArea className="h-full">
              <ActivityTable rows={gw.log} limit={50} />
            </ScrollArea>
          </TabsContent>
          <TabsContent value="actions" className="min-h-0">
            <ActionsPanel
              procedures={gw.procedures}
              run={gw.run}
              up={!!gw.layers.actions}
              onRun={gw.runAction}
              onCancel={gw.cancelAction}
            />
          </TabsContent>
          {!wide && hasBattle && (
            <TabsContent value="battle" className="min-h-0">
              <LiveBattle live={live} />
            </TabsContent>
          )}
          <TabsContent value="scene" className="min-h-0">
            <ScrollArea className="h-full">
              <SceneTable scene={scene} clockOffset={gw.clockOffset} onHighlight={setHighlight} />
            </ScrollArea>
          </TabsContent>
        </Tabs>
      </ResizablePanel>
    </ResizablePanelGroup>
  );

  if (!wide) return main;

  return (
    <ResizablePanelGroup orientation="horizontal" id="live.side" {...sideLayout}>
      <ResizablePanel id="main" minSize={320}>
        {main}
      </ResizablePanel>
      {hasBattle && (
        <>
          <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(battleRef.current)} />
          <ResizablePanel
            id="battle"
            panelRef={battleRef}
            defaultSize={440}
            minSize={340}
            maxSize={760}
            collapsible
            groupResizeBehavior="preserve-pixel-size"
            onResize={(s) => setBattleOpen(s.inPixels > 0)}
          >
            <LiveBattle live={live} />
          </ResizablePanel>
        </>
      )}
      <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(inspectorRef.current)} />
      <ResizablePanel
        id="inspector"
        panelRef={inspectorRef}
        defaultSize={280}
        minSize={220}
        maxSize={560}
        collapsible
        groupResizeBehavior="preserve-pixel-size"
        onResize={(s) => setInspectorOpen(s.inPixels > 0)}
      >
        {inspector("h-full")}
      </ResizablePanel>
    </ResizablePanelGroup>
  );
}
