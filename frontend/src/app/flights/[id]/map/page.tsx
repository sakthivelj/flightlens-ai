"use client";

import { useState } from "react";
import { ChartPanel } from "@/components/charts";
import { BasemapSwitch, FlightMap, ModeLegend } from "@/components/flight-map";
import { Outages } from "@/components/outages";
import { Alert } from "@/components/status";
import { fmtT, inOutage, positionAt } from "@/lib/flight";
import { useAnalysis, useSlowCursor } from "@/lib/store";

export default function MapPage() {
  const { track, charts } = useAnalysis().analysis;
  const [basemap, setBasemap] = useState(false);
  const companion = charts.find((c) => c.group === "flight" && c.kind === "time");
  if (!track.segments.some((s) => s.length))
    return <Alert status="insufficient_data">This log has no GPS positions, so there is no path to draw.</Alert>;

  return (
    <>
      <div className="grid gap-3">
        <BasemapSwitch checked={basemap} onChange={setBasemap} />
        <FlightMap basemap={basemap} />
        <ModeLegend />
        <PositionReadout />
      </div>

      {companion && <ChartPanel spec={companion} />}

      <Outages />
    </>
  );
}

function PositionReadout() {
  const { track } = useAnalysis().analysis;
  const t = useSlowCursor();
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
