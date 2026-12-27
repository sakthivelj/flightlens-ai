"use client";

import { useEffect, useRef } from "react";
import { CustomChart } from "echarts/charts";
import * as echarts from "echarts/core";
import { axisStyle, baseOption, CursorLine, LEFT, RIGHT, timeAxis, tooltip } from "@/components/charts";
import { fmtT, fmtValue } from "@/lib/flight";
import { cssColor, slotVar, useDark, useTime } from "@/lib/store";
import type { Spectrum } from "@/lib/types";

echarts.use([CustomChart]); // charts.tsx has registered the rest

const AXES = ["x", "y", "z"] as const;
const LINE = { x: "solid", y: "dashed", z: "dotted" } as const;

export function SpectrumPanel({ s }: { s: Spectrum }) {
  const g = s.spectrogram;
  return (
    <section className="grid gap-4">
      <div>
        <h2 className="text-lg">{s.label}</h2>
        <p className="text-muted-foreground">
          Source {s.source}, sampled at {fmtValue(s.sample_hz)} Hz, resolution {fmtValue(s.resolution_hz)} Hz, average of {s.windows} {s.windows === 1 ? "window" : "windows"}.
          {" "}Nothing above {fmtValue(s.sample_hz / 2)} Hz can be seen. Faster vibration can appear at a wrong, lower frequency.
        </p>
      </div>
      <figure className="min-w-0 rounded-sm border bg-card">
        <figcaption className="grid gap-1 px-3 pt-3">
          <h3>Vibration by frequency <span className="font-normal text-muted-foreground">({s.unit})</span></h3>
          <ul className="flex flex-wrap gap-x-5">
            {AXES.map((a, i) => (
              <li key={a} className="flex items-center gap-2">
                <span aria-hidden className="w-6 border-t-2" style={{ borderColor: `var(--${slotVar(i + 1)})`, borderTopStyle: LINE[a] }} />{a.toUpperCase()} axis
              </li>
            ))}
            {s.markers.map((m, i) => <li key={i} className="text-muted-foreground">{i + 1}: {m.label}, {fmtValue(m.hz)} Hz</li>)}
          </ul>
        </figcaption>
        <EChart label={`${s.label}: vibration by frequency. The strongest peaks are listed in the table.`} option={() => psdOption(s)} />
      </figure>

      {s.peaks.length === 0 ? <p>No clear peak stands out in this spectrum.</p> : (
        <div className="overflow-x-auto rounded-sm border bg-card" tabIndex={0} role="region" aria-label="Strongest peaks">
          <table className="w-full text-left">
            <caption className="px-3 pt-3 text-left font-bold">Strongest peaks</caption>
            <thead><tr className="border-b">
              <th scope="col" className="px-3 py-2">Axis</th><th scope="col" className="px-3 py-2 text-right">Frequency</th>
              <th scope="col" className="px-3 py-2 text-right">Level</th><th scope="col" className="px-3 py-2">Note</th>
            </tr></thead>
            <tbody>
              {s.peaks.map((p, i) => (
                <tr key={i} className="border-b last:border-0">
                  <th scope="row" className="px-3 py-1.5">{p.axis.toUpperCase()}</th>
                  <td className="px-3 py-1.5 text-right whitespace-nowrap tabular-nums">{fmtValue(p.hz)} Hz</td>
                  <td className="px-3 py-1.5 text-right whitespace-nowrap tabular-nums">{p.level.toFixed(1)} dB</td>
                  <td className="min-w-48 px-3 py-1.5">{p.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {g && g.t.length > 0 && g.f.length > 0 && <Spectrogram s={s} g={g} />}
    </section>
  );
}

/** Edges halfway between neighbours, but never wider than a usual step, so that gaps stay empty. */
function edges(xs: number[]): [number, number][] {
  const steps = xs.slice(1).map((x, i) => x - xs[i]).sort((a, b) => a - b);
  const half = (steps[steps.length >> 1] || 1) / 2;
  return xs.map((x, i) => [
    i ? Math.max(x - half * 1.5, (xs[i - 1] + x) / 2) : x - half,
    i < xs.length - 1 ? Math.min(x + half * 1.5, (x + xs[i + 1]) / 2) : x + half,
  ]);
}

function Spectrogram({ s, g }: { s: Spectrum; g: NonNullable<Spectrum["spectrogram"]> }) {
  const [columns, rows] = [edges(g.t), edges(g.f)];
  const range: [number, number] = [columns[0][0], columns.at(-1)![1]];
  return (
    <figure className="min-w-0 rounded-sm border bg-card">
      <figcaption className="px-3 pt-3">
        <h3>Vibration over time <span className="font-normal text-muted-foreground">(Hz against time)</span></h3>
        <p className="text-muted-foreground">The colour scale on the right is the level in dB. An empty column means that nothing was recorded. Click to set the time cursor.</p>
      </figcaption>
      <EChart
        label={`${s.label}: vibration level over time and frequency.`}
        option={(width) => heatOption(g, columns, rows, range, width)}
        onClick={(f) => useTime.getState().jump(Math.max(0, range[0] + f * (range[1] - range[0])))}
        right={HEAT_RIGHT}
      >
        <CursorLine t0={range[0]} t1={range[1]} />
      </EChart>
    </figure>
  );
}
const HEAT_RIGHT = 76;

function EChart({ option, label, onClick, right = RIGHT, children }: {
  option: (width: number) => echarts.EChartsCoreOption; label: string; onClick?: (fraction: number) => void; right?: number; children?: React.ReactNode;
}) {
  const plot = useRef<HTMLDivElement>(null);
  const latest = useRef(option);
  latest.current = option;
  const dark = useDark();
  useEffect(() => {
    const el = plot.current!;
    const chart = echarts.init(el);
    const draw = () => chart.setOption(latest.current(el.clientWidth - LEFT - right), { notMerge: true });
    draw();
    let width = el.clientWidth;
    const resize = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      chart.resize();
      draw();
    });
    resize.observe(el);
    return () => {
      resize.disconnect();
      chart.dispose();
    };
  }, [dark, right]);
  return (
    <div
      className="relative h-64"
      onClick={onClick && ((e) => {
        const box = e.currentTarget.getBoundingClientRect();
        const f = (e.clientX - box.left - LEFT) / (box.width - LEFT - right);
        if (f >= 0 && f <= 1) onClick(f);
      })}
    >
      <div ref={plot} className="absolute inset-0" role="img" aria-label={label} />
      <div className="pointer-events-none absolute inset-y-0" style={{ left: LEFT, right }}>{children}</div>
    </div>
  );
}

function psdOption(s: Spectrum): echarts.EChartsCoreOption {
  return {
    ...baseOption(),
    xAxis: { ...axisStyle(), type: "value", min: 0, max: s.freqs.at(-1), axisLabel: { ...axisStyle().axisLabel, formatter: (f: number) => `${fmtValue(f)} Hz`, hideOverlap: true, showMaxLabel: false } },
    yAxis: { ...axisStyle(), type: "value", scale: true, boundaryGap: ["0%", "10%"] },
    tooltip: {
      ...baseOption().tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: cssColor("foreground") } },
      formatter: (items: { seriesIndex: number; value: [number, number]; color: string }[]) =>
        tooltip(`${fmtValue(items[0]?.value[0] ?? 0)} Hz`, items.map((i) => ({ text: `${i.value[1].toFixed(1)} dB  ${AXES[i.seriesIndex].toUpperCase()}`, color: i.color }))),
    },
    series: AXES.map((a, i) => ({
      type: "line", symbol: "none", color: cssColor(slotVar(i + 1)), lineStyle: { width: 1.5, type: LINE[a] },
      data: s.freqs.map((f, k) => [f, s.psd[a]?.[k] ?? null]),
      ...(i === 0 && {
        markLine: {
          silent: true, animation: false, symbol: "none",
          lineStyle: { color: cssColor("foreground"), type: "dashed", width: 1 },
          label: { position: "end", distance: -12, color: cssColor("foreground"), backgroundColor: cssColor("card"), fontSize: 11 },
          // Markers too close to tell apart share one label.
          data: [...Map.groupBy(s.markers.map((m, k) => ({ ...m, k })), (m) => Math.round((m.hz / (s.freqs.at(-1) || 1)) * 50)).values()]
            .flatMap((near) => near.map((m, n) => ({ xAxis: m.hz, label: { formatter: n ? "" : near.map((x) => x.k + 1).join(", ") } }))),
        },
      }),
    })),
  };
}

function heatOption(
  g: NonNullable<Spectrum["spectrogram"]>, columns: [number, number][], rows: [number, number][], range: [number, number], width: number,
): echarts.EChartsCoreOption {
  const data = g.db.flatMap((column, i) => column.flatMap((db, j) => (db === null || !columns[i] || !rows[j] ? [] : [[i, j, db]])));
  const levels = data.map((d) => d[2]).sort((a, b) => a - b);
  // The lowest and highest 1 % share the end colours, so that one spike does not flatten the rest.
  const pick = (q: number) => levels[Math.floor(q * (levels.length - 1))] ?? 0;
  return {
    ...baseOption(),
    grid: { ...baseOption().grid, right: HEAT_RIGHT },
    xAxis: timeAxis(range, width),
    yAxis: { ...axisStyle(), type: "value", min: 0, max: rows.at(-1)![1], splitLine: { show: false }, axisLabel: { ...axisStyle().axisLabel, formatter: (f: number) => `${fmtValue(f)}`, showMaxLabel: false } },
    visualMap: {
      type: "continuous", dimension: 2, min: pick(0.01), max: pick(0.99), right: 4, top: 14, itemHeight: 170, itemWidth: 10,
      inRange: { color: [cssColor("time-early"), cssColor("series-1"), cssColor("time-late")] },
      textStyle: { color: cssColor("muted-foreground"), fontSize: 11 }, formatter: (v: number) => `${Math.round(v)} dB`, calculable: false, text: [`${Math.round(pick(0.99))} dB`, `${Math.round(pick(0.01))} dB`],
    },
    tooltip: {
      ...baseOption().tooltip, trigger: "item",
      formatter: ({ value: [i, j, db] }: { value: number[] }) => tooltip(`${fmtT(g.t[i])}, ${fmtValue(g.f[j])} Hz`, [{ text: `${db.toFixed(1)} dB` }]),
    },
    series: [{
      type: "custom", data, dimensions: ["column", "row", "db"], encode: { tooltip: [2] }, clip: true, progressive: 4000,
      renderItem: (_: unknown, api: { value: (d: number) => number; coord: (p: number[]) => number[]; visual: (v: string) => string }) => {
        const [[x0, x1], [y0, y1]] = [columns[api.value(0)], rows[api.value(1)]];
        const [left, top] = api.coord([x0, y1]);
        const [right, bottom] = api.coord([x1, y0]);
        return { type: "rect", shape: { x: left, y: top, width: right - left + 0.5, height: bottom - top + 0.5 }, style: { fill: api.visual("color") } };
      },
    }],
  };
}
