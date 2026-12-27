"use client";

import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useMemo, useRef, useState } from "react";
import type { CameraOptions, Map as MapLibre, Marker, StyleSpecification } from "maplibre-gl";
import { fmtT, isMarker, modeRuns, modeSlots, positionAt } from "@/lib/flight";
import { cssColor, slotVar, useAnalysis, useDark, useTime } from "@/lib/store";

const BASEMAP = "https://tiles.openfreemap.org/styles/liberty";

/** Marker element. Text goes through textContent because event titles come from the log. */
function pin(text: string, title: string, className: string) {
  const el = document.createElement("div");
  el.className = `grid h-5 min-w-5 px-0.5 place-items-center rounded-full border-2 border-white text-[11px] font-bold leading-none ${className}`;
  el.textContent = text;
  el.title = title;
  return el;
}

export function FlightMap({ basemap }: { basemap: boolean }) {
  const { track, modes, events } = useAnalysis().analysis;
  const dark = useDark();
  const container = useRef<HTMLDivElement>(null);
  const camera = useRef<CameraOptions | null>(null); // kept when the basemap or theme changes
  const [error, setError] = useState<string | null>(null);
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
        ...(camera.current ?? { bounds, fitBoundsOptions: { padding: 48, maxZoom: 19 } }),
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
        m.on("mousemove", "path-casing", (e) => {
          const scale = Math.cos((e.lngLat.lat * Math.PI) / 180);
          const distance = (p: (typeof points)[number]) => ((p.lon - e.lngLat.lng) * scale) ** 2 + (p.lat - e.lngLat.lat) ** 2;
          useTime.getState().setCursor(points.reduce((a, b) => (distance(b) < distance(a) ? b : a)).t);
        });
      });

      const add = (el: HTMLElement, p: { lat: number; lon: number }) => new gl.Marker({ element: el }).setLngLat([p.lon, p.lat]).addTo(m);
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

      const position: Marker = new gl.Marker({ element: pin("", "Position at the time cursor", "bg-[#0b648c] ring-2 ring-[#0b648c] pointer-events-none") });
      const place = (t: number | null) => {
        const p = t === null ? null : positionAt(track, t);
        if (p) position.setLngLat([p.lon, p.lat]).addTo(m);
        else position.remove();
      };
      place(useTime.getState().cursor);
      unsubscribe = useTime.subscribe((s) => place(s.cursor));
    })().catch((e: Error) => setError(e.message));

    return () => {
      cancelled = true;
      unsubscribe();
      map?.remove();
    };
  }, [basemap, dark, track, modes, events, runs]);

  return (
    <div className="grid gap-2">
      <div ref={container} role="region" aria-label="Flight path map" className="h-[55vh] min-h-72 rounded-sm border text-black" />
      {error && <p role="alert" className="text-critical">Map problem: {error}</p>}
      <p className="text-muted-foreground">H home, T takeoff, HT both at the same place, L landing, ! warning or critical event, i other event. Hover a marker for details.</p>
    </div>
  );
}
