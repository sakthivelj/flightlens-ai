// Comparison of flights. Pure functions over the API types. Checked by compare.test.ts.
import type { Analysis, Metric, PerformanceGroup, Status } from "./types";

export const MAX_FLIGHTS = 6;

export interface Compared {
  id: string;
  filename: string;
  analysis: Analysis;
}

export const GROUPS: [PerformanceGroup, string][] = [
  ["flight", "Flight"],
  ["battery", "Battery"],
  ["efficiency", "Efficiency"],
  ["vibration", "Vibration"],
  ["motors", "Motors"],
  ["gps", "GPS quality"],
  ["tracking", "Control tracking"],
  ["warnings", "Warnings"],
];

/** Flight ids from the address: unique, in order, at most MAX_FLIGHTS. */
export const parseIds = (text: string | null) =>
  [...new Set((text ?? "").split(",").filter((s) => /^[\w-]{1,64}$/.test(s)))].slice(0, MAX_FLIGHTS);

export interface Row {
  key: string;
  label: string;
  unit: string;
  cells: (Metric | null)[]; // null: this analysis does not have the figure at all
}

/** One row for each figure that at least one flight has a value for. The rest are returned by name. */
export function metricRows(flights: Compared[], group: PerformanceGroup): { rows: Row[]; missing: string[] } {
  const all = flights.map((f) => (f.analysis.performance?.metrics ?? []).filter((m) => m.group === group));
  const rows = new Map<string, Row>();
  for (const metrics of all)
    for (const m of metrics)
      if (!rows.has(m.key)) rows.set(m.key, { key: m.key, label: m.label, unit: m.unit, cells: all.map((list) => list.find((x) => x.key === m.key) ?? null) });
  const unitOf = (r: Row) => {
    const units = new Set(r.cells.flatMap((c) => (c && c.value !== null ? [c.unit] : [])));
    return units.size === 1 ? [...units][0] : ""; // when they differ, each value shows its own
  };
  const out = [...rows.values()].map((r) => ({ ...r, unit: unitOf(r) }));
  const known = (r: Row) => r.cells.some((c) => c && c.value !== null);
  return { rows: out.filter(known), missing: out.filter((r) => !known(r)).map((r) => r.label) };
}

/** Difference from the reference flight, or null when the two values cannot be subtracted. */
export function change(value: Metric | null, reference: Metric | null): { by: number; percent: number | null } | null {
  const [a, b] = [value?.value, reference?.value];
  if (typeof a !== "number" || typeof b !== "number" || value!.unit !== reference!.unit) return null;
  const by = a - b;
  // Of a small count, "+200 %" says less than "+2". The zero of the Celsius scale is arbitrary, so a percentage of it means nothing.
  return { by: Number(by.toPrecision(12)), percent: b > 0 && !/^($|%|°C|of )/.test(value!.unit) ? (100 * by) / b : null };
}

export type Align = "takeoff" | "arming" | "start";
export const ALIGN: [Align, string][] = [["takeoff", "Takeoff"], ["arming", "Arming"], ["start", "Start of log"]];

/** Log time that becomes zero, or null when the log does not record that moment, for example because it starts in the air. */
export function zeroOf(a: Analysis, align: Align): number | null {
  if (align === "start") return 0;
  const key = align === "takeoff" ? "airborne" : "armed";
  const p = a.performance;
  return !p?.under_way || p.under_way[key] ? null : p[key]?.[0]?.[0] ?? null;
}

const isPX4 = (a: Analysis) => a.source.firmware === "PX4";
const family = (a: Analysis) => (isPX4(a) ? "PX4" : a.source.firmware);

/** Values the autopilot writes itself on most flights. */
const COUNTER = /^(STAT_|SYS_NUM_RESETS|LND_FLIGHT_T_|COM_FLIGHT_UUID|(BARO|GND|BARO\d)_(GND|ABS)_PRESS|GND_TEMP|INS\d?_GYR\w*(OFFS|CALTEMP)|COMPASS_DEC$|ARSPD\d?_OFF)/;

/** Logs store parameters with 32 bits, and text logs with fewer digits still. Whole numbers must match exactly. */
export function sameValue(a: number, b: number): boolean {
  if (Math.fround(a) === Math.fround(b)) return true;
  if (Number.isInteger(a) && Number.isInteger(b)) return false;
  return Math.abs(a - b) <= 1e-6 * Math.max(Math.abs(a), Math.abs(b));
}

export interface ParameterChange {
  name: string;
  values: (number | null)[]; // null: not in that log
  counter: boolean;
  partial: boolean; // the logs that have it agree, but it is missing from another one. That does not prove a change
}

/** Parameters that are not the same in every flight. Flights without a parameter list are left out: `listed` tells which have one. */
export function parameterChanges(flights: Compared[]): { changes: ParameterChange[]; listed: boolean[]; comparable: boolean } {
  const lists = flights.map((f) => f.analysis.parameters);
  const listed = lists.map((p) => Object.keys(p).length > 0);
  const comparable = listed.filter(Boolean).length > 1 && new Set(flights.filter((_, i) => listed[i]).map((f) => family(f.analysis)).filter(Boolean)).size < 2;
  if (!comparable) return { changes: [], listed, comparable };
  const names = [...new Set(lists.flatMap((p) => Object.keys(p)))].sort((a, b) => a.localeCompare(b));
  const changes = names.flatMap((name) => {
    const values = lists.map((p) => p[name] ?? null);
    const seen = values.filter((_, i) => listed[i]);
    const known = seen.filter((v) => v !== null);
    const partial = known.every((v) => sameValue(v, known[0]));
    return partial && known.length === seen.length ? [] : [{ name, values, counter: COUNTER.test(name), partial }];
  });
  return { changes, listed, comparable };
}

export interface CheckRow {
  rule_id: string;
  name: string;
  statuses: (Status | null)[]; // null: this analysis did not have the check
}

/** Checks that gave a warning in at least one flight, worst first. */
export function warningRows(flights: Compared[]): CheckRow[] {
  const rows = new Map<string, CheckRow>();
  flights.forEach((f, i) => f.analysis.findings.forEach((r) => {
    if (!rows.has(r.rule_id)) rows.set(r.rule_id, { rule_id: r.rule_id, name: r.name, statuses: flights.map(() => null) });
    rows.get(r.rule_id)!.statuses[i] = r.status;
  }));
  const count = (r: CheckRow, s: Status) => r.statuses.filter((x) => x === s).length;
  return [...rows.values()]
    .filter((r) => count(r, "critical") + count(r, "warning") > 0)
    .sort((a, b) => count(b, "critical") - count(a, "critical") || count(b, "warning") - count(a, "warning") || a.name.localeCompare(b.name));
}

const POWER_SETTINGS = /^(BATT_(AMP_PERVLT|AMP_OFFSET|AMP_PERVOLT|CURR_MULT|VOLT_MULT|MONITOR)|VOLT_DIVIDER|AMP_PER_VOLT|AMP_OFFSET|BAT1?_(A_PER_V|V_DIV|V_OFFS_CURR|I_OVERWRITE))$/;

/** Reasons why a difference in the figures may not be a difference in the vehicle. */
export function cautions(flights: Compared[]): string[] {
  const out: string[] = [];
  const all = flights.map((f) => f.analysis);
  const names = (keep: (a: Analysis) => boolean) => flights.filter((f) => keep(f.analysis)).map((f) => f.filename).join(", ");
  const distinct = (get: (a: Analysis) => unknown) => new Set(all.map(get).filter((x) => x !== null)).size; // null: not known, so not a difference

  if (all.some((a) => a.source.simulated) && all.some((a) => !a.source.simulated))
    out.push(`Real and simulated flights are mixed. Simulated: ${names((a) => a.source.simulated)}.`);
  if (distinct((a) => a.source.vehicle_type) > 1)
    out.push("The vehicles are of different types, so most figures are not comparable.");
  if (all.some((a) => a.source.vehicle_type === null))
    out.push(`The type of vehicle is not known for ${names((a) => a.source.vehicle_type === null)}, so it may not be comparable.`);
  if (distinct(isPX4) > 1)
    out.push("ArduPilot and PX4 measure vibration and motor output in different ways, so each has its own rows.");
  const grounded = (a: Analysis) => a.performance?.basis === "armed" && !a.performance.missing;
  if (all.some(grounded))
    out.push(`Takeoff and landing were not recorded in ${names(grounded)}. The figures of ${all.filter(grounded).length > 1 ? "these flights" : "this flight"} include the armed time on the ground.`);
  // The note names the parameters that define 0 and 100 %.
  const scales = new Set(all.filter((a) => !isPX4(a)).flatMap((a) => a.performance?.metrics.filter((m) => m.key === "motor_mean" && m.value !== null).map((m) => m.note) ?? []));
  if (scales.size > 1) out.push("The motor percentages come from different settings, so their scales may not match.");
  if (all.some((a) => !a.performance))
    out.push(`An earlier version analysed ${names((a) => !a.performance)}, so its flight figures are missing. Upload the log again to get them.`);
  const versions = new Set(all.filter((a) => a.performance).map((a) => a.engine_version));
  if (versions.size > 1) out.push(`Different versions of FlightLens made these analyses (${[...versions].join(", ")}). Upload the older logs again before you trust small differences.`);
  const sensors = parameterChanges(flights).changes.filter((c) => !c.partial && POWER_SETTINGS.test(c.name)).map((c) => c.name);
  if (sensors.length) out.push(`The battery sensor settings differ (${sensors.join(", ")}). Current, power and capacity may differ for that reason alone.`);
  return out;
}
