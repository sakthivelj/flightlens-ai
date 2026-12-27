// API contract between the FastAPI backend and this app.
// All times `t` are seconds since the first timestamp in the log.
// null always means "not available in this log". Never render it as zero or healthy.

export type Status =
  | "normal"
  | "information"
  | "warning"
  | "critical"
  | "insufficient_data"
  | "unsupported";

export type JobStatus = "queued" | "processing" | "done" | "failed";

/** GET /api/flights/{id}. POST /api/flights (multipart `file`) returns 202 with the same shape. */
export interface Flight {
  id: string;
  filename: string;
  size_bytes: number;
  created_at: string; // ISO 8601 UTC
  expires_at: string | null; // automatic deletion time
  status: JobStatus;
  error: string | null; // human readable, set when status is "failed"
  analysis: Analysis | null; // set when status is "done"
}

export interface Analysis {
  engine_version: string;
  source: Source;
  duration_s: number;
  overview: Metric[];
  score: Score;
  coverage: Coverage;
  findings: Finding[];
  events: FlightEvent[]; // sorted by t
  modes: ModeSpan[];
  track: Track;
  battery: Metric[];
  vibration: Metric[];
  charts: ChartSpec[];
  channels: Record<string, ChannelInfo>;
  parameters: Record<string, number>;
  limitations: string[];
}

export interface Source {
  format: string; // "ArduPilot DataFlash (binary)"
  simulated: boolean; // true: SITL log. Must be shown prominently everywhere.
  firmware: string | null; // "ArduCopter"
  firmware_version: string | null; // "V4.5.1"
  firmware_hash: string | null;
  board: string | null;
  vehicle_type: string | null; // "Multicopter"
  frame: string | null;
  started_at: string | null; // ISO UTC from GPS time, null when no GPS time was logged
  sensors: { name: string; detail: string }[];
  message_counts: Record<string, number>;
  warnings: string[]; // truncated / corrupted / unusual log notes
}

export interface Metric {
  key: string;
  label: string;
  value: number | string | null;
  unit: string; // "" when unitless
  source: string; // e.g. "GPS.Spd"
  note: string; // how it was derived, or why it is missing
}

export interface Score {
  value: number | null; // 0-100, null when too little could be checked
  checks_evaluated: number;
  checks_total: number;
  deductions: { rule_id: string; name: string; status: Status; points: number }[];
  explanation: string;
  disclaimer: string;
}

export interface Coverage {
  percent: number;
  items: { key: string; label: string; status: "available" | "partial" | "missing"; detail: string }[];
}

export interface Finding {
  rule_id: string;
  rule_version: string;
  name: string;
  category: "battery" | "vibration" | "gps" | "power" | "failsafe" | "sensors" | "flight" | "log";
  status: Status;
  confidence: "low" | "medium" | "high" | null;
  simple: string; // beginner explanation
  technical: string; // engineer explanation
  evidence: { text: string; t: number | null; source: string }[];
  thresholds: { label: string; value: number; unit: string; source: string; url: string | null }[];
  intervals: [number, number][];
  inspection: string[];
  missing: string[]; // missing telemetry
  chart: string | null; // ChartSpec.id to link to
}

export interface FlightEvent {
  t: number;
  kind: "mode" | "arming" | "error" | "failsafe" | "message" | "event" | "gps" | "crash" | "detected";
  status: Status; // normal | information | warning | critical
  title: string;
  detail: string;
  source: string; // "ERR", "EV", "MODE", "MSG", "rule BAT-001"
  confirmed: boolean; // true: recorded by the autopilot. false: inferred by a rule.
}

export interface ModeSpan {
  t0: number;
  t1: number;
  name: string;
  reason: string | null;
}

export interface Track {
  // Split wherever GPS fix was lost. Never join segments with a line.
  segments: { t: number; lat: number; lon: number; alt: number | null; speed: number | null }[][];
  home: { lat: number; lon: number } | null;
  takeoff: { t: number; lat: number; lon: number } | null;
  landing: { t: number; lat: number; lon: number } | null;
  outages: [number, number][];
}

export interface ChartSpec {
  id: string; // "battery_voltage"
  title: string;
  group: "flight" | "battery" | "vibration" | "gps" | "attitude" | "power";
  unit: string;
  channels: string[];
  kind: "time" | "scatter"; // scatter: channels[0] is x, channels[1] is y, colour by time
  lines: { value: number; label: string; status: Status }[]; // threshold lines
}

export interface ChannelInfo {
  label: string;
  unit: string;
  source: string; // "BAT[0].Volt"
  rate_hz: number;
  count: number;
}

/** GET /api/flights/{id}/series?names=a,b&t0=&t1=&points=2000
 *  Min/max decimated, so peaks survive. null in v is a gap in the log: break the line there. */
export type SeriesResponse = Record<string, { t: number[]; v: (number | null)[] }>;

// Other endpoints:
// DELETE /api/flights/{id}                      -> 204, permanent
// GET    /api/flights/{id}/report.pdf?coords=0  -> PDF; coords=1 includes real coordinates
// GET    /api/flights/{id}/export.json?coords=0
// GET    /api/flights/{id}/export.csv?names=a,b
// GET    /api/rules                             -> rule catalogue
// GET    /api/health
// Errors are { "detail": string } with 400, 404, 409 (not ready), 413 (too large), 429 (rate limit).
