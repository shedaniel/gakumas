import { ExternalLink, Link2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

function label(url: string) {
  try {
    const u = new URL(url);
    return u.host + (u.pathname === "/" ? "" : u.pathname);
  } catch {
    return url;
  }
}

/** A link the game tried to open, offered here instead of in a browser on the game display. */
export function OpenedLink({ url, onDismiss }: { url: string; onDismiss: () => void }) {
  return (
    <div className="absolute inset-x-0 bottom-4 flex justify-center px-4">
      <div className="flex max-w-full animate-in items-center gap-2 rounded-full border bg-popover/95 py-1 pr-1 pl-3 text-[13px] shadow-lg backdrop-blur-md duration-200 fade-in-0 slide-in-from-bottom-2 motion-reduce:animate-none">
        <Link2 className="size-4 shrink-0 text-muted-foreground" />
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="min-w-0 truncate font-mono text-xs">{label(url)}</span>
          </TooltipTrigger>
          <TooltipContent className="max-w-[480px] break-all">{url}</TooltipContent>
        </Tooltip>
        <Button asChild size="sm" className="h-7 rounded-full">
          <a href={url} target="_blank" rel="noreferrer noopener" onClick={onDismiss}>
            <ExternalLink data-icon="inline-start" /> Open
          </a>
        </Button>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon" variant="ghost" aria-label="Dismiss" className="size-7 rounded-full" onClick={onDismiss}>
              <X />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Dismiss</TooltipContent>
        </Tooltip>
      </div>
    </div>
  );
}
