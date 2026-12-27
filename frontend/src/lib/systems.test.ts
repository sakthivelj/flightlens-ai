import assert from "node:assert/strict";
import { test } from "node:test";
import { modeAt, profileRuns } from "./flight.ts";
import { headline, systemState } from "./systems.ts";
import type { Status } from "./types";

const f = (...status: Status[]) => status.map((s, i) => ({ status: s, name: `check ${i}` }));

test("the worst check decides the state of a system", () => {
  assert.deepEqual(systemState(f("normal", "warning", "critical")), { status: "critical", title: "Critical", detail: "check 2, check 1" });
  assert.equal(systemState(f("warning", "warning", "normal")).title, "2 warnings");
});

test("missing data is never normal", () => {
  assert.equal(systemState(f("insufficient_data", "unsupported")).status, "insufficient_data");
  assert.equal(systemState([]).status, "insufficient_data");
  assert.deepEqual(systemState(f("normal", "information", "insufficient_data")), { status: "normal", title: "No warning", detail: "1 check passed, 1 for information, 1 not possible" });
  assert.equal(systemState(f("information", "insufficient_data")).status, "information");
  assert.equal(systemState(f("unsupported", "insufficient_data")).title, "Not judged");
  assert.equal(systemState(f("insufficient_data")).title, "Not enough data");
});

test("the altitude profile keeps gaps open and changes colour at a mode change", () => {
  const modes = [{ t0: 0, t1: 2, name: "A", reason: null }, { t0: 2, t1: 9, name: "B", reason: null }];
  const runs = profileRuns({ t: [0, 1, 2, 3, 4, 5, 6], v: [0, 1, 2, 3, null, 5, 6] }, modes);
  assert.deepEqual(runs.map((r) => [r.mode, r.points.map(([t]) => t)]), [["A", [0, 1, 2]], ["B", [2, 3]], ["B", [5, 6]]]);
});

test("the headline names the first critical incident and never claims health", () => {
  const score = { checks_evaluated: 3 } as Parameters<typeof headline>[0]["score"];
  const incident = (status: Status, t: number, title: string) => ({ status, t, title }) as Parameters<typeof headline>[0]["incidents"][number];
  const findings = f("normal", "warning") as Parameters<typeof headline>[0]["findings"];
  assert.deepEqual(headline({ incidents: [incident("warning", 5, "Failsafe"), incident("critical", 65, "Loss of control")], findings, score }), { status: "critical", text: "Loss of control at 1:05" });
  assert.deepEqual(headline({ incidents: [], findings, score }), { status: "warning", text: "1 check needs your attention" });
  assert.deepEqual(headline({ incidents: [], findings: [], score }), { status: "normal", text: "No warning in the 3 checks that could be made" });
  assert.equal(headline({ incidents: [], findings: [], score: { ...score, checks_evaluated: 0 } }).status, "insufficient_data");
});

test("the last moment of the log still has its mode", () => {
  const modes = [{ t0: 0, t1: 9.9996, name: "A", reason: null }, { t0: 9.9996, t1: 9.9996, name: "B", reason: null }];
  assert.equal(modeAt(modes, 10), "A");
  assert.equal(modeAt(modes, 10.5), null);
});
