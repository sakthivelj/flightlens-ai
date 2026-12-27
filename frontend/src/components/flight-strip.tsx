"use client";

import { fmtT, isMarker, modeAt, modeSlots } from "@/lib/flight";
import { slotVar, useAnalysis, useTime } from "@/lib/store";

/** The whole flight as one bar of modes, with the shared time cursor as a slider on top. */
export function FlightStrip() {
  const { modes, events, duration_s, track } = useAnalysis().analysis;
  const cursor = useTime((s) => s.cursor);
  const range = useTime((s) => s.range);
  const jump = useTime((s) => s.jump);
  const slots = modeSlots(modes);
  const pct = (t: number) => `${(100 * t) / (duration_s || 1)}%`;
  const mode = cursor === null ? null : modeAt(modes, cursor) ?? "Mode not logged";

  return (
    <div className="grid items-center gap-x-4 gap-y-1 px-4 py-2 sm:grid-cols-[1fr_auto]">
      <div className="relative h-8 overflow-hidden rounded-sm border bg-raised">
        {modes.map((m, i) => (
          <span
            key={i} title={m.name} aria-hidden
            className="absolute inset-y-0 truncate border-b-4 border-l px-1 text-xs leading-6"
            style={{
              left: pct(m.t0), width: pct(m.t1 - m.t0), borderBottomColor: `var(--${slotVar(slots.get(m.name))})`,
            }}
          >
            {m.name}
          </span>
        ))}
        {track.outages.map(([a, b], i) => (
          <span key={i} aria-hidden title="No GPS position" className="absolute bottom-0 h-1 bg-foreground" style={{ left: pct(a), width: `max(2px, ${pct(b - a)})` }} />
        ))}
        {events.filter(isMarker).map((e, i) => (
          <span
            key={i} aria-hidden className="absolute top-0 h-2 w-0.5"
            style={{ left: pct(e.t), background: `var(--${e.status === "critical" || e.status === "warning" ? e.status : "information"})` }}
          />
        ))}
        {range && (
          <span aria-hidden className="absolute inset-y-0 border-2 border-primary" style={{ left: pct(range[0]), width: pct(range[1] - range[0]) }} />
        )}
        <input
          type="range" className="playhead absolute inset-0 size-full" aria-label="Time cursor"
          min={0} max={duration_s} step="any" value={cursor ?? 0}
          aria-valuetext={cursor === null ? "Not set" : `${fmtT(cursor)}, ${mode}`}
          onChange={(e) => jump(e.target.valueAsNumber)}
        />
      </div>
      <p className="text-xs whitespace-nowrap tabular-nums sm:w-48">
        {cursor === null ? <span className="text-muted-foreground">Drag the bar to pick a time.{track.outages.length > 0 && <br />}{track.outages.length > 0 && "White: no GPS position."}</span> : <><b className="text-sm">{fmtT(cursor)}</b> {mode}</>}
      </p>
    </div>
  );
}
