import assert from "node:assert/strict";
import { test } from "node:test";
import { cautions, change, metricRows, parameterChanges, parseIds, sameValue, warningRows, zeroOf, type Compared } from "./compare.ts";
import type { Analysis } from "./types";

const metric = (key: string, value: number | string | null, unit = "A", group = "battery") => ({ key, label: key, value, unit, source: "", note: "", group });
const flight = (id: string, a: Record<string, unknown> = {}, source = {}): Compared => ({
  id, filename: `${id}.bin`,
  analysis: {
    engine_version: "0.3.0", parameters: {}, findings: [],
    performance: { basis: "airborne", missing: "", armed: [[5, 60]], airborne: [[7, 50]], under_way: { armed: false, airborne: false }, metrics: [] },
    source: { firmware: "ArduCopter", vehicle_type: "Multicopter", simulated: false, ...source }, ...a,
  } as unknown as Analysis,
});
const performance = (...metrics: unknown[]) => ({ performance: { basis: "airborne", missing: "", armed: null, airborne: [], under_way: { armed: false, airborne: false }, metrics } });

test("ids from the address are unique, limited and clean", () => {
  assert.deepEqual(parseIds("a,b,a,,<x>,../c"), ["a", "b"]);
  assert.equal(parseIds("a,b,c,d,e,f,g,h").length, 6);
  assert.deepEqual(parseIds(null), []);
});

test("a figure missing in one flight stays missing, and one missing in all is only named", () => {
  const { rows, missing } = metricRows([
    flight("a", performance(metric("amps", 10), metric("temp", null, ""))),
    flight("b", performance(metric("amps", null), metric("temp", null, ""))),
    flight("c", { performance: undefined }),
  ], "battery");
  assert.deepEqual(rows.map((r) => r.key), ["amps"]);
  assert.deepEqual(rows[0].cells.map((c) => c && c.value), [10, null, null]);
  assert.deepEqual(missing, ["temp"]);
});

test("change is only given between numbers with one unit", () => {
  assert.deepEqual(change(metric("x", 12), metric("x", 10)), { by: 2, percent: 20 });
  assert.equal(change(metric("x", null), metric("x", 10)), null);
  assert.equal(change(metric("x", 12), null), null);
  assert.equal(change(metric("x", 12, "mGauss"), metric("x", 10, "ratio")), null);
  assert.deepEqual(change(metric("x", 12), metric("x", 0)), { by: 12, percent: null });
  assert.equal(change(metric("x", 3, "% of flight"), metric("x", 1, "% of flight"))!.percent, null);
  assert.equal(change(metric("x", 0.3), metric("x", 0.1))!.by, 0.2);
  assert.equal(change(metric("x", 62, "°C"), metric("x", 31, "°C"))!.percent, null);
  assert.equal(change(metric("x", 0, "of 2"), metric("x", 0, "of 21")), null); // counts out of different totals
});

test("a log without the moment cannot be aligned to it", () => {
  const { analysis } = flight("a");
  assert.equal(zeroOf(analysis, "takeoff"), 7);
  assert.equal(zeroOf(analysis, "arming"), 5);
  const air = { basis: "airborne", armed: [[0.7, 60]], airborne: [[0.7, 50]], under_way: { armed: true, airborne: true }, metrics: [] };
  assert.equal(zeroOf(flight("b", { performance: air }).analysis, "takeoff"), null); // the log starts in the air
  assert.equal(zeroOf(flight("b", performance()).analysis, "takeoff"), null);
  assert.equal(zeroOf(flight("b", { performance: undefined }).analysis, "arming"), null);
  assert.equal(zeroOf(flight("b", { performance: undefined }).analysis, "start"), 0);
});

test("parameters: rounding is no change, one digit of an id is", () => {
  assert.ok(sameValue(0.1, Math.fround(0.1)));
  assert.ok(sameValue(0.135, 0.13500000536441803));
  assert.ok(!sameValue(3932170, 3932171));
  assert.ok(!sameValue(0.135, 0.136));
  const { changes } = parameterChanges([
    flight("a", { parameters: { P: 0.1, D: 1, STAT_BOOTCNT: 1 } }),
    flight("b", { parameters: { P: Math.fround(0.1), D: 2, STAT_BOOTCNT: 2, NEW: 0 } }),
    flight("c"),
  ]);
  assert.deepEqual(changes, [
    { name: "D", values: [1, 2, null], counter: false, partial: false },
    { name: "NEW", values: [null, 0, null], counter: false, partial: true },
    { name: "STAT_BOOTCNT", values: [1, 2, null], counter: true, partial: false },
  ]);
});

test("parameters of different autopilots, or of one flight alone, are not compared", () => {
  const p = { parameters: { P: 1 } };
  assert.equal(parameterChanges([flight("a", p), flight("b", p, { firmware: "PX4" })]).comparable, false);
  assert.equal(parameterChanges([flight("a", p), flight("b")]).comparable, false);
});

test("warnings keep what could not be checked apart from what passed", () => {
  const f = (rule_id: string, status: string) => ({ rule_id, name: rule_id, status });
  const rows = warningRows([
    flight("a", { findings: [f("A", "warning"), f("B", "normal"), f("C", "critical")] }),
    flight("b", { findings: [f("A", "insufficient_data"), f("B", "normal")] }),
  ]);
  assert.deepEqual(rows.map((r) => [r.rule_id, r.statuses]), [["C", ["critical", null]], ["A", ["warning", "insufficient_data"]]]);
});

test("cautions name what makes flights hard to compare", () => {
  assert.deepEqual(cautions([flight("a"), flight("b")]), []);
  const text = cautions([
    flight("a", { parameters: { BATT_AMP_PERVLT: 17 } }),
    flight("b", { parameters: { BATT_AMP_PERVLT: 24 }, engine_version: "0.2.0", performance: undefined }, { simulated: true }),
    flight("c", { performance: { basis: "armed", missing: "", metrics: [] } }, { vehicle_type: "Fixed-wing" }),
  ]).join("\n");
  assert.deepEqual(cautions([flight("a", { parameters: { BATT_AMP_PERVOLT: 17 } }), flight("b", { parameters: { BATT_AMP_PERVLT: 17 } })]), []);
  assert.match(cautions([flight("a"), flight("b", {}, { vehicle_type: null, firmware: null })]).join(), /not known for b.bin/);
  for (const part of ["simulated", "different types", "c.bin", "Upload the log again", "BATT_AMP_PERVLT"]) assert.match(text, new RegExp(part));
});
