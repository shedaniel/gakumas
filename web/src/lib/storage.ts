import { useCallback, useMemo, useState } from "react";
import type { Layout } from "react-resizable-panels";

/** localStorage that never throws: private windows, blocked storage and previews fall back to memory. */
export function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage unavailable: keep it in memory */
  }
}

/** A piece of state remembered per browser under `gk.<key>`. */
export function useStored<T>(key: string, initial: T): [T, (v: T) => void] {
  const [value, setValue] = useState(() => load(`gk.${key}`, initial));
  const set = useCallback(
    (v: T) => {
      setValue(v);
      save(`gk.${key}`, v);
    },
    [key],
  );
  return [value, set];
}

/**
 * Remembers a ResizablePanelGroup's sizes per browser under `gk.layout.<id>`.
 * Spread the result onto the group.
 */
export function useStoredLayout(id: string) {
  const key = `gk.layout.${id}`;
  return useMemo(
    () => ({
      defaultLayout: load<Layout | undefined>(key, undefined),
      onLayoutChanged: (layout: Layout) => save(key, layout),
    }),
    [key],
  );
}
