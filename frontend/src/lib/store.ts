"use client";

import { createContext, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import { headline } from "./systems";
import type { Range } from "./flight";
import type { Analysis, Flight, PerformanceGroup } from "./types";

/** Time cursor and visible range shared by the flight strip, charts, map and timeline. */
export const useTime = create<{
  cursor: number | null;
  range: Range | null; // null: whole flight
  playing: boolean; // the replay page moves the cursor
  setCursor: (t: number) => void; // pointing at something. Ignored while playing, so the pointer does not disturb it
  jump: (t: number) => void; // also leaves a zoom that would hide t
  setRange: (range: Range | null) => void;
}>((set) => ({
  cursor: null,
  range: null,
  playing: false,
  setCursor: (cursor) => set((s) => (s.playing ? s : { cursor })),
  jump: (t) => set(({ range }) => ({ cursor: t, range: range && t >= range[0] && t <= range[1] ? range : null })),
  setRange: (range) => set({ range }),
}));

/** The cursor for text in React components, at most ten times a second so that playback stays smooth. */
export function useSlowCursor() {
  const [cursor, setCursor] = useState(() => useTime.getState().cursor);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const show = () => {
      timer = undefined;
      setCursor(useTime.getState().cursor);
    };
    show();
    const unsubscribe = useTime.subscribe(() => { timer ??= setTimeout(show, 100); });
    return () => {
      unsubscribe();
      clearTimeout(timer);
    };
  }, []);
  return cursor;
}

export interface HistoryEntry {
  id: string;
  filename: string;
  created_at: string;
  expires_at: string | null;
  duration_s: number | null;
  vehicle: string | null;
  simulated: boolean;
  gone: boolean; // the server answered 404
  drone?: string; // id of a drone profile
  result?: ReturnType<typeof headline>;
  record?: FlightRecord; // absent until the flight was opened with version 0.3 or later
}

/** The figures of a flight, small enough to keep after the server has deleted the log. */
export interface FlightRecord {
  started_at: string | null;
  firmware: string | null;
  score: number | null;
  basis: "airborne" | "armed" | "unknown";
  values: Record<string, number>;
}

export interface Drone {
  id: string;
  name: string;
  notes: string;
}

/** True after the browser refused to store something, so the pages can say that changes will be lost. */
export const useStorageFull = create(() => false);
const storage = createJSONStorage(() => ({
  getItem: (key) => localStorage.getItem(key),
  setItem: (key, value) => {
    try {
      localStorage.setItem(key, value);
      useStorageFull.setState(false);
    } catch {
      useStorageFull.setState(true);
    }
  },
  removeItem: (key) => localStorage.removeItem(key),
}));

function recordOf({ performance: p, source, score }: Analysis): FlightRecord | undefined {
  return p && {
    started_at: source.started_at, firmware: [source.firmware, source.firmware_version].filter(Boolean).join(" ") || null,
    score: score.value, basis: p.basis,
    values: Object.fromEntries(p.metrics.flatMap((m) => (typeof m.value === "number" ? [[m.key, m.value]] : []))),
  };
}

/** Lives in this browser's localStorage only. */
export const useHistory = create<{
  flights: HistoryEntry[];
  drones: Drone[];
  figures: Record<string, { label: string; unit: string; group: PerformanceGroup }>; // what the keys in FlightRecord.values mean
  assign: (id: string, drone: string | undefined) => void;
  saveDrone: (drone: Drone) => void;
  removeDrone: (id: string) => void; // its flights stay in the list
  save: (f: Flight) => void;
  markGone: (id: string) => void;
  remove: (id: string) => void;
}>()(
  persist(
    (write) => {
    // Another tab may have changed the list since this one read it, so read it again before every change.
    const set: typeof write = (change) => {
      // After a refused write the newest state is only in memory, and the stored copy would overwrite it.
      if (typeof window !== "undefined" && !useStorageFull.getState()) useHistory.persist.rehydrate();
      write(change as Parameters<typeof write>[0]);
    };
    return {
      flights: [],
      drones: [],
      figures: {},
      assign: (id, drone) => set(({ flights }) => ({ flights: flights.map((f) => (f.id === id ? { ...f, drone } : f)) })),
      saveDrone: (drone) => set(({ drones }) => ({
        drones: drones.some((d) => d.id === drone.id) ? drones.map((d) => (d.id === drone.id ? drone : d)) : [...drones, drone],
      })),
      removeDrone: (id) => set(({ drones, flights }) => ({
        drones: drones.filter((d) => d.id !== id),
        flights: flights.map((f) => (f.drone === id ? { ...f, drone: undefined } : f)),
      })),
      save: ({ id, filename, created_at, expires_at, analysis }) =>
        set(({ flights, figures }) => ({
          figures: analysis?.performance
            ? { ...figures, ...Object.fromEntries(analysis.performance.metrics.map(({ key, label, unit, group }) => [key, { label, unit: unit.startsWith("of ") ? "" : unit || figures[key]?.unit || "", group }])) }
            : figures,
          flights: [
            {
              id, filename, created_at, expires_at,
              duration_s: analysis?.duration_s ?? null,
              vehicle: analysis?.source.vehicle_type ?? analysis?.source.firmware ?? null,
              simulated: analysis?.source.simulated ?? false,
              gone: false,
              drone: flights.find((f) => f.id === id)?.drone,
              result: analysis ? headline(analysis) : undefined,
              record: analysis ? recordOf(analysis) : undefined,
            },
            ...flights.filter((f) => f.id !== id),
          ].sort((a, b) => b.created_at.localeCompare(a.created_at)),
        })),
      markGone: (id) => set(({ flights }) => ({ flights: flights.map((f) => (f.id === id ? { ...f, gone: true } : f)) })),
      remove: (id) => set(({ flights }) => ({ flights: flights.filter((f) => f.id !== id) })),
    };
    },
    { name: "flightlens-history", storage, partialize: ({ flights, drones, figures }) => ({ flights, drones, figures }) },
  ),
);

if (typeof window !== "undefined") window.addEventListener("storage", (e) => { if (e.key === "flightlens-history" && !useStorageFull.getState()) useHistory.persist.rehydrate(); });

/** Fields that analyses stored by version 0.1 do not have. */
const ABSENT = { ekf: [], motors: { note: "", layout: null, motors: [], metrics: [] }, spectrum: { note: "", sources: [] }, incidents: [], gps: [], control: [], mission: { note: "", flown: [], items: [], metrics: [] } };
export const complete = (a: Analysis): Analysis => ({ ...ABSENT, ...a, track: { ...a.track, waypoints: a.track.waypoints ?? [] } });

/** `old`: analysed before incidents, EKF, motors and frequency existed, so their absence says nothing about the flight. `older`: the same for mission, GPS and control. */
export const FlightContext = createContext<{ id: string; analysis: Analysis; old: boolean; older: boolean } | null>(null);

/** Only for pages under flights/[id], whose layout renders them once analysis is available. */
export function useAnalysis() {
  const value = useContext(FlightContext);
  if (!value) throw new Error("useAnalysis outside a flight page");
  return value;
}

const subscribeTheme = (onChange: () => void) => {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributeFilter: ["class"] });
  return () => observer.disconnect();
};
export const useDark = () =>
  useSyncExternalStore(subscribeTheme, () => document.documentElement.classList.contains("dark"), () => true);

/** Resolved colour of a CSS variable, for canvas and WebGL. */
export const cssColor = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
export const slotVar = (slot: number | undefined) => (slot ? `series-${slot}` : "unknown");
