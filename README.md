# FlightLens AI

Upload an ArduPilot flight log and get a technical diagnosis of the flight: what happened, what the evidence is, and what to inspect.

All results come from fixed, documented calculations on the recorded data. No AI service is used, and nothing is sent to one.

> FlightLens AI is a diagnostic aid. Its score and findings are not an airworthiness or safety certification.

![Overview of a crash log: findings with their evidence](docs/overview.png)

![Graphs of the same flight](docs/charts.png)

The screenshots show `mechanical_fail.log`, a public example log from the ArduPilot project.

## What works today (Phase 1)

- ArduPilot DataFlash logs: `.BIN`, and `.log` text files. Checked with logs from firmware 3.0 to 4.6, and simulator logs from 4.8.
- Copter, Plane, VTOL and Helicopter. Rover and Sub logs open too, but rules without a verified limit for them say so.
- Flight overview, with a score that shows every deduction, and data coverage shown separately.
- 14 diagnostic rules for battery, power supply, vibration, clipping, GPS, failsafes, recorded errors, crash detection and log quality.
- Interactive graphs, GPS flight path, event timeline and parameter list, joined by one shared time cursor.
- Export to PDF, JSON and CSV. Coordinates are left out unless you ask for them.

Three rules shape the results:

1. **Missing data is never healthy.** A check without data says "not enough data" and does not count as passed.
2. **Recorded and inferred stay apart.** The timeline marks what the autopilot logged and what a rule concluded.
3. **Gaps stay gaps.** Graphs and the flight path are never joined across missing data.

## Not built yet

PX4 ULog, MAVLink `.tlog`, CSV import, 3D replay, EKF, motor, PID and FFT analysis, full incident investigation, flight comparison, the AI assistant, accounts, cloud storage, subscriptions and payments. These are phases 2 to 4.

**There are no user accounts yet.** Each flight has a long random address, and anyone who has the address can open it. The list of flights is kept in your browser only.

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
- `test_api.py` covers upload, limits, export, expiry and deletion.

Values have not been compared with Mission Planner yet.

## How it is built

```
backend/app/
  parsers/        one module per log format, all returning the same Log object
  analysis.py     what was recorded: arming, GPS, channels, events, metrics
  rules.py        the rule engine; each rule has an id, version, inputs, limits and sources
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
