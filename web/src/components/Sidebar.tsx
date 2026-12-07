import { Bot, Boxes, Database, Eye, Film, Gamepad2, ScrollText, Tags } from "lucide-react";
import type { ReactNode } from "react";
import { Dot } from "@/components/common";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type ViewId = "live" | "perception" | "agent" | "recorder" | "sessions" | "pages" | "models" | "logs";

type Item = { id: ViewId; label: string; icon: ReactNode; layer?: string };

const groups: { title: string; items: Item[] }[] = [
  {
    title: "Layers",
    items: [
      { id: "live", label: "Game", icon: <Gamepad2 />, layer: "gamehost" },
      { id: "perception", label: "Perception", icon: <Eye />, layer: "perception" },
      { id: "agent", label: "Agent", icon: <Bot />, layer: "agent" },
      { id: "recorder", label: "Recorder", icon: <Film />, layer: "recorder" },
    ],
  },
  {
    title: "Data",
    items: [
      { id: "sessions", label: "Sessions", icon: <Database /> },
      { id: "pages", label: "Pages", icon: <Tags /> },
      { id: "models", label: "Models", icon: <Boxes /> },
    ],
  },
  { title: "Also", items: [{ id: "logs", label: "Activity", icon: <ScrollText /> }] },
];

export function Sidebar({
  view,
  onView,
  layers,
}: {
  view: ViewId;
  onView: (v: ViewId) => void;
  layers: Record<string, boolean>;
}) {
  return (
    <nav className="flex flex-col gap-0.5 overflow-y-auto border-r border-sidebar-border bg-sidebar px-2 py-4 text-sidebar-foreground max-md:flex-row max-md:items-center max-md:overflow-x-auto max-md:[scrollbar-width:none] max-md:border-r-0 max-md:border-b max-md:py-2">
      <div className="mb-4 flex items-center gap-2 px-2.5 max-md:mb-0 max-md:mr-2">
        <img src="/icon.svg" alt="" className="size-5 rounded" />
        <span className="text-[15px] font-semibold whitespace-nowrap">学マス</span>
      </div>
      {groups.map((g) => (
        <div key={g.title} className="contents">
          <h2 className="mx-2.5 mt-4 mb-1 text-[11px] font-medium text-muted-foreground first-of-type:mt-0 max-md:hidden">
            {g.title}
          </h2>
          {g.items.map((it) => (
            <button
              key={it.id}
              onClick={() => onView(it.id)}
              aria-current={view === it.id ? "page" : undefined}
              className={cn(
                buttonVariants({ variant: "ghost", size: "sm" }),
                "h-8 justify-start gap-2 px-2.5 text-[13.5px] font-normal hover:bg-sidebar-accent [&_svg]:size-4 [&_svg]:text-muted-foreground",
                view === it.id && "bg-sidebar-accent font-medium",
              )}
            >
              {it.icon}
              <span className="flex-1 text-left">{it.label}</span>
              {it.layer && (
                <span className="max-md:hidden">
                  <Dot on={layers[it.layer] ? true : it.layer === "gamehost" ? false : null} />
                </span>
              )}
            </button>
          ))}
        </div>
      ))}
    </nav>
  );
}
