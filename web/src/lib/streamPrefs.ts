import { useCallback, useState } from "react";
import { DEFAULT_STREAM, type StreamSettings } from "./proto";

const KEY = "gk.stream";

function load(): StreamSettings {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? { ...DEFAULT_STREAM, ...(JSON.parse(raw) as Partial<StreamSettings>) } : DEFAULT_STREAM;
  } catch {
    return DEFAULT_STREAM;
  }
}

/** This browser's stream settings: each viewer has its own encoder, so they are kept per browser. */
export function useStreamPrefs(): [StreamSettings, (patch: Partial<StreamSettings>) => void] {
  const [settings, setSettings] = useState(load);
  const update = useCallback((patch: Partial<StreamSettings>) => {
    setSettings((prev) => {
      const next = { ...prev, ...patch };
      try {
        localStorage.setItem(KEY, JSON.stringify(next));
      } catch {
        /* storage unavailable: keep it for this tab */
      }
      return next;
    });
  }, []);
  return [settings, update];
}
