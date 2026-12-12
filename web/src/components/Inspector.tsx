import { Gamepad2, Play, RotateCcw, Settings2, Square, Wrench } from "lucide-react";
import { Panel, PropList, StatusBadge, SwitchRow, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  CODEC_LABEL,
  type ControlAction,
  type GameState,
  type HostStatus,
  type StreamSettings,
  type StreamStatus,
} from "@/lib/proto";
import { cn } from "@/lib/utils";
import { PATH_LABEL, type StreamStats } from "./LiveView";
import { qPercent, rate, StreamSettingsForm } from "./StreamSettings";

const stateTone: Record<GameState, Tone> = {
  running: "ok",
  launching: "info",
  stopped: "muted",
  exited: "warn",
  failed: "warn",
};

function fmtUptime(s: number | null) {
  if (s === null) return "—";
  const m = Math.floor(s / 60);
  const h = Math.floor(m / 60);
  if (h) return `${h}h ${m % 60}m`;
  if (m) return `${m}m ${Math.floor(s % 60)}s`;
  return `${Math.floor(s)}s`;
}

export function Inspector({
  status,
  stats,
  hostUp,
  clockOffset,
  onControl,
  stream: own,
  settings: s,
  onSettings,
  className,
}: {
  status: HostStatus | null;
  stats: StreamStats | null;
  hostUp: boolean;
  clockOffset: number;
  onControl: (c: ControlAction) => void;
  /** This viewer's encoder on the game host, once it runs. */
  stream: StreamStatus | null;
  settings: StreamSettings;
  onSettings: (patch: Partial<StreamSettings>) => void;
  className?: string;
}) {
  const g = status?.game;
  const cap = status?.capture;
  const viewers = cap ? Object.keys(cap.streams).length : 0;
  const busy = g?.state === "launching";
  const running = g?.state === "running";
  const adapted =
    !!own &&
    s.auto &&
    (own.effective.scale < s.scale ||
      (s.codec !== "jpeg" ? own.effective.bitrateKbps < s.bitrateKbps : own.effective.jpegQuality > s.jpegQuality));

  return (
    <ScrollArea className={cn("min-h-0 bg-background [&_[data-slot=scroll-area-viewport]>div]:!block", className)}>
      <Panel
        id="game"
        title="Game"
        icon={<Gamepad2 />}
        summary={
          <StatusBadge tone={hostUp && g ? stateTone[g.state] : "muted"}>
            {hostUp ? (g?.state ?? "unknown") : "offline"}
          </StatusBadge>
        }
      >
        <PropList
          rows={[
            ["PID", g?.pid ?? "—"],
            ["Uptime", fmtUptime(g?.uptime ?? null)],
            ["Restarts", g?.restarts ?? 0],
            ["Last exit", g?.lastExit ?? "—"],
          ]}
        />
        <div className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(5.25rem,1fr))] gap-2">
          <Button size="sm" disabled={!hostUp || running || busy} onClick={() => onControl({ action: "start" })}>
            <Play data-icon="inline-start" /> Start
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!hostUp || !running}
            onClick={() => onControl({ action: "restart" })}
          >
            <RotateCcw data-icon="inline-start" /> Restart
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={!hostUp || (!running && !busy)}
            onClick={() => onControl({ action: "stop" })}
          >
            <Square data-icon="inline-start" /> Stop
          </Button>
        </div>
        <div className="mt-3">
          <SwitchRow
            id="autorestart"
            label="Auto-restart"
            checked={g?.autorestart ?? true}
            onChange={(v) => onControl({ action: "autorestart", value: v })}
          />
        </div>
      </Panel>

      <Panel
        id="stream"
        title="Stream"
        icon={<Settings2 />}
        defaultOpen={false}
        summary={
          <span className="tabular-nums">
            {CODEC_LABEL[s.codec]} · {s.fps} fps{own ? ` · ${rate(own.kbps)}` : ""}
          </span>
        }
      >
        <StreamSettingsForm settings={s} onChange={onSettings} />
      </Panel>


      <Panel id="advanced" title="Advanced" icon={<Wrench />} defaultOpen={false}>
        <PropList
          rows={[
            ["Display", status ? `${status.display.name}${status.display.alive ? "" : " (down)"}` : "—"],
            [
              "Window",
              cap?.region
                ? cap.region.full
                  ? "whole screen"
                  : `${cap.region.w}×${cap.region.h} @ ${cap.region.x},${cap.region.y}`
                : "—",
            ],
            ["Decoder", stats?.path ? PATH_LABEL[stats.path] : "—"],
            ...(stats?.backlog != null
              ? ([["Backlog", `${stats.backlog} frames · ${stats.resets} resets`]] as [string, string][])
              : []),
            ["Received", stats ? `${rate(stats.kbps)} · ${stats.fps.toFixed(0)} fps` : "—"],
            ["Encoded", own ? `${rate(own.kbps)} · ${own.fps} fps` : "—"],
            ...(adapted && own
              ? ([
                  [
                    "Adapted",
                    [
                      s.codec !== "jpeg" ? rate(own.effective.bitrateKbps) : qPercent(own.effective.jpegQuality),
                      own.effective.scale < s.scale ? `${Math.round(own.effective.scale * 100)}% size` : null,
                    ]
                      .filter(Boolean)
                      .join(" · "),
                  ],
                ] as [string, string][])
              : []),
            [
              "Sound",
              stats?.audio
                ? cap?.audio?.error && !stats.audio.kbps
                  ? "no source"
                  : `${rate(stats.audio.kbps)} · ${stats.audio.queuedMs} ms queued`
                : "off",
            ],
            ...(stats?.audio
              ? ([["Audio buffer", `${stats.audio.targetMs} ms target · ${stats.audio.underruns} refills · ${stats.audio.dropped} drops`]] as [string, string][])
              : []),
            ["Viewers", viewers],
            ["Clock offset", `${(clockOffset * 1000).toFixed(0)} ms`],
          ]}
        />
      </Panel>
    </ScrollArea>
  );
}
