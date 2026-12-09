import { WifiOff } from "lucide-react";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/Sidebar";
import { useGateway } from "@/lib/gateway";
import { useStored } from "@/lib/storage";
import { VIEWS } from "@/views";

/** The current view, kept in the URL hash (`#/live`; a view may add its own path after it) so reloads and links land on it. */
function useHashView(): [string, (id: string) => void] {
  const read = () => {
    const id = location.hash.replace(/^#\/?/, "").split("/")[0];
    return VIEWS.some((v) => v.id === id) ? id : VIEWS[0].id;
  };
  const [view, setView] = useState(read);
  useEffect(() => {
    const onHash = () => setView(read());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return [view, (id) => (location.hash = `/${id}`)];
}

/** True once `on` has held for `ms`, so short blips don't flash UI. */
function useSustained(on: boolean, ms: number) {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (!on) return setHeld(false);
    const t = window.setTimeout(() => setHeld(true), ms);
    return () => window.clearTimeout(t);
  }, [on, ms]);
  return held;
}

export default function App() {
  const gw = useGateway();
  const [view, setView] = useHashView();
  const [collapsed, setCollapsed] = useStored("nav.collapsed", false);
  const lost = useSustained(!gw.connected, 1500);
  const View = (VIEWS.find((v) => v.id === view) ?? VIEWS[0]).component;

  return (
    <div className="flex h-full max-md:flex-col">
      <Sidebar views={VIEWS} view={view} onView={setView} gw={gw} collapsed={collapsed} onCollapsed={setCollapsed} />
      <main className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        <View gw={gw} />
        {lost && (
          <div
            role="status"
            className="pointer-events-none absolute top-3 left-1/2 z-20 flex -translate-x-1/2 animate-in items-center gap-1.5 rounded-full border bg-popover/95 px-3 py-1 text-xs font-medium text-destructive shadow-md backdrop-blur-md duration-200 fade-in-0 slide-in-from-top-1 motion-reduce:animate-none"
          >
            <WifiOff className="size-3.5" /> Reconnecting
          </div>
        )}
      </main>
    </div>
  );
}
