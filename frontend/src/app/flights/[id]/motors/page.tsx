"use client";

import { Charts } from "@/components/charts";
import { Findings } from "@/components/findings";
import { OLD_ANALYSIS } from "@/components/origin";
import { Alert, Metrics, Section } from "@/components/status";
import { fmtValue } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";
import type { Motors } from "@/lib/types";

type Motor = Motors["motors"][number];
const SPIN = { cw: "clockwise", ccw: "counter-clockwise" };
const COLUMNS: [keyof Motor, string, string][] = [
  ["mean_pct", "Mean output", "%"],
  ["max_pct", "Highest output", "%"],
  ["saturated_pct", "At upper limit", "% of flight"],
  ["rpm", "Speed, median", "rpm"],
  ["temp_max", "ESC, hottest", "°C"],
  ["current", "Mean current", "A"],
];

export default function MotorsPage() {
  const { analysis: { motors: { note, layout, motors, metrics }, findings, charts }, old } = useAnalysis();
  const shown = COLUMNS.filter(([key]) => motors.some((m) => m[key] !== null));
  if (old) return <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>;
  return (
    <>
      <Section title="Each motor">
        {note && <p className="max-w-prose">{note}</p>}
        {motors.length === 0 ? <Alert status="insufficient_data">No output can be tied to a motor in this log.</Alert> : (
          <div className="grid items-start gap-4 lg:grid-cols-[auto_1fr]">
            {layout && <Layout name={layout.name} source={layout.source} motors={motors} />}
            <div className="min-w-0 overflow-x-auto rounded-sm border bg-card" tabIndex={0} role="region" aria-label="Motor table">
              <table className="w-full text-right tabular-nums">
                <thead>
                  <tr className="border-b align-bottom">
                    <th scope="col" className="px-3 py-2 text-left">Motor</th>
                    {shown.map(([key, label, unit]) => <th key={key} scope="col" className="px-3 py-2">{label}<span className="block font-normal text-muted-foreground">{unit}</span></th>)}
                  </tr>
                </thead>
                <tbody>
                  {motors.map((m) => (
                    <tr key={m.number} className="border-b last:border-0">
                      <th scope="row" className="px-3 py-1.5 text-left whitespace-nowrap">{m.number}<span className="block text-xs font-normal text-muted-foreground">{m.output}{m.spin && `, ${SPIN[m.spin]}`}</span></th>
                      {shown.map(([key]) => <td key={key} className="px-3 py-1.5">{m[key] === null ? <span className="text-unknown italic">Not recorded</span> : fmtValue(m[key])}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
              {shown.length < COLUMNS.length && (
                <p className="border-t px-3 py-2 text-muted-foreground">Not recorded: {COLUMNS.filter((c) => !shown.includes(c)).map(([, label]) => label.toLowerCase().replace("esc", "ESC")).join("; ")}.</p>
              )}
            </div>
          </div>
        )}
        <p className="max-w-prose text-muted-foreground">
          Outputs are what the autopilot asked for, not what the motors did. An uneven or saturated output can come from the load, the balance, the battery, the
          wind, the propeller, the ESC or the motor. It does not show which one.
        </p>
      </Section>
      {metrics.length > 0 && <Section title="Summary"><Metrics items={metrics} /></Section>}
      <Findings title="Motor checks" items={findings.filter((f) => f.category === "motors")} />
      <Section title="Charts"><Charts specs={charts.filter((c) => c.group === "motors")} /></Section>
    </>
  );
}

/** Top view. Drawn only when the backend has verified the motor positions. */
function Layout({ name, source, motors }: { name: string; source: string; motors: Motor[] }) {
  const placed = motors.filter((m) => m.x !== null && m.y !== null);
  // Two motors on one arm are drawn as one circle with both numbers.
  const arms = Map.groupBy(placed, (m) => `${m.x!.toFixed(2)},${m.y!.toFixed(2)}`);
  const spots = [...arms.values()];
  const gap = Math.min(1.2, ...spots.flatMap(([a], i) => spots.slice(i + 1).map(([b]) => Math.hypot(a.x! - b.x!, a.y! - b.y!))));
  const r = Math.min(26, gap * 80 * 0.44);
  return (
    <figure className="grid justify-items-center gap-2 rounded-sm border bg-card p-3">
      <svg viewBox="-125 -130 250 255" className="w-72 max-w-full" role="img" aria-label={`Top view of the ${name} motor layout. The table lists each motor's spin direction and output.`}>
        <path d="M0 -44L9 -26H-9Z" fill="#f47230" />
        <text y="-120" textAnchor="middle" fontSize="11" dominantBaseline="hanging" className="fill-muted-foreground">Front</text>
        {spots.map(([m], i) => <path key={i} d={`M0 0L${m.x! * 80} ${-m.y! * 80}`} strokeWidth="5" className="stroke-control" />)}
        <rect x="-15" y="-24" width="30" height="48" rx="4" className="fill-raised stroke-control" strokeWidth="2" />
        {spots.map((both, i) => {
          const [m] = both;
          return (
            <g key={i} transform={`translate(${m.x! * 80} ${-m.y! * 80})`}>
              <circle r={r} strokeWidth="2" className="fill-card stroke-foreground" />
              {both.length === 1 && m.spin && (
                <g transform={m.spin === "ccw" ? "scale(-1 1)" : undefined} className="stroke-primary" fill="none" strokeWidth="2.5">
                  <path d={arc(r + 5)} /><path d={`M${r + 0.5} -5L${r + 5} 1L${r + 10} -4`} />
                </g>
              )}
              <text textAnchor="middle" y={both.length > 1 ? -4 : -3} fontSize="13" fontWeight="bold" className="fill-foreground">{both.map((x) => x.number).join(" + ")}</text>
              <text textAnchor="middle" y="10" fontSize="10" className="fill-foreground">
                {both.map((x) => (x.mean_pct === null ? "no data" : `${Math.round(x.mean_pct)}%`)).join(" / ")}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="max-w-72 text-muted-foreground">{name}, seen from above. Arrows show the spin direction, numbers the mean output. Layout from {source}.</figcaption>
    </figure>
  );
}

/** From straight up, clockwise to the right side, where the arrow head is. */
const arc = (r: number) => `M0 ${-r}A${r} ${r} 0 0 1 ${r} 0`;
