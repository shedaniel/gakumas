// Replay the arrival times from audio.py against the console's scheduler.
// Each host Opus packet holds 20 ms. This isolates transport jitter from decode.
import { readFileSync } from "node:fs";
import { AudioPlayout } from "../../web/src/lib/audioPlayout.ts";

const clock = new AudioPlayout();
const arrivals = JSON.parse(readFileSync(0, "utf8"));
let shortest = Infinity;
let longest = 0;
for (const now of arrivals) {
  const slot = clock.schedule(now, 0.02, 48000);
  if (!slot) continue;
  shortest = Math.min(shortest, slot.start - now);
  longest = Math.max(longest, slot.end - now);
}
console.log(
  `playout: ${clock.underruns} refills, ${clock.dropped} drops, ` +
    `${Math.round(shortest * 1000)} ms minimum lead, ${Math.round(longest * 1000)} ms maximum queue`,
);
