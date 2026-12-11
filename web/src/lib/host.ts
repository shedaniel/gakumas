import { useEffect, useState } from "react";
import { z } from "zod";

/**
 * Typed client for `GET /api/host/status` (`server/gk/gateway/hostweb.py`):
 * systemd user units, disk (`statvfs`) & RAM usage, runtime / Rust `gk_py` info,
 * and optional allowlisted `journalctl --user` tail.
 */

const nullNum = z.number().nullish().catch(null);
const nullStr = z.string().nullish().catch(null);
const nullBool = z.boolean().nullish().catch(null);
const nullPair = z.tuple([z.number(), z.number()]).nullish().catch(null);

export const HOST_UNITS = [
  "gk-display",
  "gk-compositor",
  "gk-gamehost",
  "gk-gamehost-adb",
  "gk-perception",
  "gk-actions",
  "gk-gateway",
  "gk-game",
] as const;

export type HostUnitName = (typeof HOST_UNITS)[number];

export const HostUnit = z.looseObject({
  unit: z.string(),
  active_state: z.string().catch("unknown"),
  sub_state: z.string().catch(""),
  pid: nullNum,
  memory_bytes: nullNum,
  active_since: nullNum,
  uptime_s: nullNum,
  restart_safety: z.string().catch("safe"),
});
export type HostUnit = z.infer<typeof HostUnit>;

export const HostSystemd = z.looseObject({
  available: z.boolean().catch(false),
  error: nullStr,
  units: z.array(HostUnit).catch([]),
});
export type HostSystemd = z.infer<typeof HostSystemd>;

export const HostDisk = z.looseObject({
  name: z.string(),
  label: z.string(),
  path: z.string(),
  ok: z.boolean().catch(false),
  total_bytes: z.number().catch(0),
  used_bytes: z.number().catch(0),
  free_bytes: z.number().catch(0),
  used_pct: z.number().catch(0),
  warn_pct: z.number().catch(90),
  warn: z.boolean().catch(false),
  error: nullStr,
});
export type HostDisk = z.infer<typeof HostDisk>;

export const HostRam = z.looseObject({
  ok: z.boolean().catch(false),
  total_bytes: z.number().catch(0),
  available_bytes: z.number().catch(0),
  used_bytes: z.number().catch(0),
  used_pct: z.number().catch(0),
  error: nullStr,
});
export type HostRam = z.infer<typeof HostRam>;

export const HostGit = z.looseObject({
  commit: nullStr,
  branch: nullStr,
  error: nullStr,
});
export type HostGit = z.infer<typeof HostGit>;

export const HostRust = z.looseObject({
  loaded: z.boolean().catch(false),
  version: nullStr,
  so_path: nullStr,
  so_mtime: nullNum,
  workers: nullNum,
  error: nullStr,
});
export type HostRust = z.infer<typeof HostRust>;

export const HostRuntime = z.looseObject({
  python: z.string().catch(""),
  git: HostGit.catch({ commit: null, branch: null, error: null }),
  rust: HostRust.catch({ loaded: false, version: null, so_path: null, so_mtime: null, workers: null, error: null }),
  queue_len: z.number().catch(0),
  layers: z.record(z.string(), z.boolean()).catch({}),
});
export type HostRuntime = z.infer<typeof HostRuntime>;

export const HostLogs = z.looseObject({
  unit: z.string(),
  requested_lines: z.number().catch(80),
  lines: z.array(z.string()).catch([]),
  error: nullStr,
});
export type HostLogs = z.infer<typeof HostLogs>;

export const HostAdbViewport = z.looseObject({
  x: z.number(),
  y: z.number(),
  w: z.number(),
  h: z.number(),
});

export const HostAdb = z.looseObject({
  serial: nullStr,
  model: nullStr,
  android_version: nullStr,
  alive: nullBool,
  battery_level: nullNum,
  temperature_c: nullNum,
  charging: nullBool,
  screen_on: nullBool,
  physical_size: nullPair,
  override_size: nullPair,
  cutout_top: nullNum,
  viewport_rect: HostAdbViewport.nullish().catch(null),
  video_size: nullPair,
  video_packets: nullNum,
  decoded_frames: nullNum,
  audio_source: nullStr,
  frame_socket: nullStr,
});
export type HostAdb = z.infer<typeof HostAdb>;

export const HostStatus = z.looseObject({
  ts: z.number().catch(0),
  hostname: z.string().catch(""),
  restart_note: z.string().catch(""),
  systemd: HostSystemd,
  adb: HostAdb.nullish().catch(null),
  disks: z.array(HostDisk).catch([]),
  ram: HostRam,
  runtime: HostRuntime,
  logs: HostLogs.nullish().catch(null),
});
export type HostStatus = z.infer<typeof HostStatus>;

export type HostLoad = {
  data: HostStatus | null;
  loading: boolean;
  error: string | null;
};

export function useHostStatus(unit: string, lines: number, tick: number, autoPoll: boolean, pollMs = 5000): HostLoad {
  const [pollTick, setPollTick] = useState(0);
  const [state, setState] = useState<HostLoad>({ data: null, loading: true, error: null });

  useEffect(() => {
    if (!autoPoll) return;
    const id = window.setInterval(() => {
      if (!document.hidden) setPollTick((n) => n + 1);
    }, pollMs);
    return () => window.clearInterval(id);
  }, [autoPoll, pollMs]);

  useEffect(() => {
    const ac = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    const qs = new URLSearchParams({ unit, lines: String(lines) });
    fetch(`/api/host/status?${qs.toString()}`, { cache: "no-cache", signal: ac.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        return HostStatus.parse(await res.json());
      })
      .then((data) => {
        if (!ac.signal.aborted) setState({ data, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted) return;
        const msg = err instanceof Error ? err.message : "Request failed";
        setState((prev) => ({ ...prev, loading: false, error: msg }));
      });
    return () => ac.abort();
  }, [unit, lines, tick, pollTick]);

  return state;
}
