"use client";

import { modeSlots, profileRuns } from "@/lib/flight";
import { slotVar } from "@/lib/store";
import type { ModeSpan } from "@/lib/types";

/** The recorded altitude as a silhouette, coloured by flight mode. Stretches to its box, so it shows shape and not scale. */
export function AltitudeProfile({ series, modes, duration, className }: {
  series: { t: number[]; v: (number | null)[] }; modes: ModeSpan[]; duration: number; className?: string;
}) {
  const slots = modeSlots(modes);
  const known = series.v.filter((v) => v !== null);
  const low = known.reduce((a, b) => Math.min(a, b), 0);
  const span = known.reduce((a, b) => Math.max(a, b), low + 1) - low;
  const y = (v: number) => 100 - (94 * (v - low)) / span;
  return (
    <svg viewBox={`0 0 ${duration || 1} 100`} preserveAspectRatio="none" aria-hidden className={className}>
      {profileRuns(series, modes).map(({ mode, points }, i) => {
        const line = points.map(([t, v]) => `${t.toFixed(2)} ${y(v).toFixed(2)}`).join("L");
        const color = `var(--${slotVar(slots.get(mode ?? ""))})`;
        return (
          <g key={i}>
            <path d={`M${points[0][0]} 100L${line}L${points[points.length - 1][0]} 100Z`} fill={color} fillOpacity={0.24} />
            <path d={`M${line}`} fill="none" stroke={color} strokeWidth={2} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
          </g>
        );
      })}
    </svg>
  );
}
