import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { Dot } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Gateway } from "@/lib/gateway";
import { cn } from "@/lib/utils";
import type { ViewDef } from "@/views";

/**
 * Navigation between top-level views. On desktop a narrow column that collapses to icons;
 * below 768 px a strip across the top. The foot carries the connection dot.
 */
export function Sidebar({
  views,
  view,
  onView,
  gw,
  collapsed,
  onCollapsed,
}: {
  views: ViewDef[];
  view: string;
  onView: (id: string) => void;
  gw: Gateway;
  collapsed: boolean;
  onCollapsed: (v: boolean) => void;
}) {
  const host = location.host;
  return (
    <nav
      aria-label="Views"
      data-collapsed={collapsed || undefined}
      className={cn(
        "group/nav flex flex-col gap-0.5 border-r border-sidebar-border bg-sidebar px-2 py-3 text-sidebar-foreground transition-[width] duration-200 ease-out motion-reduce:transition-none",
        collapsed ? "w-[52px]" : "w-[168px]",
        "max-md:w-auto max-md:min-w-0 max-md:flex-row max-md:items-center max-md:overflow-x-auto max-md:border-r-0 max-md:border-b max-md:py-1.5",
      )}
    >
      <div className="mb-3 flex h-7 items-center gap-2 px-2 max-md:mr-1 max-md:mb-0">
        <img src="/icon.svg" alt="" className="size-5 shrink-0 rounded" />
        <span className="text-[15px] font-semibold whitespace-nowrap group-data-collapsed/nav:hidden max-md:inline max-sm:hidden">
          学マス
        </span>
      </div>

      {views.map((v) => {
        const status = v.status?.(gw);
        const item = (
          <button
            key={v.id}
            onClick={() => onView(v.id)}
            aria-current={view === v.id ? "page" : undefined}
            aria-label={v.label}
            className={cn(
              "relative flex h-8 shrink-0 items-center gap-2 rounded-md px-2 text-[13.5px] whitespace-nowrap outline-none transition-colors",
              "hover:bg-sidebar-accent focus-visible:ring-3 focus-visible:ring-ring/50",
              "[&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-muted-foreground",
              view === v.id && "bg-sidebar-accent font-medium [&_svg]:text-primary",
            )}
          >
            <v.icon />
            <span className="flex-1 text-left group-data-collapsed/nav:hidden max-md:inline">{v.label}</span>
            {status && (
              <span className="group-data-collapsed/nav:absolute group-data-collapsed/nav:top-1 group-data-collapsed/nav:right-1 max-md:static">
                <Dot on={status.on} />
              </span>
            )}
          </button>
        );
        return (
          <Tooltip key={v.id}>
            <TooltipTrigger asChild>{item}</TooltipTrigger>
            <TooltipContent side="right">
              {v.label}
              {status && <span className="ml-1.5 opacity-70">{status.label}</span>}
            </TooltipContent>
          </Tooltip>
        );
      })}

      <div className="flex-1" />

      <div className="flex items-center gap-1 group-data-collapsed/nav:flex-col max-md:ml-2">
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              tabIndex={0}
              aria-label={gw.connected ? "Connected" : "Reconnecting"}
              className="flex h-7 min-w-0 flex-1 items-center gap-2 rounded-md px-2 text-xs text-muted-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/50 group-data-collapsed/nav:flex-none group-data-collapsed/nav:justify-center"
            >
              <Dot on={gw.connected} />
              <span className="truncate group-data-collapsed/nav:hidden max-md:hidden">{host}</span>
            </span>
          </TooltipTrigger>
          <TooltipContent side="right">
            {gw.connected ? "Connected" : "Reconnecting"} · {host}
          </TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="icon"
              variant="ghost"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="size-7 shrink-0 text-muted-foreground hover:bg-sidebar-accent max-md:hidden"
              onClick={() => onCollapsed(!collapsed)}
            >
              {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="right">{collapsed ? "Expand sidebar" : "Collapse sidebar"}</TooltipContent>
        </Tooltip>
      </div>
    </nav>
  );
}
