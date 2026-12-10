import { BookOpen, Flag, FlaskConical, History, Layers, MonitorPlay, Server, Sparkles, Swords, type LucideIcon } from "lucide-react";
import type { ComponentType } from "react";
import type { Gateway } from "@/lib/gateway";
import { EmulatorPage } from "./Emulator";
import { HostPage } from "./Host";
import { LabPage } from "./Lab";
import { LivePage } from "./Live";
import { MemoriesPage } from "./Memories";
import { ProducePage } from "./Produce";
import { ReplaysPage } from "./Replays";
import { RoadPage } from "./Road";
import { ZukanPage } from "./Zukan";

/** What every top-level view gets. Views own their whole content area, below nothing. */
export type ViewProps = { gw: Gateway };

export type ViewDef = {
  /** Also the URL hash: `#/live`. */
  id: string;
  label: string;
  icon: LucideIcon;
  component: ComponentType<ViewProps>;
  /** Small dot beside the nav item: true ok, false bad, null idle, undefined none. */
  status?: (gw: Gateway) => { on: boolean | null; label: string } | undefined;
};

/**
 * Top-level views, in sidebar order. Adding one is one entry here plus its page in `src/views/`.
 */
export const VIEWS: ViewDef[] = [
  {
    id: "live",
    label: "Live",
    icon: MonitorPlay,
    component: LivePage,
    status: (gw) => {
      if (!gw.layers.gamehost) return { on: false, label: "Game host offline" };
      const state = gw.status?.game.state;
      if (!state) return undefined;
      return { on: state === "running" ? true : state === "exited" || state === "failed" ? false : null, label: `Game ${state}` };
    },
  },
  {
    id: "road",
    label: "Road",
    icon: Flag,
    component: RoadPage,
    status: (gw) => {
      if (gw.run?.state === "running" && gw.run.proc.startsWith("road-")) {
        return { on: true, label: gw.run.label };
      }
      return undefined;
    },
  },
  {
    id: "produce",
    label: "Produce",
    icon: Sparkles,
    component: ProducePage,
    status: (gw) => {
      if (gw.run?.state === "running" && gw.run.proc.startsWith("produce-")) {
        return { on: true, label: gw.run.label };
      }
      return undefined;
    },
  },
  { id: "zukan", label: "P図鑑", icon: BookOpen, component: ZukanPage },
  { id: "memories", label: "Memories", icon: Layers, component: MemoriesPage },
  { id: "emulator", label: "Emulator", icon: Swords, component: EmulatorPage },
  { id: "replays", label: "Replays", icon: History, component: ReplaysPage },
  { id: "lab", label: "Lab", icon: FlaskConical, component: LabPage },
  { id: "host", label: "Host", icon: Server, component: HostPage },
];
