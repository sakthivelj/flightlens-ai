// Groups the checks into the systems of the aircraft. Checked by systems.test.ts.
import { fmtT } from "./flight.ts";
import type { Analysis, Finding, Incident, Status } from "./types";

export const SYSTEMS = [
  { key: "power", label: "Battery and power", categories: ["battery", "power"], path: "/battery" },
  { key: "gps", label: "GPS", categories: ["gps"], path: "/gps" },
  { key: "vibration", label: "Vibration", categories: ["vibration"], path: "/vibration" },
  { key: "ekf", label: "Position estimate", categories: ["ekf"], path: "/ekf" },
  { key: "motors", label: "Motors", categories: ["motors"], path: "/motors" },
  { key: "control", label: "Failsafes and control", categories: ["failsafe", "flight"], path: "/incidents" },
  { key: "log", label: "Sensors and log", categories: ["sensors", "log"], path: "/timeline" },
] as const satisfies { key: string; label: string; categories: Finding["category"][]; path: string }[];

export interface SystemState {
  status: Extract<Status, "critical" | "warning" | "normal" | "information" | "insufficient_data">;
  title: string;
  detail: string;
}

/** The worst result decides. Only a check that passed makes a system normal: information was not judged, and no data is unknown. */
export function systemState(findings: Pick<Finding, "status" | "name">[]): SystemState {
  const of = (...status: Status[]) => findings.filter((f) => status.includes(f.status));
  const bad = [...of("critical"), ...of("warning")];
  const [passed, told, lacking, unsupported] = [of("normal").length, of("information").length, of("insufficient_data").length, of("unsupported").length];
  const rest = [told && `${told} for information`, lacking + unsupported && `${lacking + unsupported} not possible`].filter(Boolean).join(", ");
  if (bad.length)
    return { status: bad[0].status as "critical" | "warning", title: bad[0].status === "critical" ? "Critical" : bad.length > 1 ? `${bad.length} warnings` : "Warning", detail: bad.map((f) => f.name).join(", ") };
  if (passed) return { status: "normal", title: "No warning", detail: `${passed} ${passed === 1 ? "check" : "checks"} passed${rest && `, ${rest}`}` };
  if (told) return { status: "information", title: "Not judged", detail: rest };
  if (unsupported)
    return { status: "insufficient_data", title: "Not judged", detail: `${unsupported} ${unsupported === 1 ? "check has" : "checks have"} no verified limit for this vehicle${lacking ? `, ${lacking} without data` : ""}. This is not a pass.` };
  return { status: "insufficient_data", title: "Not enough data", detail: lacking ? "No check was possible. This is not a pass." : "An earlier version did not check this. Upload the log again." };
}

export const stateOf = (findings: Finding[], categories: readonly string[]) => systemState(findings.filter((f) => categories.includes(f.category)));

/** The incident to open with: the first critical one, because later ones often follow from it. Otherwise the first warning. */
export const leadIncident = (incidents: Incident[]) =>
  incidents.find((i) => i.status === "critical") ?? incidents.find((i) => i.status === "warning");

/** The most important result of a flight in one line. It never says that an aircraft is healthy. */
export function headline({ incidents = [], findings, score }: Pick<Analysis, "incidents" | "findings" | "score">): { status: SystemState["status"]; text: string } {
  const lead = leadIncident(incidents);
  const bad = findings.filter((f) => f.status === "critical" || f.status === "warning");
  const status = [lead, ...bad].some((x) => x?.status === "critical") ? "critical" : "warning";
  if (lead) return { status, text: `${lead.title} at ${fmtT(lead.t, 0)}` };
  if (bad.length) return { status, text: `${bad.length} ${bad.length === 1 ? "check needs" : "checks need"} your attention` };
  const n = score.checks_evaluated;
  if (n) return { status: "normal", text: `No warning in the ${n} ${n === 1 ? "check" : "checks"} that could be made` };
  return { status: "insufficient_data", text: "This log has too little data to check the flight" };
}
