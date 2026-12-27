"use client";

import { Section } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { fmtT } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";

export function Outages() {
  const { track } = useAnalysis().analysis;
  const times = track.segments.flatMap((s) => (s.length ? [s[0].t, s[s.length - 1].t] : []));
  return (
    <Section title="Periods without a position">
      {track.outages.length === 0
        ? <p>{track.segments.some((s) => s.length) ? "No outage was found in the position data." : "This log has no GPS positions at all."}</p>
        : (
          <>
            <p className="max-w-prose">No position was recorded during these periods. The path is broken there and is not filled in.</p>
            <ul className="grid gap-1">
              {track.outages.map(([a, b], i) => (
                <li key={i} className="flex gap-1.5"><TimeButton t={a} /> to {fmtT(b)}, lasting {(b - a).toFixed(1)} s</li>
              ))}
            </ul>
          </>
        )}
      {times.length > 0 && <p className="text-muted-foreground">Positions were recorded from {fmtT(times[0])} to {fmtT(times[times.length - 1])}. The time before and after is not listed as an outage.</p>}
    </Section>
  );
}
