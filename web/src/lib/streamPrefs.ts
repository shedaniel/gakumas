import { useCallback, useState } from "react";
import { DEFAULT_STREAM, type StreamSettings } from "./proto";
import { load, save } from "./storage";

const KEY = "gk.stream";

function loadStreamPrefs(): StreamSettings {
  const saved = load<Partial<StreamSettings> | null>(KEY, null);
  return saved && typeof saved === "object" ? { ...DEFAULT_STREAM, ...saved } : DEFAULT_STREAM;
}

/** This browser's stream settings: each viewer has its own encoder, so they are kept per browser. */
export function useStreamPrefs(): [StreamSettings, (patch: Partial<StreamSettings>) => void] {
  const [settings, setSettings] = useState(loadStreamPrefs);
  const update = useCallback((patch: Partial<StreamSettings>) => {
    setSettings((prev) => {
      const next = { ...prev, ...patch };
      save(KEY, next);
      return next;
    });
  }, []);
  return [settings, update];
}
