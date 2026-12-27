"use client";

import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts/core";
import {
  axisStyle, baseOption, clampTo, CursorLine, LEFT, linePoints, Overlay, RangeToolbar, RIGHT, seriesVar, timeAxis, tooltip, useTimeDrag,
} from "@/components/charts";
import { TimeSlider } from "@/components/time-slider";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { getSeries } from "@/lib/api";
import { ALIGN, zeroOf, type Align, type Compared } from "@/lib/compare";
import { fmtT, fmtValue, valueAt, type Range } from "@/lib/flight";
import { cssColor, useDark, useSlowCursor, useTime } from "@/lib/store";
import type { SeriesResponse } from "@/lib/types";

const CHANNELS = [
  "alt", "gps_speed", "climb", "throttle", "roll", "pitch", "batt_volt", "batt_curr", "batt_power", "batt_mah", "batt_temp",
  "vibe_x", "vibe_y", "vibe_z", "px4_vibe", "motor_spread", "gps_sats", "gps_hdop", "gps_hacc",
];
const LEAD = 10; // seconds shown before the moment that the flights are aligned to

/** A flight on the common time axis. `slot` keeps its colour the same everywhere on the page. */
interface Line {
  flight: Compared;
  slot: number;
  zero: number; // log time of the common zero
}

export function CompareCharts({ flights }: { flights: Compared[] }) {
  const aligned = (a: Align) => flights.every((f) => zeroOf(f.analysis, a) !== null);
  const [choice, setChoice] = useState<Align | null>(null);
  const [view, setView] = useState("overlap");
  const align = choice ?? (aligned("takeoff") ? "takeoff" : aligned("arming") ? "arming" : "start");
  const lines = flights.flatMap((flight, slot): Line[] => {
    const zero = zeroOf(flight.analysis, align);
    return zero === null ? [] : [{ flight, slot, zero }];
  });
  const absent = flights.filter((f) => f.analysis.performance && zeroOf(f.analysis, align) === null);
  const old = align === "start" ? [] : flights.filter((f) => !f.analysis.performance);
  const full: Range = [
    align === "start" ? 0 : -Math.min(LEAD, Math.max(0, ...lines.map((l) => l.zero))),
    Math.max(1, ...lines.map((l) => l.flight.analysis.duration_s - l.zero)),
  ];
  const channels = CHANNELS.filter((c) => lines.some((l) => l.flight.analysis.channels[c]));

  // A zoom or cursor belongs to one time axis, so it means nothing on another one.
  useEffect(() => () => useTime.setState({ cursor: null, range: null, playing: false }), [align, full[0], full[1]]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <ToggleGroup type="single" value={view} onValueChange={(v) => v && setView(v)} aria-label="Arrangement of the graphs">
          <ToggleGroupItem value="overlap">Overlapping</ToggleGroupItem>
          <ToggleGroupItem value="side">Side by side</ToggleGroupItem>
        </ToggleGroup>
        <label className="flex items-center gap-2">Zero is
          <select value={align} onChange={(e) => setChoice(e.target.value as Align)} className="h-9 rounded-sm border border-control bg-card px-2">
            {ALIGN.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <RangeToolbar full={full} />
      </div>
      <label className="grid gap-1">Time in the graphs
        <TimeSlider label="Time in the graphs" min={full[0]} max={full[1]} className="h-6 w-full accent-primary" />
      </label>
      {align === "takeoff" && lines.some((l) => l.flight.analysis.performance!.airborne!.length > 1) && (
        <p className="text-muted-foreground">Logs with several flights are aligned to the first takeoff.</p>
      )}
      {absent.length > 0 && (
        <p className="text-unknown italic">
          Not drawn, because the log does not record the time of {align === "takeoff" ? "the takeoff" : "arming"}: {absent.map((f) => f.filename).join(", ")}. Choose Start of log to see it.
        </p>
      )}
      {old.length > 0 && <p className="text-unknown italic">Not drawn, because an earlier version analysed the log: {old.map((f) => f.filename).join(", ")}. Upload it again, or choose Start of log.</p>}
      {channels.map((c) => <Panel key={c} channel={c} lines={lines} full={full} side={view === "side"} />)}
    </div>
  );
}

function Panel({ channel, lines, full, side }: { channel: string; lines: Line[]; full: Range; side: boolean }) {
  const range = useTime((s) => s.range);
  const box = useRef<HTMLElement>(null);
  const [seen, setSeen] = useState(false);
  const [loaded, setLoaded] = useState<{ data: Record<string, SeriesResponse[string]>; zeros: Record<string, number>; range: Range } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const info = lines.map((l) => l.flight.analysis.channels[channel]);
  const { label, unit } = info.find(Boolean)!;
  // The same quantity can be logged in another unit, which must not share an axis.
  const drawn = lines.filter((_, i) => info[i]?.unit === unit);
  const absent = lines.filter((_, i) => !info[i]);
  const other = lines.filter((_, i) => info[i] && info[i].unit !== unit);
  const [t0, t1] = range ?? full;
  const key = [t0, t1, ...drawn.map((l) => `${l.flight.id}@${l.zero}`)].join();

  useEffect(() => {
    const see = new IntersectionObserver(([e]) => e.isIntersecting && setSeen(true), { rootMargin: "300px" });
    see.observe(box.current!);
    return () => see.disconnect();
  }, []);

  useEffect(() => {
    if (!seen) return;
    const abort = new AbortController();
    void Promise.allSettled(drawn.map(async (l) => [l.flight.id, (await getSeries(l.flight.id, [channel], [t0 + l.zero, t1 + l.zero], abort.signal, 1500))[channel]] as const))
      .then((all) => {
        if (abort.signal.aborted) return;
        const got = all.flatMap((r) => (r.status === "fulfilled" && r.value[1] ? [r.value] : []));
        setLoaded({ data: Object.fromEntries(got), zeros: Object.fromEntries(drawn.map((l) => [l.flight.id, l.zero])), range: [t0, t1] });
        setError(all.flatMap((r, i) => (r.status === "rejected" ? [`${drawn[i].flight.filename} could not be loaded. ${(r.reason as Error).message}`] : [])).join(" ") || null);
      });
    return () => abort.abort();
    // `key` stands for everything that decides what to load.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seen, channel, key]);

  // Samples of a flight that was since removed, or aligned differently, must not be drawn.
  const shown = drawn.filter((l) => loaded?.data[l.flight.id] && loaded.zeros[l.flight.id] === l.zero);
  const values = shown.flatMap((l) => loaded!.data[l.flight.id].v.filter((v) => v !== null));
  const limits: Range | null = values.length ? [values.reduce((a, b) => Math.min(a, b)), values.reduce((a, b) => Math.max(a, b))] : null;
  const plot = (some: Line[]) => (
    <Plot lines={some.filter((l) => shown.includes(l))} names={some.map((l) => l.flight.filename)} data={loaded?.data ?? {}} range={loaded?.range ?? [t0, t1]} limits={limits} full={full} title={label} unit={unit}>
      {!loaded || some.some((l) => loaded.zeros[l.flight.id] !== l.zero) ? <Overlay>Loading samples</Overlay>
        : !error && !some.some((l) => shown.includes(l) && loaded.data[l.flight.id].t.length) && <Overlay>No samples in this time range</Overlay>}
    </Plot>
  );

  return (
    <figure ref={box} className="min-w-0 rounded-sm border bg-card">
      <figcaption className="px-3 pt-3"><h3>{label}{unit && <span className="font-normal text-muted-foreground"> ({unit})</span>}</h3></figcaption>
      {error && <p role="alert" className="px-3 pt-1 text-critical">{error}</p>}
      {absent.length > 0 && <p className="px-3 pt-1 text-unknown italic">Not recorded: {absent.map((l) => l.flight.filename).join(", ")}</p>}
      {other.length > 0 && <p className="px-3 pt-1 text-unknown italic">Not drawn, because the unit differs: {other.map((l) => l.flight.filename).join(", ")}</p>}
      {side ? (
        <div className="grid lg:grid-cols-2">
          {drawn.map((l) => (
            <div key={l.flight.id} className="min-w-0">
              <Legend lines={[l]} channel={channel} data={loaded?.data} />
              {plot([l])}
            </div>
          ))}
        </div>
      ) : <><Legend lines={drawn} channel={channel} data={loaded?.data} />{plot(drawn)}</>}
    </figure>
  );
}

function Legend({ lines, channel, data }: { lines: Line[]; channel: string; data?: Record<string, SeriesResponse[string]> }) {
  const cursor = useSlowCursor();
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-0.5 px-3 pt-1">
      {lines.map(({ flight, slot, zero }) => {
        const { source, unit } = flight.analysis.channels[channel];
        const samples = data?.[flight.id];
        const value = cursor !== null && samples ? valueAt(samples, cursor + zero) : null;
        return (
          <li key={flight.id} className="flex min-w-0 items-center gap-2" title={`Source: ${source}`}>
            <Swatch slot={slot} />
            <span className="break-all text-muted-foreground">{flight.filename}</span>
            {cursor !== null && samples && <b className="whitespace-nowrap tabular-nums">{value === null ? "no data" : `${fmtValue(value)} ${unit}`}</b>}
          </li>
        );
      })}
    </ul>
  );
}

export const Swatch = ({ slot }: { slot: number }) => (
  <span aria-hidden className="w-4 shrink-0 border-t-2" style={{ borderColor: `var(--${seriesVar(slot)})` }} />
);

function Plot({ lines, names, data, range, limits, full, title, unit, children }: {
  lines: Line[]; names: string[]; data: Record<string, SeriesResponse[string]>; range: Range; limits: Range | null; full: Range; title: string; unit: string; children: React.ReactNode;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const dark = useDark();
  const { handlers, overlay } = useTimeDrag(range, (r) => useTime.getState().setRange(clampTo(r, full)));

  useEffect(() => {
    const instance = echarts.init(el.current!);
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(el.current!);
    return () => {
      resize.disconnect();
      instance.dispose();
    };
  }, []);

  useEffect(() => {
    // The same scale in every plot, or side by side would mislead.
    const pad = limits ? (limits[1] - limits[0] || Math.abs(limits[1]) || 1) * 0.06 : 0;
    chart.current!.setOption({
      ...baseOption(),
      xAxis: timeAxis(range, el.current!.clientWidth - LEFT - RIGHT),
      yAxis: { ...axisStyle(), type: "value", ...(limits && { min: limits[0] - pad, max: limits[1] + pad }), axisLabel: { ...axisStyle().axisLabel, formatter: fmtValue, showMinLabel: false, showMaxLabel: false } },
      tooltip: {
        ...baseOption().tooltip, trigger: "axis", axisPointer: { type: "none" },
        formatter: () => {
          const t = useTime.getState().cursor;
          if (t === null) return "";
          return tooltip(fmtT(t), lines.map((l) => {
            const v = valueAt(data[l.flight.id], t + l.zero);
            return { text: `${v === null ? "no data" : `${fmtValue(v)} ${unit}`}  ${l.flight.filename}`, color: cssColor(seriesVar(l.slot)) };
          }));
        },
      },
      series: lines.map((l) => ({
        type: "line", symbol: "none", connectNulls: false, silent: true, lineStyle: { width: 1.5 }, color: cssColor(seriesVar(l.slot)),
        data: linePoints(data[l.flight.id], l.zero),
      })),
    }, { notMerge: true });
  });

  return (
    <div className="relative h-64 touch-pan-y select-none" {...handlers}>
      <div ref={el} className="absolute inset-0" role="img" data-dark={dark} aria-label={`${title} of ${names.join(", ")}. Values at the time cursor are listed above the graph.`} />
      <div className="pointer-events-none absolute inset-y-0" style={{ left: LEFT, right: RIGHT }}>
        <CursorLine t0={range[0]} t1={range[1]} />
        {overlay}
      </div>
      {children}
    </div>
  );
}
