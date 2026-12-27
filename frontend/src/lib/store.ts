"use client";

import { createContext, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { Range } from "./flight";
import type { Analysis, Flight } from "./types";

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
}

/** Lives in this browser's localStorage only. */
export const useHistory = create<{
  flights: HistoryEntry[];
  save: (f: Flight) => void;
  markGone: (id: string) => void;
  remove: (id: string) => void;
}>()(
  persist(
    (set) => ({
      flights: [],
      save: ({ id, filename, created_at, expires_at, analysis }) =>
        set(({ flights }) => ({
          flights: [
            {
              id, filename, created_at, expires_at,
              duration_s: analysis?.duration_s ?? null,
              vehicle: analysis?.source.vehicle_type ?? analysis?.source.firmware ?? null,
              simulated: analysis?.source.simulated ?? false,
              gone: false,
            },
            ...flights.filter((f) => f.id !== id),
          ].sort((a, b) => b.created_at.localeCompare(a.created_at)),
        })),
      markGone: (id) => set(({ flights }) => ({ flights: flights.map((f) => (f.id === id ? { ...f, gone: true } : f)) })),
      remove: (id) => set(({ flights }) => ({ flights: flights.filter((f) => f.id !== id) })),
    }),
    { name: "flightlens-history", partialize: ({ flights }) => ({ flights }) },
  ),
);

/** Fields that analyses stored by version 0.1 do not have. */
const ABSENT = { ekf: [], motors: { note: "", layout: null, motors: [], metrics: [] }, spectrum: { note: "", sources: [] }, incidents: [] };
export const complete = (a: Analysis): Analysis => ({ ...ABSENT, ...a, track: { ...a.track, waypoints: a.track.waypoints ?? [] } });

/** `old`: analysed before incidents, EKF, motors and frequency existed, so their absence says nothing about the flight. */
export const FlightContext = createContext<{ id: string; analysis: Analysis; old: boolean } | null>(null);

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
  useSyncExternalStore(subscribeTheme, () => document.documentElement.classList.contains("dark"), () => false);

/** Resolved colour of a CSS variable, for canvas and WebGL. */
export const cssColor = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
export const slotVar = (slot: number | undefined) => (slot ? `series-${slot}` : "unknown");
