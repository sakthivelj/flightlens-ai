"use client";

import { useEffect, useRef } from "react";
import type { Feed } from "@/lib/feed";
import { fmtT, modeAt } from "@/lib/flight";
import { useAnalysis, useTime } from "@/lib/store";

const TILES = [
  ["alt", "Altitude", 1],
  ["gps_speed", "Ground speed", 1],
  ["batt_volt", "Battery voltage", 2],
  ["batt_curr", "Battery current", 1],
] as const;
/** Channels the replay reads. */
export const REPLAY_CHANNELS = ["roll", "pitch", "yaw", ...TILES.map(([name]) => name as string)];

const LADDER = [-60, -45, -30, -20, -10, 10, 20, 30, 45, 60];
const DEG = 1.6; // pixels per degree of pitch
const CARDINAL = { 0: "N", 45: "NE", 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W", 315: "NW" } as Record<number, string>;
const MISSING = "Not recorded";

/** Cockpit view of the recorded values. Written straight to the DOM on every frame. */
export function Instruments({ feed }: { feed: Feed }) {
  const { analysis } = useAnalysis();
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const part = (name: string) => root.current!.querySelector<HTMLElement>(`[data-part="${name}"]`)!;
    const parts = Object.fromEntries(["horizon", "attitude", "card", "needle", "roll", "pitch", "yaw", "time", "mode", ...TILES.map(([n]) => n)].map((n) => [n, part(n)]));
    const write = (name: string, text: string) => { if (parts[name].textContent !== text) parts[name].textContent = text; };
    const number = (v: number | null | undefined, digits: number, unit: string) =>
      v === undefined ? "Loading" : v === null ? MISSING : `${v.toFixed(digits).replace(/^-(?=[0.]+$)/, "")}${unit === "°" ? "" : " "}${unit}`; // no "-0.0"

    const show = ({ cursor }: { cursor: number | null }) => {
      const t = cursor ?? 0;
      const a = feed.attitude(t);
      parts.horizon.style.display = parts.attitude.style.display = a ? "" : "none";
      if (a) {
        parts.attitude.setAttribute("transform", `rotate(${-a[0]}) translate(0 ${Math.max(-90, Math.min(90, a[1])) * DEG})`);
      }
      for (const name of ["roll", "pitch", "yaw"]) write(name, number(feed.value(name, t), 0, "°"));
      const yaw = a ? a[2] : null;
      parts.card.style.display = parts.needle.style.display = yaw === null ? "none" : "";
      if (yaw !== null) parts.card.setAttribute("transform", `rotate(${-yaw})`);
      for (const [name, , digits] of TILES) write(name, number(feed.value(name, t), digits, analysis.channels[name]?.unit ?? ""));
      write("time", fmtT(t));
      write("mode", modeAt(analysis.modes, t) ?? MISSING);
    };
    show(useTime.getState());
    return useTime.subscribe(show);
  }, [feed, analysis]);

  return (
    <div ref={root} role="group" aria-label="Instruments" className="flex flex-wrap items-stretch gap-px overflow-hidden rounded-sm border bg-border">
      <figure className="flex grow items-center gap-3 bg-card p-3">
        <svg viewBox="-60 -60 120 120" className="size-28 shrink-0" role="img" aria-label="Artificial horizon. Roll and pitch are given next to it.">
          <clipPath id="horizon-clip"><circle r="56" /></clipPath>
          <circle r="56" className="fill-raised" />
          <g data-part="horizon" clipPath="url(#horizon-clip)">
            <g data-part="attitude">
              <rect x="-200" y="-400" width="400" height="400" fill="#2f6fa8" />
              <rect x="-200" y="0" width="400" height="400" fill="#7a5230" />
              <path d="M-200 0H200" stroke="#fff" strokeWidth="1.5" />
              {LADDER.map((d) => (
                <g key={d} transform={`translate(0 ${-d * DEG})`}>
                  <path d={Math.abs(d) % 20 === 10 ? "M-10 0H10" : "M-18 0H18"} stroke="#fff" />
                  <text x="22" y="3" fontSize="9" fill="#fff">{Math.abs(d)}</text>
                </g>
              ))}
            </g>
            <path d="M-34 0H-12L-6 6M34 0H12L6 6" fill="none" stroke="#ffd34d" strokeWidth="3" />
            <circle r="2" fill="#ffd34d" />
          </g>
          <circle r="56" fill="none" strokeWidth="2" className="stroke-control" />
        </svg>
        <dl className="min-w-24"><Value label="Roll" part="roll" /><Value label="Pitch" part="pitch" /></dl>
      </figure>
      <figure className="flex grow items-center gap-3 bg-card p-3">
        <svg viewBox="-60 -60 120 120" className="size-28 shrink-0" role="img" aria-label="Compass. The heading is given next to it.">
          <circle r="56" strokeWidth="2" className="fill-raised stroke-control" />
          <g data-part="card">
            {Array.from({ length: 24 }, (_, i) => i * 15).map((d) => (
              <g key={d} transform={`rotate(${d})`}>
                <path d={d % 45 ? "M0 -54V-49" : "M0 -54V-46"} strokeWidth="1.5" className="stroke-foreground" />
                {d % 45 === 0 && <text y="-33" textAnchor="middle" fontSize={d % 90 ? 9 : 14} fontWeight="bold" className="fill-foreground">{CARDINAL[d]}</text>}
              </g>
            ))}
          </g>
          <g data-part="needle">
            <path d="M0 -58L5 -48H-5Z" fill="#f47230" />
            <path d="M0 -20L10 14L0 7L-10 14Z" className="fill-primary" />
          </g>
        </svg>
        <dl className="min-w-24"><Value label="Heading" part="yaw" /></dl>
      </figure>
      <dl className="grid grow-[4] basis-72 grid-cols-2 gap-px sm:grid-cols-3">
        <Tile label="Time" part="time" />
        <Tile label="Flight mode" part="mode" />
        {TILES.map(([name, label]) => <Tile key={name} label={label} part={name} />)}
      </dl>
    </div>
  );
}

const Value = ({ label, part }: { label: string; part: string }) => (
  <div><dt className="text-muted-foreground">{label}</dt><dd data-part={part} className="text-base font-bold tabular-nums" /></div>
);
const Tile = ({ label, part }: { label: string; part: string }) => (
  <div className="min-w-0 bg-card p-3"><dt className="text-muted-foreground">{label}</dt><dd data-part={part} className="text-lg font-bold break-words tabular-nums" /></div>
);
