"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { AltitudeProfile } from "@/components/altitude-profile";
import { TimeSlider } from "@/components/time-slider";
import { getSeries } from "@/lib/api";
import { bySeverity, fmtT, fmtValue, isMarker, modeAt, modeSlots } from "@/lib/flight";
import { slotVar, useAnalysis, useSlowCursor, useTime } from "@/lib/store";
import type { SeriesResponse } from "@/lib/types";

/** The whole flight: its altitude, modes and warnings, with the shared time cursor as a slider on top. */
export function FlightStrip() {
  const { id, analysis: { modes, events, incidents, duration_s, track, channels } } = useAnalysis();
  const range = useTime((s) => s.range);
  const slots = useMemo(() => modeSlots(modes), [modes]);
  const describe = useCallback((t: number) => modeAt(modes, t) ?? "Mode not logged", [modes]);
  const [alt, setAlt] = useState<SeriesResponse[string] | "failed" | null>(null);
  // The most severe last, so that it is drawn on top.
  const flags = useMemo(() => [...events.filter((e) => isMarker(e) || e.status === "critical" || e.status === "warning"), ...incidents.filter((i) => i.status !== "information")]
    .sort((a, b) => bySeverity(b, a)), [events, incidents]);
  const recorded = "alt" in channels;
  const pct = (t: number) => `${(100 * t) / (duration_s || 1)}%`;

  useEffect(() => {
    if (!recorded) return;
    const abort = new AbortController();
    getSeries(id, ["alt"], null, abort.signal, 700).then((s) => setAlt(s.alt ?? "failed"), () => abort.signal.aborted || setAlt("failed"));
    return () => abort.abort();
  }, [id, recorded]);
  const values = alt && alt !== "failed" ? alt.v.filter((v) => v !== null) : [];

  return (
    <div className="grid items-center gap-x-4 gap-y-1 px-4 py-2 sm:grid-cols-[1fr_auto]">
      <div className="relative h-19 overflow-hidden rounded-sm border bg-background md:h-25">
        <div className="absolute inset-x-0 top-0 bottom-5">
          {alt && alt !== "failed" && <AltitudeProfile series={alt} modes={modes} duration={duration_s} className="size-full" />}
          <p className="absolute top-2.5 left-1.5 z-1 rounded-sm bg-background px-1 text-xs text-muted-foreground">
            {!recorded ? "No altitude in this log" : alt === "failed" ? "The altitude could not be loaded" : values.length > 0 && `Altitude, up to ${fmtValue(values.reduce((a, b) => Math.max(a, b)))} m in this log`}
          </p>
        </div>
        {modes.filter((m) => m.t1 > m.t0).map((m, i) => (
          <span
            key={i} title={m.name} aria-hidden className="absolute bottom-0 h-5 truncate border-l border-background px-1 text-xs leading-5 text-foreground"
            style={{ left: pct(m.t0), width: pct(m.t1 - m.t0), background: `color-mix(in srgb, var(--${slotVar(slots.get(m.name))}) 38%, var(--background))` }}
          >
            {m.name}
          </span>
        ))}
        {track.outages.map(([a, b], i) => (
          <span key={i} aria-hidden title="No GPS position" className="absolute bottom-5 h-1 bg-foreground" style={{ left: pct(a), width: `max(2px, ${pct(b - a)})` }} />
        ))}
        {flags.map((e, i) => {
          const color = `var(--${e.status === "critical" || e.status === "warning" ? e.status : "information"})`;
          return (
            <span key={i} aria-hidden className="absolute top-0 bottom-5 w-px" style={{ left: `min(${pct(e.t)}, 100% - 1px)`, background: color }}>
              <span className="absolute top-0 -left-1 border-x-[5px] border-t-8 border-x-transparent" style={{ borderTopColor: color }} />
            </span>
          );
        })}
        {range && (
          <span aria-hidden className="absolute inset-y-0 border-2 border-primary" style={{ left: pct(range[0]), width: pct(range[1] - range[0]) }} />
        )}
        <TimeSlider label="Time cursor" max={duration_s} describe={describe} className="playhead absolute inset-0 size-full -outline-offset-2" />
      </div>
      <Readout />
    </div>
  );
}

function Readout() {
  const { modes, track } = useAnalysis().analysis;
  const cursor = useSlowCursor();
  return (
    <p className="text-xs tabular-nums max-sm:truncate sm:w-40">
      {cursor === null
        ? <span className="text-muted-foreground">Drag along the flight to pick a time.{track.outages.length > 0 && " White bar: no GPS position."}</span>
        : <><b className="text-lg sm:block">{fmtT(cursor)}</b> {modeAt(modes, cursor) ?? "Mode not logged"}</>}
    </p>
  );
}
