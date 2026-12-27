"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { axisStyle, baseOption, tooltip } from "@/components/charts";
import { fmtValue } from "@/lib/flight";
import { cssColor, useDark } from "@/lib/store";

export interface TrendPoint {
  id: string;
  name: string;
  when: string; // for display
  value: number | null; // null: not available for that flight, which leaves a gap
  note: string;
  apart: boolean; // simulated, or with time on the ground: must not be joined to the other flights
}

/** One figure over the flights of a drone, evenly spaced in order of date. No trend line: a few flights cannot support one. */
export function Trend({ label, unit, points }: { label: string; unit: string; points: TrendPoint[] }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const dark = useDark();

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
    chart.current!.setOption({
      ...baseOption(),
      xAxis: { ...axisStyle(), type: "category", data: points.map((_, i) => String(i + 1)) },
      yAxis: { ...axisStyle(), type: "value", scale: true, boundaryGap: ["10%", "10%"], axisLabel: { ...axisStyle().axisLabel, formatter: fmtValue } },
      tooltip: {
        ...baseOption().tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: cssColor("foreground") } },
        formatter: ([p]: { dataIndex: number }[]) => {
          const { name, when, value, note } = points[p.dataIndex];
          return tooltip(`${p.dataIndex + 1}. ${name}`, [{ text: when }, { text: value === null ? "Not available" : `${fmtValue(value)} ${unit}` }, ...(note ? [{ text: note }] : [])]);
        },
      },
      series: [
        { type: "line", symbol: "circle", symbolSize: 7, connectNulls: false, lineStyle: { width: 1.5 }, color: cssColor("series-1"), data: points.map((p) => (p.apart ? null : p.value)) },
        { type: "scatter", symbol: "emptyDiamond", symbolSize: 11, color: cssColor("series-2"), data: points.map((p) => (p.apart ? p.value : null)) },
      ],
    }, { notMerge: true });
  }, [points, unit, dark]);

  return (
    <figure className="min-w-0 rounded-sm border bg-card">
      <figcaption className="px-3 pt-3"><h3>{label}{unit && <span className="font-normal text-muted-foreground"> ({unit})</span>}</h3></figcaption>
      <div ref={el} className="h-52" role="img" aria-label={`${label}: ${points.map((p, i) => `flight ${i + 1}, ${p.name}, ${p.value === null ? "not available" : `${fmtValue(p.value)} ${unit}`}`).join("; ")}`} />
    </figure>
  );
}
