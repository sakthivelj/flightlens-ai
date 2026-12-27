# FlightLens AI

Upload an ArduPilot, PX4 or MAVLink flight log and get a technical diagnosis of the flight: what happened, what the evidence is, and what to inspect.

All results come from fixed, documented calculations on the recorded data. No AI service is used, and nothing is sent to one.

> FlightLens AI is a diagnostic aid. Its score and findings are not an airworthiness or safety certification.

![Overview of a crash log: what happened, the state of each system, and the altitude of the flight](docs/overview.png)

![3D replay of the same flight](docs/replay.png)

![Incident investigation with the events before it](docs/incident.png)

![Graphs of the same flight](docs/charts.png)

The screenshots show `mechanical_fail.log`, a public example log from the ArduPilot project.

## What works today

- ArduPilot DataFlash logs: `.BIN`, and `.log` text files. Checked with logs from firmware 3.0 to 4.6, and simulator logs from 4.8.
- PX4 ULog files (`.ulg`), checked with logs from PX4 1.9 to 1.15.
- MAVLink telemetry (`.tlog`) from a ground station. It is a lossy copy of the flight, so checks that need the full log say that they cannot decide.
- Copter, Plane, VTOL and Helicopter. Rover and Sub logs open too, but rules without a verified limit for them say so.
- Flight overview, with a score that shows every deduction, and data coverage shown separately.
- Incident investigation: crash, loss of control, failsafes, GPS loss, altitude loss and more. Each shows the recorded evidence, what happened in the 30 s before, possible factors, other explanations and what to inspect. It never states a root cause.
- 3D replay with artificial horizon, compass and map, forward and reverse, from 0.25x to 10x. The vehicle stands still where no position was recorded.
- Mission: the planned items with altitude and distance, when each one started, and how close the vehicle came to it.
- GPS quality and outages, and how closely the vehicle followed its target attitude and altitude. These are measurements, not PID advice.
- EKF analysis, motor and ESC analysis, and frequency analysis (FFT, power spectral density, spectrogram).
- 30 diagnostic rules for battery, power supply, vibration, GPS, EKF, motors, failsafes, recorded errors and log quality. Six of them are only for PX4. A rule without a verified limit for your autopilot or vehicle says so.
- Interactive graphs, GPS flight path, event timeline and parameter list, joined by one shared time cursor.
- Flight comparison: two to six flights with their figures, overlapping or side-by-side graphs, warnings, firmware and changed parameters. The figures cover the flight only, not the time on the ground.
- Drone profiles that follow one aircraft from flight to flight. They are kept in your browser, also after the server has deleted a log.
- Export to PDF, JSON and CSV. Coordinates are left out unless you ask for them.

Three rules shape the results:

1. **Missing data is never healthy.** A check without data says "not enough data" and does not count as passed.
2. **Recorded and inferred stay apart.** The timeline marks what the autopilot logged and what a rule concluded.
3. **Gaps stay gaps.** Graphs and the flight path are never joined across missing data.

## Not built yet

CSV import, PID analysis (overshoot, settling time, oscillation), the AI assistant, accounts, cloud storage, subscriptions and payments (phase 3). Fleet management, a developer API, an offline desktop app and underwater vehicle analysis (phase 4).

**There are no user accounts yet.** Each flight has a long random address, and anyone who has the address can open it. The list of flights and the drone profiles are kept in your browser only.

## Run it on Windows

You need [Python 3.12](https://www.python.org/downloads/) or newer and [Node.js 22](https://nodejs.org/) or newer.

First terminal, the API:

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Second terminal, the web app:

```powershell
cd frontend
npm install -g pnpm
pnpm install
pnpm build
pnpm start
```

Open http://localhost:3000. Use `pnpm dev` in place of the last two commands while you change the code.

## Run it with Docker

```
docker compose up --build
```

Then open http://localhost:3000. For a public server, read [docs/deployment.md](docs/deployment.md) first.

## Tests

```powershell
cd backend
.venv\Scripts\python tests\fetch_real_logs.py
.venv\Scripts\python -m pytest
cd ..\frontend
pnpm typecheck
pnpm test
```

- `test_analysis.py` writes small logs with one known fault each (voltage sag, GPS outage, vibration, failsafe, corrupted and truncated files) and checks that the right rule reports it.
- `test_real_logs.py` checks logs of real flights. Every attitude, battery, GPS and vibration value must equal what `pymavlink`, the reader behind MAVExplorer, returns. It also checks a known crash and a known in-flight brown-out.
- `test_formats.py` compares decoded PX4 and telemetry values with `pyulog` and `pymavlink`, and feeds the parsers damaged and hostile files.
- `test_ekf_motors.py`, `test_spectrum.py` and `test_incidents.py` check each analysis with known faults, missing data and real logs.
- `test_mission.py` checks the mission, GPS and control figures on small logs with known errors.
- `test_performance.py` checks the figures used to compare flights, against known values and against the raw records of a real flight.
- `test_api.py` covers upload, limits, export, expiry and deletion.

Values have not been compared with Mission Planner yet. No real ArduPilot log with a completed mission has been tested, and no PX4 log newer than 1.15.

## How it is built

```
backend/app/
  parsers/        one module per log format, all returning the same Log object
  analysis.py     what was recorded: arming, GPS, channels, events, metrics
  rules.py        the rule engine; each rule has an id, version, inputs, limits and sources
  ekf.py          estimator checks
  motors.py       motor and ESC checks, and motor layouts
  spectrum.py     frequency analysis
  mission.py      planned items against the recorded path
  gps.py          GPS quality figures
  control.py      target against actual attitude and altitude
  performance.py  figures used to compare flights
  incidents.py    incident investigation
  px4.py          PX4 names and the rules that apply only to PX4
  ardupilot.py    event, error and mode names from the ArduPilot source
  worker.py       analyses one log in its own process
  store.py        SQLite records and result files, including the database schema
  main.py         REST API
  report.py       PDF report
frontend/src/     Next.js app; lib/types.ts is the API contract
```

The API is documented at http://localhost:8000/api/docs while it runs. See also [docs/rules.md](docs/rules.md).

## Privacy

- The uploaded log is deleted as soon as it is analysed. Only the results are kept.
- Results are deleted after 30 days, or at once when you press Delete.
- The map shows no background by default. Turning it on tells the map provider roughly where the flight was.

## Licence and commercial use

FlightLens AI is source available under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). It is free for non-commercial use, such as hobby flying, personal study, teaching and public research. You may change it and share it on the same terms.

**Commercial use needs a paid licence.** To ask for one, [open an issue](https://github.com/sakthivelj/flightlens-ai/issues/new?title=Commercial%20licence%20request). Issues are public, so do not put confidential details in it.

Libraries, fonts and example logs from other projects keep their own licences.
