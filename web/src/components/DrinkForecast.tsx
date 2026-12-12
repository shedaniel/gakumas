import { useState } from "react";
import { ChevronDown, CupSoda, Info } from "lucide-react";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import type { DrinkForecast as Forecast } from "@/lib/produceDecision";
import { cn } from "@/lib/utils";

const explanation = "Keep value adjusts the estimated exam gain for possible replacement. Both use lesson stat points.";
const value = new Intl.NumberFormat("en", { maximumFractionDigits: 2, signDisplay: "exceptZero" });

/** Keep the starting slots visible even after a drink has been consumed. */
export function DrinkForecast({ forecast }: { forecast: Forecast }) {
  const [details, setDetails] = useState(false);
  const [help, setHelp] = useState(false);
  return (
    <section className="overflow-hidden rounded-md border text-xs tabular-nums" aria-label="Drink forecast">
      <button
        type="button"
        aria-expanded={details}
        className="flex min-h-8 w-full flex-wrap items-center gap-x-1.5 bg-stripe px-2 py-1 text-left hover:bg-accent focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        onClick={() => setDetails(v => !v)}
      >
        <CupSoda className="size-3.5 text-muted-foreground" />
        <span className="mr-auto font-medium">Drink forecast · {forecast.exam}</span>
        <span className="text-[11px] text-muted-foreground">Details</span>
        <ChevronDown className={cn("size-3.5 transition-transform duration-150 motion-reduce:transition-none", details && "rotate-180")} />
      </button>
      <div className="flex flex-wrap items-center justify-between gap-x-2 border-t px-2 pt-1 text-[11px] text-muted-foreground">
        <span>Starting drinks</span>
        <HoverCard open={help} onOpenChange={setHelp} openDelay={150}>
          <HoverCardTrigger asChild>
            <button type="button" aria-description={explanation} onClick={() => setHelp(true)}
              className="flex min-h-6 items-center gap-1 rounded hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring">
              Keep value · stats <Info className="size-3" />
            </button>
          </HoverCardTrigger>
          <HoverCardContent className="text-xs leading-relaxed">{explanation}</HoverCardContent>
        </HoverCard>
      </div>
      <ol className="divide-y px-2">
        {forecast.slots.map((slot, i) => (
          <li key={i} className="py-1">
            <div className="flex items-baseline gap-1.5">
              <span className="text-muted-foreground">{i + 1}</span>
              <span className="mr-auto min-w-0 [overflow-wrap:anywhere]">{slot.name}</span>
              <strong className="font-semibold">{value.format(slot.keepValue)}</strong>
            </div>
            {details && <div className="flex flex-wrap justify-between gap-x-2 text-[11px] text-muted-foreground">
              <span>Exam value {value.format(slot.examValue)}</span>
              <span>Replacement chance {Math.round(slot.replacement * 100)}%</span>
            </div>}
          </li>
        ))}
      </ol>
      {details && (
        <div className="space-y-1 border-t bg-stripe px-2 py-1.5 text-[11px] text-muted-foreground">
          <p>{forecast.deals} paired deals · {forecast.capacity} slots · {forecast.offers.length
            ? "Offers " + forecast.offers.map(w => "W" + w).join(", ")
            : "No offers expected"}</p>
        </div>
      )}
    </section>
  );
}
