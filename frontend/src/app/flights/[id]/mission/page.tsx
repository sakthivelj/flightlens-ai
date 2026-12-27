"use client";

import { useState } from "react";
import { BasemapSwitch, FlightMap } from "@/components/flight-map";
import { OLD_ANALYSIS } from "@/components/origin";
import { Alert, Metrics, Section } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { fmtValue } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";

const none = (text: string) => <span className="text-unknown italic">{text}</span>;

export default function MissionPage() {
  const { analysis: { mission: { note, known, flown, items, metrics }, track }, older } = useAnalysis();
  const [basemap, setBasemap] = useState(false);
  if (older) return <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>;
  const located = track.segments.some((s) => s.length);
  return (
    <>
      {note && <Alert status={items.length ? "information" : "insufficient_data"}>{note}</Alert>}
      {items.length > 0 && (
        <>
          <Metrics items={metrics} />
          {items.some((i) => i.position) && (located ? (
            <Section title="Planned items and recorded path">
              <FlightMap basemap={basemap} />
              <BasemapSwitch checked={basemap} onChange={setBasemap} />
            </Section>
          ) : <Alert status="insufficient_data">This log has no GPS positions, so the plan cannot be compared with the flight.</Alert>)}
          <Section title="Items">
            <div className="overflow-x-auto rounded-sm border bg-card" tabIndex={0} role="region" aria-label="Mission items">
              <table className="w-full min-w-3xl text-left tabular-nums">
                <thead>
                  <tr className="border-b align-bottom">
                    {["Item", "Command", "Altitude", "From the item before", "Started", "Closest pass"].map((h) => <th key={h} scope="col" className="px-3 py-2">{h}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {items.map((i) => (
                    <tr key={i.seq} className="border-b align-top last:border-0">
                      <th scope="row" className="px-3 py-2">{i.seq}</th>
                      <td className="px-3 py-2">{i.name}{i.detail && <span className="block text-muted-foreground">{i.detail}</span>}</td>
                      <td className="px-3 py-2">{i.alt === null ? none("Not given") : <>{fmtValue(i.alt)} m <span className="block text-muted-foreground">{i.alt_ref || "reference not logged"}</span></>}</td>
                      <td className="px-3 py-2">{i.leg_m === null ? "" : `${fmtValue(i.leg_m)} m`}</td>
                      <td className="px-3 py-2">{i.started.length === 0 ? none(flown.length ? "Not recorded" : known ? "Not flown" : "Not known") : <span className="flex flex-wrap gap-x-3">{i.started.slice(0, 5).map((t) => <TimeButton key={t} t={t} />)}{i.started.length > 5 && `and ${i.started.length - 5} more`}</span>}</td>
                      <td className="px-3 py-2">{i.closest ? <>{fmtValue(i.closest.m)} m <TimeButton t={i.closest.t} /></> : none(!i.position ? "No place" : flown.length || !known ? "Not known" : "Not flown")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="max-w-prose text-muted-foreground">
              Closest pass is the smallest horizontal distance between the recorded path in mission mode and the item. Periods without GPS positions are left out.
              Vehicles often cut corners on purpose, so a distance is not an error in itself.
            </p>
          </Section>
        </>
      )}
    </>
  );
}
