// What this app reads from mechanical_fail.log, a public example log of the ArduPilot project:
// https://github.com/ArduPilot/ardupilot/tree/Copter-4.3/Tools/LogAnalyzer/examples
// These are results of the analysis, not made-up values. The altitude is reduced to the lowest and highest sample of each 1.2 s.
import type { ModeSpan } from "./types";
import type { SystemState } from "./systems";

export const DURATION = 110.139;
export const MODES: ModeSpan[] = [
  { t0: 0, t1: 90.931, name: "Stabilize", reason: null },
  { t0: 90.931, t1: 110.139, name: "RTL", reason: null },
];
export const ALTITUDE = {
  t: [
  0.0, 1.0, 1.4, 2.2, 2.6, 3.2, 3.8, 4.6, 5.0, 6.0, 6.6, 6.8, 7.8, 8.4, 8.6, 9.4, 9.8, 10.8, 11.0, 12.2, 12.4, 13.4, 13.6, 14.6,
  14.8, 15.8, 16.0, 17.0, 17.2, 18.2, 18.4, 19.4, 19.8, 20.6, 21.2, 21.8, 22.0, 23.0, 23.4, 24.4, 24.6, 25.6, 25.8, 26.8, 27.0, 28.0, 28.2, 29.2,
  29.4, 30.4, 30.6, 31.6, 31.8, 32.8, 33.0, 34.2, 34.5, 35.5, 35.7, 36.7, 36.9, 37.9, 38.1, 39.1, 39.3, 40.3, 40.5, 41.5, 41.7, 42.7, 42.9, 43.9,
  44.1, 45.3, 45.7, 46.5, 46.7, 47.7, 47.9, 48.9, 49.1, 50.1, 50.3, 51.3, 51.5, 52.5, 52.7, 53.3, 53.9, 54.9, 55.1, 56.3, 56.5, 57.5, 57.7, 58.7,
  58.9, 59.9, 60.1, 61.1, 61.3, 62.3, 62.5, 63.5, 63.7, 64.7, 64.9, 65.9, 66.1, 67.3, 67.5, 68.5, 68.7, 69.7, 69.9, 70.9, 71.1, 72.1, 72.3, 73.3,
  73.5, 74.5, 74.7, 75.7, 76.1, 76.9, 77.7, 78.3, 78.5, 79.5, 79.7, 80.7, 80.9, 81.9, 82.1, 83.1, 83.3, 84.3, 84.5, 85.5, 85.7, 86.7, 86.9, 87.9,
  88.1, 89.3, 89.5, 90.5, 90.7, 91.3, 91.9, 92.9, 93.1, 94.1, 94.3, 95.3, 95.5, 96.5, 96.7, 97.7, 97.9, 98.9, 99.1, 100.3, 100.5, 101.5, 101.7, 102.7,
  102.9, 103.9, 104.1, 105.2, 105.4, 106.4, 106.6, 107.6, 107.8, 108.7, 109.1, 110.0,
  ],
  v: [
  0.1, 0.0, 0.0, 0.0, 0.0, 0.0, -0.1, -0.1, -0.1, -0.1, -0.1, -0.2, -0.2, -0.2, -0.2, -0.2, -0.1, 0.2, 0.2, 1.9, 2.4, 4.4, 4.7, 6.5,
  6.9, 8.7, 9.1, 10.7, 10.9, 12.0, 12.1, 11.7, 11.6, 12.1, 12.3, 12.1, 12.1, 11.9, 11.9, 12.4, 12.6, 13.5, 13.8, 15.7, 16.2, 18.3, 18.7, 20.7,
  21.0, 22.7, 23.0, 23.9, 24.0, 24.9, 25.2, 27.1, 27.4, 28.7, 28.9, 30.1, 30.4, 31.1, 31.2, 32.2, 32.5, 33.9, 34.0, 35.0, 35.3, 37.0, 37.2, 38.7,
  39.1, 40.2, 40.2, 40.8, 41.0, 42.6, 42.9, 44.4, 44.6, 45.0, 45.1, 45.5, 45.5, 45.3, 45.2, 44.9, 45.2, 46.1, 46.3, 48.3, 48.7, 51.4, 51.9, 54.6,
  55.1, 57.9, 58.5, 60.8, 61.1, 63.4, 63.9, 66.3, 66.7, 68.0, 68.2, 69.2, 69.4, 71.0, 71.3, 73.4, 74.1, 77.5, 78.1, 80.2, 80.5, 81.8, 82.0, 83.0,
  83.2, 84.5, 84.7, 85.6, 85.7, 85.4, 85.2, 85.9, 86.2, 87.8, 88.1, 90.2, 90.5, 91.5, 91.8, 92.9, 93.3, 95.5, 95.9, 97.5, 97.6, 98.3, 98.5, 99.9,
  100.2, 103.2, 103.8, 106.0, 106.4, 107.3, 107.1, 104.5, 103.3, 97.2, 95.5, 90.2, 89.5, 83.8, 82.5, 76.0, 74.6, 69.3, 67.9, 58.6, 56.9, 50.3, 49.1, 44.2,
  43.1, 36.1, 34.4, 27.1, 25.4, 12.4, 9.8, 0.1, -1.2, -4.3, -4.5, -3.8,
  ],
};
export const EVENTS = [
  { t: 88.128, title: "Fence breach", status: "warning", confirmed: true },
  { t: 90.931, title: "Radio failsafe", status: "warning", confirmed: true },
  { t: 91.132, title: "Loss of control", status: "critical", confirmed: false },
  { t: 93.134, title: "Sudden loss of altitude", status: "critical", confirmed: false },
  { t: 110.139, title: "Crash detected by the autopilot", status: "critical", confirmed: true },
] as const;
export const BOARD: (SystemState & { label: string })[] = [
  { label: "Battery and power", status: "warning", title: "Warning", detail: "Flight controller supply voltage" },
  { label: "GPS", status: "warning", title: "Warning", detail: "GPS quality" },
  { label: "Vibration", status: "insufficient_data", title: "Not enough data", detail: "No check was possible. This is not a pass." },
  { label: "Position estimate", status: "insufficient_data", title: "Not enough data", detail: "No check was possible. This is not a pass." },
  { label: "Motors", status: "warning", title: "Warning", detail: "Motor output at its limit" },
  { label: "Failsafes and control", status: "critical", title: "Critical", detail: "Crash or loss of control, Failsafes" },
  { label: "Sensors and log", status: "normal", title: "No warning", detail: "2 checks passed" },
];
