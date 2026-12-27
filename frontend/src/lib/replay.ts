// Pure helpers for the replay: attitude, local metres, position and samples. Checked by replay.test.ts.
import { inOutage, lastAt, valueAt, type TrackPoint } from "./flight.ts";
import type { Track } from "./types";

type Series = { t: number[]; v: (number | null)[] };
const RAD = Math.PI / 180;

/**
 * Recorded attitude in degrees to a three.js quaternion [x, y, z, w].
 * Aerospace convention: body x forward, y right, z down, turned yaw, then pitch, then roll, from north-east-down axes.
 * The scene uses x east, y up, z south, and vehicle models point their nose along -z.
 */
export function attitudeQuat(roll: number, pitch: number, yaw: number): [number, number, number, number] {
  const [cr, sr] = [Math.cos((roll * RAD) / 2), Math.sin((roll * RAD) / 2)];
  const [cp, sp] = [Math.cos((pitch * RAD) / 2), Math.sin((pitch * RAD) / 2)];
  const [cy, sy] = [Math.cos((yaw * RAD) / 2), Math.sin((yaw * RAD) / 2)];
  const w = cr * cp * cy + sr * sp * sy;
  const north = sr * cp * cy - cr * sp * sy;
  const east = cr * sp * cy + sr * cp * sy;
  const down = cr * cp * sy - sr * sp * cy;
  return [east, -down, -north, w];
}

/** Metres east (x) and south (z) of an origin. Flat-earth, good to well under 1 % for a drone flight. */
export const localFrame = (origin: { lat: number; lon: number }) => (p: { lat: number; lon: number }): [number, number] => {
  const lon = ((((p.lon - origin.lon) % 360) + 540) % 360) - 180;
  return [lon * 111_320 * Math.cos(origin.lat * RAD), -(p.lat - origin.lat) * 111_320];
};

/** Mission items near the flight. An old mission from another place can still be stored in the autopilot. */
export function nearMission(track: Track): { items: Track["waypoints"]; note: string } {
  const origin = track.home ?? track.segments.find((s) => s.length)?.[0];
  const to = origin && localFrame(origin);
  const items = to ? track.waypoints.filter((w) => Math.hypot(...to(w)) < 50_000) : [];
  const far = track.waypoints.length - items.length;
  return { items, note: to && far ? `${far} mission ${far === 1 ? "item is" : "items are"} more than 50 km from this flight and not drawn.` : "" };
}

/** Value at t: interpolated between two recorded samples, null in a gap. Angles turn the short way. */
export function sampleAt(s: Series, t: number, angle = false): number | null {
  const a = valueAt(s, t);
  const i = lastAt(s.t, t);
  const b = s.v[i + 1];
  // The API puts a null wherever the log has a gap, so two values in a row are never a gap.
  if (a === null || b === null || b === undefined || s.t[i + 1] <= s.t[i]) return a;
  const d = angle ? ((((b - a) % 360) + 540) % 360) - 180 : b - a;
  return a + (d * (t - s.t[i])) / (s.t[i + 1] - s.t[i]);
}

interface Trail { points: TrackPoint[]; t: number[]; seg: number[]; step: number[] }
const trails = new WeakMap<Track, Trail>();
function trailOf(track: Track): Trail {
  let trail = trails.get(track);
  if (!trail) {
    const points = track.segments.flat();
    trail = {
      points,
      t: points.map((p) => p.t),
      seg: track.segments.flatMap((s, i) => s.map(() => i)),
      step: track.segments.map((s) => {
        const steps = s.slice(1).map((p, i) => p.t - s[i].t).sort((a, b) => a - b);
        return steps[steps.length >> 1] ?? 0;
      }),
    };
    trails.set(track, trail);
  }
  return trail;
}

/**
 * Where to draw the vehicle at t. `since` is null while positions are being recorded. In an outage the vehicle stays at the
 * last recorded position and `since` says when that was. null before the first position.
 */
export function vehicleAt(track: Track, t: number): { p: TrackPoint; since: number | null } | null {
  const { points, t: ts, seg, step } = trailOf(track);
  const i = lastAt(ts, t);
  if (i < 0) return null;
  const p = points[i];
  const typical = step[seg[i]];
  const n = points[i + 1];
  const limit = Math.max(1, 5 * typical); // the gap limit of the analysis
  if (n && seg[i + 1] === seg[i] && n.t - p.t <= limit && !inOutage(track, t)) {
    const f = n.t > p.t ? (t - p.t) / (n.t - p.t) : 0;
    const mix = (a: number | null, b: number | null) => (a === null || b === null ? a : a + (b - a) * f);
    if (Math.abs(n.lon - p.lon) > 180) return { p, since: null };
    return { p: { t, lat: mix(p.lat, n.lat)!, lon: mix(p.lon, n.lon)!, alt: mix(p.alt, n.alt), speed: mix(p.speed, n.speed) }, since: null };
  }
  // A sample stays current until the next one is due.
  return { p, since: t - p.t <= Math.min(typical, 1) ? null : p.t };
}

export const noPosition = (since: number | null | undefined, fmt: (t: number) => string) =>
  since === undefined ? "No GPS position recorded yet" : since === null ? "" : `No GPS position since ${fmt(since)}`;

/** Next playback time, stopping at either end of the flight. */
export function advance(t: number, seconds: number, duration: number): { t: number; ended: boolean } {
  const next = t + seconds;
  return next >= duration && seconds > 0 ? { t: duration, ended: true } : next <= 0 && seconds < 0 ? { t: 0, ended: true } : { t: next, ended: false };
}
