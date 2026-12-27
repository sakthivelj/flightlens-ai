import assert from "node:assert/strict";
import { test } from "node:test";
import { advance, attitudeQuat, localFrame, nearMission, noPosition, sampleAt, vehicleAt } from "./replay.ts";
import type { Track } from "./types";

/** Rotate a model vector (x right, y up, z backward) by the quaternion. */
function turn([x, y, z, w]: number[], [a, b, c]: number[]) {
  const [tx, ty, tz] = [2 * (y * c - z * b), 2 * (z * a - x * c), 2 * (x * b - y * a)];
  return [a + w * tx + y * tz - z * ty, b + w * ty + z * tx - x * tz, c + w * tz + x * ty - y * tx];
}
const near = (got: number[], want: number[]) => got.forEach((g, i) => assert.ok(Math.abs(g - want[i]) < 1e-9, `${got} is not ${want}`));
const [NOSE, RIGHT] = [[0, 0, -1], [1, 0, 0]];
const rad = Math.PI / 180;

test("attitude follows the aerospace convention", () => {
  near(turn(attitudeQuat(0, 0, 0), NOSE), [0, 0, -1]); // north
  near(turn(attitudeQuat(0, 0, 90), NOSE), [1, 0, 0]); // east
  near(turn(attitudeQuat(0, 30, 0), NOSE), [0, 0.5, -Math.cos(30 * rad)]); // positive pitch: nose up
  near(turn(attitudeQuat(30, 0, 0), RIGHT), [Math.cos(30 * rad), -0.5, 0]); // positive roll: right side down
});

test("rotation order is yaw, pitch, roll", () => {
  const [r, p, y] = [25, -40, 130].map((d) => d * rad);
  const q = attitudeQuat(25, -40, 130);
  // Columns of Rz(yaw) Ry(pitch) Rx(roll) in north, east, down, written out as east, up, south.
  const ned = (n: number, e: number, d: number) => [e, -d, -n];
  near(turn(q, NOSE), ned(Math.cos(y) * Math.cos(p), Math.sin(y) * Math.cos(p), -Math.sin(p)));
  near(turn(q, RIGHT), ned(
    Math.cos(y) * Math.sin(p) * Math.sin(r) - Math.sin(y) * Math.cos(r),
    Math.sin(y) * Math.sin(p) * Math.sin(r) + Math.cos(y) * Math.cos(r),
    Math.cos(p) * Math.sin(r)));
});

test("local metres: north is -z, east is +x, also across the date line", () => {
  const to = localFrame({ lat: 60, lon: 179.999 });
  const [x, z] = to({ lat: 60.001, lon: -179.999 });
  assert.ok(Math.abs(z + 111.32) < 0.01);
  assert.ok(Math.abs(x - 111.32) < 0.01); // 0.002 degrees at latitude 60
});

test("a stored mission from another place is left out, and this is said", () => {
  const at = (seq: number, lat: number) => ({ seq, name: "Waypoint", lat, lon: 0, alt: null });
  const { items, note } = nearMission({ ...track, waypoints: [at(1, 0.01), at(2, 20)] });
  assert.deepEqual(items.map((w) => w.seq), [1]);
  assert.match(note, /^1 mission item is more than 50 km/);
  assert.equal(nearMission(track).note, "");
});

test("samples interpolate, but never across a gap, and angles go the short way", () => {
  const s = { t: [0, 1, 1, 5, 6], v: [350, 10, null, 40, 50] };
  assert.equal(sampleAt(s, 0.5, true), 360);
  assert.equal(sampleAt(s, 0.5), 180);
  assert.equal(sampleAt(s, 3), null);
  assert.equal(sampleAt(s, 5.5), 45);
  assert.equal(sampleAt(s, -1), null);
  assert.equal(sampleAt({ t: [], v: [] }, 1), null);
  assert.equal(sampleAt(s, 60), null);
});

const p = (t: number) => ({ t, lat: t, lon: t, alt: t, speed: null });
const track: Track = {
  segments: [[p(0), p(1), p(2), p(3)], [p(8), p(9)]],
  home: null, takeoff: null, landing: null, waypoints: [], outages: [[3.5, 7.5]],
};

test("the vehicle stays at the last recorded position during an outage", () => {
  assert.equal(vehicleAt(track, 2.5)?.p.lat, 2.5);
  for (const t of [4.2, 5, 7.5, 7.9]) assert.deepEqual(vehicleAt(track, t), { p: p(3), since: 3 });
  assert.deepEqual(vehicleAt(track, 8.5)?.since, null);
  assert.deepEqual(vehicleAt(track, 60), { p: p(9), since: 9 });
  assert.equal(vehicleAt(track, -1), null);
  assert.equal(vehicleAt({ ...track, segments: [] }, 1), null);
});

test("an outage inside a segment, and a hole without an outage, are not interpolated", () => {
  assert.equal(vehicleAt({ ...track, segments: [[p(0), p(1), p(2)]], outages: [[1.2, 1.8]] }, 1.5)?.p.lat, 1);
  const hole = { ...track, segments: [[p(0), p(1), p(2), p(3), p(20)]], outages: [] };
  assert.deepEqual(vehicleAt(hole, 10), { p: p(3), since: 3 });
});

test("position notes and playback ends", () => {
  assert.equal(noPosition(null, String), "");
  assert.equal(noPosition(3, String), "No GPS position since 3");
  assert.equal(noPosition(undefined, String), "No GPS position recorded yet");
  assert.deepEqual(advance(9.5, 1, 10), { t: 10, ended: true });
  assert.deepEqual(advance(0.5, -1, 10), { t: 0, ended: true });
  assert.deepEqual(advance(5, -1, 10), { t: 4, ended: false });
});
