import assert from "node:assert/strict";
import { test } from "node:test";
import { clampRange, fmtT, modeRuns, positionAt, valueAt } from "./flight.ts";
import type { Track } from "./types";

const p = (t: number) => ({ t, lat: t, lon: t, alt: null, speed: null });
const track: Track = {
  segments: [[p(0), p(1), p(2), p(3)], [p(8), p(9)]],
  home: null, takeoff: null, landing: null, waypoints: [], outages: [[3.5, 7.5]],
};

test("times carry when rounding", () => {
  assert.equal(fmtT(59.96), "1:00.0");
  assert.equal(fmtT(3661, 0), "1:01:01");
});

test("values are recorded samples, and gaps stay gaps", () => {
  const s = { t: [0, 1, 2, 5], v: [10, 20, null, 50] };
  assert.equal(valueAt(s, 1.9), 20);
  assert.equal(valueAt(s, 3), null);
  assert.equal(valueAt(s, -1), null);
  assert.equal(valueAt(s, 99), null);
});

test("no position in an outage or between segments", () => {
  assert.equal(positionAt(track, 2.5)?.t, 2);
  assert.equal(positionAt(track, 5), null);
  assert.equal(positionAt(track, 7.8), null);
});

test("mode runs split at mode changes and never bridge segments", () => {
  const modes = [
    { t0: 0, t1: 2, name: "A", reason: null },
    { t0: 2, t1: 10, name: "B", reason: null },
  ];
  assert.deepEqual(modeRuns(track, modes).map((r) => [r.mode, r.points.map((q) => q.t)]), [
    ["A", [0, 1, 2]],
    ["B", [2, 3]],
    ["B", [8, 9]],
  ]);
});

test("ranges stay inside the flight", () => {
  assert.deepEqual(clampRange([-10, 10], 100), [0, 20]);
  assert.deepEqual(clampRange([90, 110], 100), [80, 100]);
  assert.equal(clampRange([-5, 200], 100), null);
});
