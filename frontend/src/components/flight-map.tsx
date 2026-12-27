"use client";

import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useMemo, useRef, useState } from "react";
import type { CameraOptions, Map as MapLibre, MapMouseEvent, StyleSpecification } from "maplibre-gl";
import { fmtT, isMarker, modeRuns, modeSlots, positionAt } from "@/lib/flight";
import { nearMission, noPosition, vehicleAt } from "@/lib/replay";
import { cssColor, slotVar, useAnalysis, useDark, useTime } from "@/lib/store";
import { cn } from "@/lib/utils";

const BASEMAP = "https://tiles.openfreemap.org/styles/liberty";

/** Marker element. Text goes through textContent because event titles come from the log. */
function pin(text: string, title: string, className: string) {
  const el = document.createElement("div");
  el.className = `grid h-5 min-w-5 px-0.5 place-items-center rounded-full border-2 border-white text-[11px] font-bold leading-none ${className}`;
  el.textContent = text;
  el.title = title;
  return el;
}

/** The vehicle: an arrow when its heading is known, otherwise a dot. A dashed ring marks a position that is no longer current. */
function vehiclePin() {
  const el = document.createElement("div");
  el.className = "group pointer-events-none size-7";
  el.innerHTML = `<svg viewBox="-14 -14 28 28" stroke="#fff" stroke-width="1.5" fill="#0b648c">
    <circle r="12" fill="none" stroke="#fff" stroke-width="3" class="hidden group-data-held:block" />
    <circle r="12" fill="none" stroke="#10233a" stroke-width="1.5" stroke-dasharray="4 3" class="hidden group-data-held:block" />
    <circle r="7" class="group-data-heading:hidden" />
    <path d="M0 -11 L7 9 L0 5 L-7 9 Z" class="hidden group-data-heading:block" /></svg>`;
  return el;
}

/** `heading` in degrees comes from recorded data, or is null. `className` sets the height. */
export function FlightMap({ basemap, heading, className }: { basemap: boolean; heading?: (t: number) => number | null; className?: string }) {
  const { track, modes, events } = useAnalysis().analysis;
  const dark = useDark();
  const container = useRef<HTMLDivElement>(null);
  const held = useRef<HTMLParagraphElement>(null);
  const camera = useRef<CameraOptions | null>(null); // kept when the basemap or theme changes
  const [error, setError] = useState<string | null>(null);
  const mission = useMemo(() => nearMission(track), [track]);
  const runs = useMemo(() => modeRuns(track, modes), [track, modes]);

  useEffect(() => {
    let map: MapLibre | undefined;
    let unsubscribe = () => {};
    let cancelled = false;
    setError(null);

    (async () => {
      const gl = await import("maplibre-gl"); // needs the browser, so not part of the server render
      if (cancelled) return;
      gl.setWorkerUrl(new URL("maplibre-gl/dist/maplibre-gl-worker.mjs", import.meta.url).href);

      const points = track.segments.flat();
      const bounds = new gl.LngLatBounds();
      points.forEach((p) => bounds.extend([p.lon, p.lat]));
      const blank: StyleSpecification = {
        version: 8, sources: {}, layers: [{ id: "background", type: "background", paint: { "background-color": cssColor("card") } }],
      };
      map = new gl.Map({
        container: container.current!,
        style: basemap ? BASEMAP : blank,
        attributionControl: basemap ? { compact: false } : false,
        cooperativeGestures: true,
        ...(camera.current ?? { bounds, fitBoundsOptions: { padding: 48, maxZoom: basemap ? 19 : 22 } }),
      });
      const m = map;
      m.addControl(new gl.NavigationControl());
      m.addControl(new gl.ScaleControl());
      m.on("moveend", () => { camera.current = { center: m.getCenter(), zoom: m.getZoom(), bearing: m.getBearing(), pitch: m.getPitch() }; });
      m.on("error", (e) => setError(e.error?.message ?? "The map could not be drawn."));

      m.on("load", () => {
        const slots = modeSlots(modes);
        m.addSource("path", {
          type: "geojson",
          data: {
            type: "FeatureCollection",
            features: runs.map((r) => ({
              type: "Feature",
              properties: { color: cssColor(slotVar(r.mode ? slots.get(r.mode) : undefined)) },
              geometry: { type: "LineString", coordinates: r.points.map((p) => [p.lon, p.lat]) },
            })),
          },
        });
        const layout = { "line-cap": "butt", "line-join": "round" } as const;
        m.addLayer({ id: "path-casing", type: "line", source: "path", layout, paint: { "line-color": cssColor("card"), "line-width": 6 } });
        m.addLayer({ id: "path", type: "line", source: "path", layout, paint: { "line-color": ["get", "color"], "line-width": 3 } });
        const point = (e: MapMouseEvent) => {
          const scale = Math.cos((e.lngLat.lat * Math.PI) / 180);
          const distance = (p: (typeof points)[number]) => ((p.lon - e.lngLat.lng) * scale) ** 2 + (p.lat - e.lngLat.lat) ** 2;
          const { t } = points.reduce((a, b) => (distance(b) < distance(a) ? b : a));
          if (e.type === "click") useTime.getState().jump(t);
          else useTime.getState().setCursor(t);
        };
        m.on("mousemove", "path-casing", point);
        m.on("click", "path-casing", point);
      });

      const add = (el: HTMLElement, p: { lat: number; lon: number }) => new gl.Marker({ element: el }).setLngLat([p.lon, p.lat]).addTo(m);
      for (const w of mission.items)
        add(pin(String(w.seq), `Mission item ${w.seq}: ${w.name}`, "rounded-none bg-white text-black border-[#10233a]"), w);
      for (const e of events.filter(isMarker)) {
        const p = positionAt(track, e.t);
        if (!p) continue;
        const [text, color] = e.status === "critical" ? ["!", "bg-[#b3261e] text-white"] : e.status === "warning" ? ["!", "bg-[#fbb315] text-black"] : ["i", "bg-[#1f62ad] text-white"];
        const el = pin(text, `${fmtT(e.t)} ${e.title}${e.confirmed ? "" : " (inferred)"}`, `${color} cursor-pointer`);
        el.addEventListener("click", () => useTime.getState().jump(e.t));
        add(el, p);
      }
      const { home, takeoff } = track;
      // Within about 3 m the two pins would cover each other.
      const together = home && takeoff && Math.hypot(home.lat - takeoff.lat, home.lon - takeoff.lon) < 3e-5;
      if (home) add(pin(together ? "HT" : "H", together ? `Home and takeoff ${fmtT(takeoff.t)}` : "Home", "bg-[#10233a] text-white"), home);
      if (takeoff && !together) add(pin("T", `Takeoff ${fmtT(takeoff.t)}`, "bg-[#10233a] text-white"), takeoff);
      if (track.landing) add(pin("L", `Landing ${fmtT(track.landing.t)}`, "bg-[#10233a] text-white"), track.landing);

      const el = vehiclePin();
      const note = held.current!; // the ref is cleared before this effect ends
      const position = new gl.Marker({ element: el, rotationAlignment: "map" });
      let shown = false;
      const place = (t: number | null) => {
        const at = t === null ? null : vehicleAt(track, t);
        note.textContent = t === null ? "" : noPosition(at?.since, fmtT);
        note.hidden = !note.textContent;
        if (at) {
          const yaw = heading?.(t!) ?? null;
          el.toggleAttribute("data-heading", yaw !== null);
          el.toggleAttribute("data-held", at.since !== null);
          position.setLngLat([at.p.lon, at.p.lat]).setRotation(yaw ?? 0);
          if (!shown) position.addTo(m);
        } else position.remove();
        shown = !!at;
      };
      place(useTime.getState().cursor);
      unsubscribe = useTime.subscribe((s) => place(s.cursor));
    })().catch((e: Error) => setError(e.message));

    return () => {
      cancelled = true;
      unsubscribe();
      map?.remove();
    };
  }, [basemap, dark, track, modes, events, runs, heading, mission]);

  return (
    <div className="grid gap-2">
      <div className="relative">
        <div ref={container} role="region" aria-label="Flight path map" className={cn("h-[55vh] min-h-72 rounded-sm border text-black", className)} />
        <p ref={held} hidden className="pointer-events-none absolute top-2 left-2 rounded-sm border border-control bg-card px-2 py-1 font-bold" />
      </div>
      {error && <p role="alert" className="text-critical">Map problem: {error}</p>}
      <p className="text-muted-foreground">H home, T takeoff, HT both at the same place, L landing, ! warning or critical event, i other event{mission.items.length > 0 && ", square numbers are mission items"}. Hover a marker for details. {mission.note}</p>
    </div>
  );
}

export const BasemapSwitch = ({ checked, onChange }: { checked: boolean; onChange: (on: boolean) => void }) => (
  <label className="flex max-w-prose items-start gap-2">
    <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 size-5 shrink-0 accent-primary" />
    <span>
      <b>Show background map.</b> Turning this on loads map tiles from OpenFreeMap, which tells that service
      the approximate area of this flight and your IP address. It is off each time you open this page.
    </span>
  </label>
);

export function ModeLegend() {
  const { modes } = useAnalysis().analysis;
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1">
      {[...modeSlots(modes)].map(([name, slot]) => (
        <li key={name} className="flex items-center gap-2">
          <span aria-hidden className="h-1 w-5" style={{ background: `var(--${slotVar(slot)})` }} />{name}
        </li>
      ))}
      <li className="flex items-center gap-2"><span aria-hidden className="h-1 w-5 bg-unknown" />Mode not logged</li>
    </ul>
  );
}
