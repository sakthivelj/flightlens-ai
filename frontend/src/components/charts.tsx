"use client";

import { useEffect, useRef, useState } from "react";
import { LineChart, ScatterChart } from "echarts/charts";
import { GridComponent, MarkAreaComponent, MarkLineComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { ChevronLeft, ChevronRight, Maximize2, ZoomIn, ZoomOut } from "lucide-react";
import { STATUS } from "@/components/status";
import { Button } from "@/components/ui/button";
import { getSeries } from "@/lib/api";
import { clampRange, fmtT, fmtValue, isMarker, modeAt, modeSlots, valueAt, type Range } from "@/lib/flight";
import { cssColor, slotVar, useAnalysis, useDark, useSlowCursor, useTime } from "@/lib/store";
import type { Analysis, ChartSpec, SeriesResponse } from "@/lib/types";
import { cn } from "@/lib/utils";

echarts.use([
  LineChart, ScatterChart, GridComponent, TooltipComponent, MarkLineComponent, MarkAreaComponent, VisualMapComponent, CanvasRenderer,
]);

// Fixed plot margins, so pixels convert to time without asking the chart.
export const LEFT = 60;
export const RIGHT = 14;
const TOP = 8;
const HEIGHT = 256; // h-64
const BOTTOM = 28;
const STEPS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];

export function Charts({ specs }: { specs: ChartSpec[] }) {
  const { duration_s } = useAnalysis().analysis;
  if (!specs.length) return <p className="text-muted-foreground">This log has no data to chart here.</p>;
  return (
    <div className="grid gap-4">
      <RangeToolbar full={[0, duration_s]} />
      {specs.map((spec) => <ChartPanel key={spec.id} spec={spec} />)}
    </div>
  );
}

/** Like clampRange, for a time axis that does not have to start at zero. */
export function clampTo([a, b]: Range, [lo, hi]: Range): Range | null {
  const r = clampRange([a - lo, b - lo], hi - lo);
  return r && [r[0] + lo, r[1] + lo];
}

export function RangeToolbar({ full }: { full: Range }) {
  const { range, setRange } = useTime();
  const [a, b] = range ?? full;
  const width = b - a;
  const zoom = (factor: number) => {
    const { cursor } = useTime.getState();
    const centre = cursor !== null && cursor >= a && cursor <= b ? cursor : (a + b) / 2;
    setRange(clampTo([centre - (width * factor) / 2, centre + (width * factor) / 2], full));
  };
  const pan = (by: number) => setRange(clampTo([a + width * by, b + width * by], full));
  const actions = [
    ["Zoom in", ZoomIn, () => zoom(0.5), false],
    ["Zoom out", ZoomOut, () => zoom(2), !range],
    ["Earlier", ChevronLeft, () => pan(-0.5), !range || a <= full[0]],
    ["Later", ChevronRight, () => pan(0.5), !range || b >= full[1]],
    ["Whole flight", Maximize2, () => setRange(null), !range],
  ] as const;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {actions.map(([label, Icon, run, disabled]) => (
        <Button key={label} variant="outline" size="icon" aria-label={label} title={label} disabled={disabled} onClick={run}><Icon /></Button>
      ))}
      <p className="ml-2 text-muted-foreground" aria-live="polite">
        <span className="tabular-nums text-foreground">{fmtT(a)} to {fmtT(b)}</span>. Drag across a chart to zoom.
      </p>
    </div>
  );
}

/** Moves the time cursor with the pointer. A drag selects a time range, a click jumps. */
export function useTimeDrag([t0, t1]: Range, zoom: ((range: Range) => void) | null) {
  const [drag, setDrag] = useState<Range | null>(null); // plot fractions 0 to 1
  const fraction = (e: React.PointerEvent) => {
    const box = e.currentTarget.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - box.left - LEFT) / (box.width - LEFT - RIGHT)));
  };
  const at = (f: number) => t0 + f * (t1 - t0);
  const handlers = {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.button) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      setDrag([fraction(e), fraction(e)]);
    },
    onPointerMove: (e: React.PointerEvent) => {
      const f = fraction(e);
      useTime.getState().setCursor(at(f));
      if (drag) setDrag([drag[0], f]);
    },
    onPointerUp: () => {
      if (!drag) return;
      if (Math.abs(drag[1] - drag[0]) <= 0.02) useTime.getState().jump(at(drag[1]));
      else zoom?.([at(Math.min(...drag)), at(Math.max(...drag))]);
      setDrag(null);
    },
    onPointerCancel: () => setDrag(null),
  };
  const overlay = drag && zoom && (
    <span className="absolute inset-y-0 border-x border-primary bg-primary/15" style={{ left: `${Math.min(...drag) * 100}%`, width: `${Math.abs(drag[1] - drag[0]) * 100}%` }} />
  );
  return { handlers, overlay };
}

/** `window` fixes the time range, for a chart that belongs to one incident. */
export function ChartPanel({ spec, window: fixed }: { spec: ChartSpec; window?: Range }) {
  const { id, analysis } = useAnalysis();
  const shared = useTime((s) => s.range);
  const range = fixed ?? shared;
  const dark = useDark();
  const plot = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [seen, setSeen] = useState(false);
  const [loaded, setLoaded] = useState<{ data: SeriesResponse; range: Range | null } | null>(null);
  const [error, setError] = useState<{ message: string; range: Range | null } | null>(null);

  const [t0, t1] = range ?? [0, analysis.duration_s];
  const { handlers, overlay } = useTimeDrag([t0, t1], fixed ? null : (r) => useTime.getState().setRange(clampRange(r, analysis.duration_s)));
  const time = spec.kind === "time";
  const missing = spec.channels.filter((c) => !analysis.channels[c]);
  const names = spec.channels.filter((c) => analysis.channels[c]);
  const nameKey = names.join(",");

  useEffect(() => {
    const el = plot.current!;
    const instance = echarts.init(el);
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(el);
    const see = new IntersectionObserver(([e]) => e.isIntersecting && setSeen(true), { rootMargin: "300px" });
    see.observe(el);
    // Charts render after the analysis has loaded, too late for the browser's own jump to #id.
    if (!fixed && location.hash === `#${spec.id}`) el.closest("figure")!.scrollIntoView();
    return () => {
      resize.disconnect();
      see.disconnect();
      instance.dispose();
    };
  }, [spec.id, fixed]);

  useEffect(() => {
    if (!seen || !nameKey) return;
    const abort = new AbortController();
    getSeries(id, nameKey.split(","), range, abort.signal)
      .then((data) => { setLoaded({ data, range }); setError(null); })
      .catch((e: Error) => abort.signal.aborted || setError({ message: e.message, range }));
    return () => abort.abort();
  }, [seen, id, nameKey, range]);

  useEffect(() => {
    if (!loaded) return;
    // Draw against the range the data was fetched for, so a zoom swaps axis and samples together.
    const shown = loaded.range ?? [0, analysis.duration_s] as Range;
    const width = plot.current!.clientWidth - LEFT - RIGHT;
    chart.current!.setOption(
      time ? timeOption(spec, loaded.data, analysis, shown, width) : scatterOption(spec, loaded.data, analysis),
      { notMerge: true },
    );
  }, [loaded, dark, spec, analysis, time]);

  const stale = loaded && loaded.range !== range;
  const csv = `/api/flights/${id}/export.csv?names=${encodeURIComponent(nameKey)}`;

  return (
    <figure id={fixed ? undefined : spec.id} className="min-w-0 scroll-mt-[calc(var(--strip)+1rem)] rounded-sm border bg-card">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-3 pt-3">
        <h3>{spec.title}{spec.unit && <span className="font-normal text-muted-foreground"> ({spec.unit})</span>}</h3>
        {time && <a href={csv} target="_blank" rel="noopener" className="text-primary underline underline-offset-4">CSV<span className="sr-only"> of {spec.title}</span></a>}
      </figcaption>

      {time ? <Legend spec={spec} names={names} data={loaded?.data} /> : (
        <p className="px-3 pt-1 text-muted-foreground">
          {names.map((n) => `${analysis.channels[n].label}, ${analysis.channels[n].unit}`).join(" (horizontal) against ")} (vertical). Darker and lighter points mark time, see the scale.
        </p>
      )}
      {missing.length > 0 && <p className="px-3 pt-1 text-unknown italic">Not in this log: {missing.join(", ")}</p>}

      <div
        className={cn("relative h-64 touch-pan-y select-none", stale && !error && "opacity-60")}
        {...(time && handlers)}
      >
        <div
          ref={plot} className="absolute inset-0" role="img"
          aria-label={`${spec.title}. ${time ? "Values at the time cursor are listed above the chart. Use the CSV link for all samples." : ""}`}
        />
        <div className="pointer-events-none absolute inset-y-0" style={{ left: LEFT, right: RIGHT }}>
          {time && <CursorLine t0={t0} t1={t1} />}
          {overlay}
        </div>
        {!names.length && <Overlay>This log has none of the channels for this chart.</Overlay>}
        {loaded && !Object.values(loaded.data).some((s) => s.t.length) && <Overlay>No samples in this time range</Overlay>}
        {names.length > 0 && !loaded && !error && <Overlay>Loading samples</Overlay>}
        {error && error.range === range && <Overlay><span className="text-critical">{error.message}</span></Overlay>}
      </div>
    </figure>
  );
}

export const Overlay = ({ children }: { children: React.ReactNode }) => (
  <p role="status" className="absolute inset-0 grid place-items-center bg-card/80 p-4 text-center">{children}</p>
);

/** Eight validated hues. Series past the eighth (12-cell packs) reuse a hue with a dashed line. */
export const seriesVar = (i: number) => slotVar((i % 8) + 1);
const lineType = (i: number) => (i < 8 ? "solid" : "dashed");

/** Written straight to the DOM: it moves on every frame of a replay. */
export function CursorLine({ t0, t1 }: { t0: number; t1: number }) {
  const line = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = line.current!; // the ref is cleared before this effect ends
    const show = ({ cursor }: { cursor: number | null }) => {
      el.hidden = cursor === null || cursor < t0 || cursor > t1;
      if (cursor !== null) el.style.left = `${(100 * (cursor - t0)) / (t1 - t0)}%`;
    };
    show(useTime.getState());
    return useTime.subscribe(show);
  }, [t0, t1]);
  return <span ref={line} hidden className="absolute top-2 bottom-7 w-px bg-foreground" />;
}

/** Series key plus the recorded value at the time cursor. */
function Legend({ spec, names, data }: { spec: ChartSpec; names: string[]; data?: SeriesResponse }) {
  const { channels } = useAnalysis().analysis;
  const cursor = useSlowCursor();
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-0.5 px-3 pt-1">
      {names.map((n) => {
        const value = cursor !== null && data?.[n] ? valueAt(data[n], cursor) : null;
        return (
          <li key={n} className="flex items-center gap-2" title={`Source: ${channels[n].source}`}>
            <span aria-hidden className="w-4 border-t-2" style={{ borderColor: `var(--${seriesVar(spec.channels.indexOf(n))})`, borderStyle: lineType(spec.channels.indexOf(n)) }} />
            <span className="text-muted-foreground">{channels[n].label}</span>
            {cursor !== null && data && <b className="tabular-nums">{value === null ? "no data" : `${fmtValue(value)} ${channels[n].unit}`}</b>}
          </li>
        );
      })}
    </ul>
  );
}

export const axisStyle = () => ({
  axisLabel: { color: cssColor("muted-foreground"), fontFamily: "B612", fontSize: 11 },
  axisLine: { lineStyle: { color: cssColor("border") } },
  axisTick: { show: false },
  splitLine: { lineStyle: { color: cssColor("grid") } },
});

export const baseOption = () => ({
  animation: false,
  textStyle: { fontFamily: "B612" },
  grid: { left: LEFT, right: RIGHT, top: TOP, bottom: BOTTOM, outerBoundsMode: "none" },
  tooltip: {
    confine: true,
    backgroundColor: cssColor("raised"),
    borderColor: cssColor("control"),
    textStyle: { color: cssColor("foreground"), fontSize: 12, fontFamily: "B612" },
  },
});

/** Tooltip as DOM text nodes: names and messages from a log can never become markup. */
export function tooltip(heading: string, rows: { text: string; color?: string }[]): HTMLElement {
  const root = document.createElement("div");
  root.style.cssText = "max-width:260px;white-space:normal";
  for (const { text, color } of [{ text: heading, color: undefined }, ...rows]) {
    const line = document.createElement("div");
    if (color) {
      const key = document.createElement("span");
      key.style.cssText = "display:inline-block;width:14px;height:2px;margin-right:6px;vertical-align:middle";
      key.style.background = color;
      line.append(key);
    }
    line.append(text);
    root.append(line);
  }
  return root;
}

export function timeAxis([t0, t1]: Range, width: number) {
  const step = STEPS.find((s) => (t1 - t0) / s <= Math.max(3, width / 90)) ?? 14400;
  const first = Math.ceil(t0 / step);
  const ticks = Array.from({ length: Math.floor(t1 / step) - first + 1 }, (_, i) => (first + i) * step);
  return {
    ...axisStyle(), type: "value", min: t0, max: t1, splitLine: { show: false },
    axisLabel: { ...axisStyle().axisLabel, customValues: ticks, formatter: (t: number) => fmtT(t, t1 - t0 < 5 ? 1 : 0) },
  };
}

/** Samples for a line. One alone between two gaps has no line, so it is drawn as a dot. */
export function linePoints(s: SeriesResponse[string], zero = 0) {
  const gap = (j: number) => s.v[j] === null || s.v[j] === undefined;
  return s.t.map((t, j) => (!gap(j) && gap(j - 1) && gap(j + 1) ? { value: [t - zero, s.v[j]], symbol: "circle", symbolSize: 3 } : [t - zero, s.v[j]]));
}

function timeOption(spec: ChartSpec, data: SeriesResponse, a: Analysis, [t0, t1]: Range, width: number): echarts.EChartsCoreOption {
  const slots = modeSlots(a.modes);
  const markers = a.events.filter((e) => isMarker(e) && e.t >= t0 && e.t <= t1);
  const muted = cssColor("muted-foreground");
  const series = spec.channels.flatMap((name, i) => {
    const s = data[name];
    if (!s) return [];
    return [{
      name, type: "line", symbol: "none", connectNulls: false, silent: true,
      lineStyle: { width: 1.5, type: lineType(i) }, color: cssColor(seriesVar(i)),
      data: linePoints(s),
    }];
  });

  return {
    ...baseOption(),
    xAxis: timeAxis([t0, t1], width),
    yAxis: { ...axisStyle(), type: "value", scale: true, boundaryGap: ["0%", "14%"], axisLabel: { ...axisStyle().axisLabel, formatter: fmtValue } },
    tooltip: {
      ...baseOption().tooltip, trigger: "axis", axisPointer: { type: "none" },
      formatter: () => {
        const t = useTime.getState().cursor ?? t0;
        const near = markers.filter((e) => Math.abs(e.t - t) < (t1 - t0) * 0.008).slice(0, 4);
        return tooltip(`${fmtT(t)}, ${modeAt(a.modes, t) ?? "mode not logged"}`, [
          ...spec.channels.flatMap((name, i) => {
            if (!data[name]) return [];
            const v = valueAt(data[name], t);
            const { label, unit } = a.channels[name];
            return [{ text: `${v === null ? "no data" : `${fmtValue(v)} ${unit}`}  ${label}`, color: cssColor(seriesVar(i)) }];
          }),
          ...near.map((e) => ({ text: `${fmtT(e.t)} ${STATUS[e.status].label}: ${e.title}` })),
        ]);
      },
    },
    series: [
      ...series,
      {
        // Annotations. Its points stretch the y axis so every threshold line is in view.
        type: "line", symbol: "none", silent: true, lineStyle: { opacity: 0 },
        data: spec.lines.map((l) => [t0, l.value]),
        markArea: {
          silent: true,
          data: a.modes.filter((m) => m.t1 > t0 && m.t0 < t1).map((m) => {
            const from = Math.max(m.t0, t0);
            const to = Math.min(m.t1, t1);
            return [{
              name: m.name, xAxis: from,
              itemStyle: { color: cssColor(slotVar(slots.get(m.name))), opacity: 0.09 },
              label: {
                show: ((to - from) / (t1 - t0)) * width > m.name.length * 7 + 6,
                position: "insideTop", color: muted, fontSize: 10, formatter: () => m.name,
              },
            }, { xAxis: to }];
          }),
        },
        markLine: {
          silent: true, animation: false, symbol: "none",
          data: [
            ...spec.lines.map((l) => ({
              yAxis: l.value,
              lineStyle: { color: cssColor(l.status === "critical" || l.status === "warning" ? l.status : "information"), type: "dashed", width: 1.5 },
              label: { position: "insideEndBottom", color: cssColor("foreground"), fontSize: 10, formatter: () => `${STATUS[l.status].label}: ${l.label}` },
            })),
            ...markers.map((e) => [{
              xAxis: e.t, y: HEIGHT - BOTTOM, symbol: "none",
              lineStyle: { color: cssColor(e.status === "critical" || e.status === "warning" ? e.status : "information"), type: e.confirmed ? "solid" : "dotted", width: 1, opacity: 0.7 },
              label: { show: false },
            }, {
              xAxis: e.t, y: TOP + 4, symbol: e.status === "critical" ? "diamond" : e.status === "warning" ? "triangle" : "circle", symbolSize: 8,
            }]),
          ],
        },
      },
    ],
  };
}

function scatterOption(spec: ChartSpec, data: SeriesResponse, a: Analysis): echarts.EChartsCoreOption {
  const [xName, yName] = spec.channels;
  const x = data[xName];
  const y = data[yName];
  // Pair only samples logged at the same instant.
  const yAt = new Map(y?.t.map((t, i) => [t, y.v[i]]));
  const points = (x?.t ?? []).flatMap((t, i) => {
    const v = yAt.get(t);
    return x.v[i] === null || v === null || v === undefined ? [] : [[x.v[i], v, t]];
  });
  const axis = () => ({ ...axisStyle(), type: "value", scale: true, axisLabel: { ...axisStyle().axisLabel, formatter: fmtValue } });
  return {
    ...baseOption(),
    grid: { ...baseOption().grid, right: 90 },
    xAxis: axis(),
    yAxis: axis(),
    visualMap: {
      type: "continuous", dimension: 2, min: points[0]?.[2] ?? 0, max: points.at(-1)?.[2] ?? 1, right: 6, top: 8, itemHeight: 150, itemWidth: 10,
      inRange: { color: [cssColor("time-early"), cssColor("time-late")] },
      textStyle: { color: cssColor("muted-foreground"), fontSize: 11 }, formatter: (t: number) => fmtT(t, 0), calculable: true,
    },
    tooltip: {
      ...baseOption().tooltip, trigger: "item",
      formatter: ({ value: [vx, vy, t] }: { value: number[] }) => tooltip(fmtT(t), [xName, yName].map((n, i) => ({
        text: `${fmtValue(i ? vy : vx)} ${a.channels[n].unit}  ${a.channels[n].label}`,
      }))),
    },
    series: [{ type: "scatter", symbolSize: 5, data: points }],
  };
}
