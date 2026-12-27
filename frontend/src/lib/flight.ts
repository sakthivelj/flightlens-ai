// Pure helpers over the API types. Checked by flight.test.ts.
import type { FlightEvent, ModeSpan, Status, Track } from "./types";

export type Range = [number, number];
export type TrackPoint = Track["segments"][number][number];

/** Most urgent first. Missing data ranks above "normal" because it still needs attention. */
export const STATUS_ORDER: Status[] = [
  "critical",
  "warning",
  "insufficient_data",
  "information",
  "normal",
  "unsupported",
];

export const bySeverity = (a: { status: Status }, b: { status: Status }) =>
  STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status);

/** Seconds since log start as m:ss(.s) or h:mm:ss(.s). */
export function fmtT(t: number, decimals = 1): string {
  const scale = 10 ** decimals;
  const units = Math.round(Math.abs(t) * scale);
  const sign = t < 0 && units ? "-" : "";
  const total = Math.floor(units / scale);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  const frac = decimals ? `.${String(units % scale).padStart(decimals, "0")}` : "";
  return sign + (h ? `${h}:${String(m).padStart(2, "0")}:${s}${frac}` : `${m}:${s}${frac}`);
}

export function fmtValue(v: number | string | null): string {
  if (v === null) return "Not available";
  if (typeof v === "string") return v;
  const abs = Math.abs(v);
  return v.toLocaleString("en-US", { maximumFractionDigits: abs >= 100 ? 1 : abs >= 1 ? 2 : 4 });
}

export const fmtSize = (bytes: number) =>
  bytes >= 2 ** 20 ? `${+(bytes / 2 ** 20).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} kB`;

/** Index of the last element with t <= target, or -1. `ts` must be sorted. */
export function lastAt(ts: number[], target: number): number {
  let lo = 0;
  let hi = ts.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ts[mid] <= target) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

/** Last recorded sample at or before t. null in a gap or outside the data. Never interpolates. */
export function valueAt(s: { t: number[]; v: (number | null)[] }, t: number): number | null {
  const i = lastAt(s.t, t);
  if (i < 0 || (i === s.t.length - 1 && t - s.t[i] > 1)) return null;
  return s.v[i];
}

export const modeAt = (modes: ModeSpan[], t: number) =>
  (modes.find((m) => t >= m.t0 && t < m.t1)
    // The last moment belongs to the last mode. The duration is rounded, so it can lie just after the end.
    ?? modes.findLast((m) => m.t1 > m.t0 && t >= m.t1 && t <= m.t1 + 0.001))?.name ?? null;

/** Mode name -> palette slot 1-8 in order of first use. Later modes get 0 (neutral). */
export function modeSlots(modes: ModeSpan[]): Map<string, number> {
  const slots = new Map<string, number>();
  for (const { name } of modes) if (!slots.has(name)) slots.set(name, slots.size < 8 ? slots.size + 1 : 0);
  return slots;
}

/** Split each GPS segment into runs of one flight mode. Segments are never joined to each other. */
export function modeRuns(track: Track, modes: ModeSpan[]): { mode: string | null; points: TrackPoint[] }[] {
  const runs: { mode: string | null; points: TrackPoint[] }[] = [];
  for (const seg of track.segments) {
    let run: (typeof runs)[number] | null = null;
    for (const p of seg) {
      const mode = modeAt(modes, p.t);
      if (run && run.mode === mode) {
        run.points.push(p);
        continue;
      }
      run?.points.push(p); // consecutive samples of one segment: the line continues to the change point
      run = { mode, points: [p] };
      runs.push(run);
    }
  }
  return runs.filter((r) => r.points.length > 1);
}

/** Split an altitude curve into runs of one flight mode. A gap in the records stays a gap. */
export function profileRuns({ t, v }: { t: number[]; v: (number | null)[] }, modes: ModeSpan[]): { mode: string | null; points: [number, number][] }[] {
  const runs: { mode: string | null; points: [number, number][] }[] = [];
  let run: (typeof runs)[number] | null = null;
  t.forEach((at, i) => {
    const value = v[i];
    if (value === null) return void (run = null);
    const mode = modeAt(modes, at);
    if (!run || run.mode !== mode) {
      run?.points.push([at, value]); // the line continues to the change point
      runs.push((run = { mode, points: [] }));
    }
    run.points.push([at, value]);
  });
  return runs.filter((r) => r.points.length > 1);
}

export const inOutage = (track: Track, t: number) => track.outages.some(([a, b]) => t >= a && t <= b);

/** Last recorded position at or before t, or null when there was no fix at t. */
export function positionAt(track: Track, t: number): TrackPoint | null {
  if (inOutage(track, t)) return null;
  const seg = track.segments.find((s) => s.length > 0 && t >= s[0].t && t <= s[s.length - 1].t);
  return seg ? seg[lastAt(seg.map((p) => p.t), t)] : null;
}

/** Events worth drawing on every chart. Messages and mode changes have their own displays. */
export const isMarker = (e: FlightEvent) =>
  e.status === "warning" || e.status === "critical" || e.kind === "arming" || e.kind === "failsafe";

/** Clamp a range to the flight, keeping at least half a second visible. null means the whole flight. */
export function clampRange([a, b]: Range, duration: number): Range | null {
  const width = Math.max(b - a, 0.5);
  if (width >= duration) return null;
  const t0 = Math.min(Math.max(0, (a + b) / 2 - width / 2), duration - width);
  return [t0, t0 + width];
}
