"use client";

import { useState } from "react";
import { ChartPanel } from "@/components/charts";
import { FlightMap } from "@/components/flight-map";
import { Alert, Section } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { fmtT, inOutage, modeSlots, positionAt } from "@/lib/flight";
import { slotVar, useAnalysis, useTime } from "@/lib/store";

export default function MapPage() {
  const { track, modes, charts } = useAnalysis().analysis;
  const [basemap, setBasemap] = useState(false);
  const companion = charts.find((c) => c.group === "flight" && c.kind === "time");
  if (!track.segments.some((s) => s.length))
    return <Alert status="insufficient_data">This log has no GPS positions, so there is no path to draw.</Alert>;

  return (
    <>
      <div className="grid gap-3">
        <label className="flex max-w-prose items-start gap-2">
          <input type="checkbox" checked={basemap} onChange={(e) => setBasemap(e.target.checked)} className="mt-1 size-4 shrink-0 accent-primary" />
          <span>
            <b>Show background map.</b> Turning this on loads map tiles from OpenFreeMap, which tells that service
            the approximate area of this flight and your IP address. It is off each time you open this page.
          </span>
        </label>
        <FlightMap basemap={basemap} />
        <ul className="flex flex-wrap gap-x-5 gap-y-1">
          {[...modeSlots(modes)].map(([name, slot]) => (
            <li key={name} className="flex items-center gap-2">
              <span aria-hidden className="h-1 w-5" style={{ background: `var(--${slotVar(slot)})` }} />{name}
            </li>
          ))}
          <li className="flex items-center gap-2"><span aria-hidden className="h-1 w-5 bg-unknown" />Mode not logged</li>
        </ul>
        <PositionReadout />
      </div>

      {companion && <ChartPanel spec={companion} />}

      <Section title="GPS outages">
        {track.outages.length === 0 ? <p>No GPS outages were found in the position data.</p> : (
          <>
            <p className="max-w-prose">No position was recorded during these periods. The path is broken there and is not filled in.</p>
            <ul className="grid gap-1">
              {track.outages.map(([a, b], i) => (
                <li key={i} className="flex gap-1.5"><TimeButton t={a} /> to {fmtT(b)}, lasting {(b - a).toFixed(1)} s</li>
              ))}
            </ul>
          </>
        )}
      </Section>
    </>
  );
}

function PositionReadout() {
  const { track } = useAnalysis().analysis;
  const t = useTime((s) => s.cursor);
  if (t === null) return <p className="text-muted-foreground">Pick a time on the bar above, or point at the path, to see the position.</p>;
  const p = positionAt(track, t);
  return (
    <p className="tabular-nums">
      {fmtT(t)}: {p
        ? `altitude ${p.alt === null ? "not available" : `${p.alt.toFixed(1)} m`}, speed ${p.speed === null ? "not available" : `${p.speed.toFixed(1)} m/s`}`
        : inOutage(track, t) ? "no position, GPS outage" : "no position recorded"}
    </p>
  );
}
