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
  outdated?: string; // set when version 0.1 made the analysis. Then ekf, motors, spectrum, incidents and track.waypoints are absent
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
  ekf: Metric[];
  motors: Motors;
  spectrum: SpectrumSet;
  incidents: Incident[]; // sorted by t
  mission: Mission; // mission, gps and control are absent when a version before 0.3 made the analysis
  gps: Metric[];
  control: Metric[];
  performance?: Performance; // absent when a version before 0.3 made the analysis
  charts: ChartSpec[];
  channels: Record<string, ChannelInfo>;
  parameters: Record<string, number>;
  limitations: string[];
}

export interface Source {
  format: string; // "ArduPilot DataFlash (binary)"
  simulated: boolean; // true: recorded in a simulation. Must be shown prominently everywhere.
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

export type PerformanceGroup = "flight" | "battery" | "efficiency" | "vibration" | "motors" | "gps" | "tracking" | "warnings";

/** Figures of the flight itself, without the time on the ground, so that flights can be compared. */
export interface Performance {
  armed: [number, number][] | null; // null: the log does not say
  airborne: [number, number][] | null;
  under_way: { armed: boolean; airborne: boolean }; // true: the log starts after the first arming or takeoff, so its time is not known
  basis: "airborne" | "armed" | "unknown"; // the time that the figures cover
  missing: string; // why there are no flight figures, or ""
  metrics: (Metric & { group: PerformanceGroup })[];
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
  category: "battery" | "vibration" | "gps" | "power" | "failsafe" | "sensors" | "flight" | "log" | "ekf" | "motors";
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
  source: string; // "ERR", "EV", "MODE", "MSG", "vehicle_status.nav_state", "rule BAT-001"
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
  waypoints: { seq: number; name: string; lat: number; lon: number; alt: number | null }[]; // mission items with a position; [] if none
}

/** Holds no coordinates. Positions are in track.waypoints, with the same `seq`. */
export interface Mission {
  note: string; // why there is no mission, or that it was not flown
  known?: boolean; // false or absent: an empty `flown` does not mean that it was not flown
  flown: [number, number][]; // time in mission mode, in flight
  items: {
    seq: number;
    command: number; // MAV_CMD
    name: string;
    detail: string; // "Wait 5 s"
    position: boolean;
    alt: number | null;
    alt_ref: string; // "above home", or "" when the log does not say
    leg_m: number | null; // straight line from the item before it
    started: number[]; // when the autopilot recorded that it started this item
    closest: { t: number; m: number } | null; // smallest horizontal distance of the recorded path in mission mode
  }[];
  metrics: Metric[];
}

export interface Motors {
  note: string; // what was available, or why nothing is
  layout: { name: string; source: string } | null; // null: the motor positions are not verified, so do not draw them
  motors: {
    number: number; // motor number of the autopilot, from 1
    output: string; // "RCOU.C1"
    x: number | null; // right of centre, -1..1. null when layout is null
    y: number | null; // ahead of centre, -1..1
    spin: "cw" | "ccw" | null; // seen from above
    mean_pct: number | null; // mean output in flight, 0-100 % of the configured range
    max_pct: number | null;
    saturated_pct: number | null; // share of the flight at the upper limit
    rpm: number | null; // median in flight
    temp_max: number | null; // ESC, degrees C
    current: number | null; // mean, A
  }[];
  metrics: Metric[];
}

export interface SpectrumSet {
  note: string; // what was analysed, or why frequency analysis is not possible for this log
  sources: Spectrum[];
}

export interface Spectrum {
  id: string;
  label: string; // "Accelerometer, IMU 1"
  source: string; // "ISBD" or "IMU[0]"
  unit: string; // of psd: "dB, (m/s²)²/Hz"
  sample_hz: number;
  resolution_hz: number;
  windows: number; // averaged
  freqs: number[]; // Hz, at most 512
  psd: { x: number[]; y: number[]; z: number[] }; // same length as freqs
  peaks: { axis: "x" | "y" | "z"; hz: number; level: number; note: string }[]; // strongest first
  markers: { hz: number; label: string }[]; // e.g. measured motor speed, notch filter centre
  spectrogram: { t: number[]; f: number[]; db: (number | null)[][] } | null; // db[time][frequency], at most 160 x 128
}

export interface Incident {
  id: string; // stable within one analysis: "crash-1"
  kind: string; // "crash", "altitude_loss", "battery_failsafe", ...
  title: string;
  t: number;
  t_end: number;
  status: Status; // critical | warning | information
  confirmed: boolean; // true: the autopilot recorded it. false: a rule inferred it from the data.
  confidence: "low" | "medium" | "high"; // that the incident happened
  summary: string;
  window: [number, number]; // up to 30 s before and 10 s after, cut to the log
  evidence: { text: string; t: number | null; source: string }[];
  before: { t: number; text: string; source: string; confirmed: boolean }[]; // what came before it, in order
  factors: { text: string; confidence: "low" | "medium" | "high"; evidence: { text: string; t: number | null; source: string }[] }[]; // possible, never proven
  alternatives: string[]; // other explanations that fit the same data
  missing: string[]; // telemetry that would help to decide
  inspection: string[];
  charts: string[]; // ChartSpec ids worth opening
}

export interface ChartSpec {
  id: string; // "battery_voltage"
  title: string;
  group: "flight" | "battery" | "vibration" | "gps" | "attitude" | "power" | "ekf" | "motors";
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
