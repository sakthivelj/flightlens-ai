import Link from "next/link";
import { AltitudeProfile } from "@/components/altitude-profile";
import { STATUS } from "@/components/status";
import { SystemBoard } from "@/components/system-board";
import { Button } from "@/components/ui/button";
import { ALTITUDE, BOARD, DURATION, EVENTS, MODES } from "@/lib/example";
import { fmtT } from "@/lib/flight";

const CHECKS = [
  ["Battery and power", "Voltage against your own limits, current, capacity used, internal resistance and the flight controller's supply."],
  ["Vibration and frequency", "Vibration levels and accelerometer clipping against ArduPilot's published limits, and the spectrum when the log has the data."],
  ["GPS", "Satellites, accuracy and outages. The path is broken where the fix was lost, not filled in."],
  ["Motors and position estimate", "Motor outputs and saturation, ESC data, and how well the sensors agreed with each other."],
  ["Control and mission", "How closely the vehicle followed its target attitude, altitude and planned route."],
  ["Several flights", "Up to six flights side by side, with changed settings. A drone profile follows one aircraft over time."],
];
const FORMATS = [
  [".bin", "ArduPilot DataFlash log from the SD card"],
  [".log", "ArduPilot DataFlash log as text"],
  [".ulg", "PX4 ULog"],
  [".tlog", "MAVLink telemetry recorded by a ground station"],
];
const PRIVACY = [
  "Your log is sent to the server that runs this site. It usually contains exact locations. The uploaded file is removed after analysis, and the extracted data stays until the flight is deleted.",
  "There are no accounts. Anyone who has a flight's address can open it, so share that address with care.",
  "You can delete a flight at any time. The Flights page shows when each one is deleted automatically.",
  "Your list of flights and your drone profiles are stored in this browser, not on the server.",
  "There is no analytics. The background map is off until you turn it on, because it contacts a map tile provider.",
];
const pct = (t: number) => `${(100 * t) / DURATION}%`;
const shell = "mx-auto w-full max-w-7xl px-4 sm:px-6";

export default function HomePage() {
  return (
    <>
      <div className="panel border-b">
        <div className={`${shell} grid gap-6 pt-10 pb-8 sm:pt-16`}>
          <h1 className="max-w-[17ch] text-4xl text-balance sm:text-6xl">Your drone wrote down what happened</h1>
          <p className="max-w-[62ch] text-lg text-muted-foreground">
            Upload an ArduPilot or PX4 flight log. FlightLens shows what looks wrong and when, with the recorded data behind it and, where one exists, the limit
            it was compared with. When the log lacks the data for a check, it says so.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button asChild size="lg"><Link href="/upload">Upload a flight log</Link></Button>
            <Button asChild size="lg" variant="outline"><Link href="/flights">Your flights</Link></Button>
          </div>
        </div>

        <figure className={`${shell} grid gap-4 pb-12`}>
          <div className="grid gap-x-8 gap-y-5 lg:grid-cols-[1fr_20rem]">
            <div className="min-w-0">
              <div className="relative h-52 border-b border-control sm:h-80" role="img" aria-label="Altitude of the example flight. It climbs to 107 m in 91 s, then falls to the ground in 17 s.">
                <AltitudeProfile series={ALTITUDE} modes={MODES} duration={DURATION} className="size-full animate-[fly_1.8s_ease-out]" />
                {EVENTS.map((e) => <span key={e.title} aria-hidden className={`absolute inset-y-0 w-px ${e.status === "critical" ? "bg-critical" : "bg-warning"}`} style={{ left: `min(${pct(e.t)}, 100% - 1px)` }} />)}
                <span className="absolute top-2 left-0 text-sm text-muted-foreground">Altitude, highest 107 m</span>
              </div>
              <div className="flex text-sm" aria-hidden>
                <span className="truncate pt-1.5" style={{ width: pct(MODES[0].t1) }}>Stabilize, flown by hand</span>
                <span className="truncate border-l border-control pt-1.5 pl-1.5">RTL</span>
              </div>
            </div>
            <ol className="grid content-end gap-2.5" aria-label="What happened in the example flight">
              {EVENTS.map((e) => {
                const { icon: Icon, color, label } = STATUS[e.status];
                return (
                  <li key={e.title} className="grid grid-cols-[3.75rem_1.25rem_1fr] items-baseline gap-x-1.5 text-base">
                    <span className="text-muted-foreground tabular-nums">{fmtT(e.t)}</span>
                    <Icon className={`mt-1 size-4 self-start ${color}`} aria-label={label} />
                    <span>{e.title}{!e.confirmed && <i className="text-muted-foreground"> (inferred)</i>}</span>
                  </li>
                );
              })}
            </ol>
          </div>
          <SystemBoard tiles={BOARD} />
          <figcaption className="max-w-[80ch] text-muted-foreground">
            A real crash, as FlightLens reads it. The log is <a href="https://github.com/ArduPilot/ardupilot/tree/Copter-4.3/Tools/LogAnalyzer/examples" target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-4">mechanical_fail.log</a>, a
            public example from the ArduPilot project. Inferred events were worked out from the data. The others were recorded by the autopilot.
          </figcaption>
        </figure>
      </div>

      <div className={`${shell} grid gap-14 py-14`}>
        <section className="grid gap-6">
          <h2 className="text-3xl">What it checks</h2>
          <dl className="grid gap-x-12 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
            {CHECKS.map(([name, text]) => <div key={name}><dt className="mb-1 text-base font-bold">{name}</dt><dd>{text}</dd></div>)}
          </dl>
        </section>
        <div className="grid items-start gap-14 lg:grid-cols-2 lg:gap-16">
          <section className="grid gap-4">
            <h2 className="text-3xl">Logs it reads</h2>
            <dl className="divide-y border-y">
              {FORMATS.map(([end, text]) => <div key={end} className="flex gap-4 py-2.5 text-base"><dt className="w-14 shrink-0 font-bold">{end}</dt><dd>{text}</dd></div>)}
            </dl>
            <p>Logs of up to 200 MB. An AI assistant and user accounts are planned and do not exist yet.</p>
          </section>
          <section className="grid gap-4">
            <h2 className="text-3xl">What happens to your data</h2>
            <ul className="grid max-w-[65ch] list-disc gap-2.5 pl-5">{PRIVACY.map((p) => <li key={p}>{p}</li>)}</ul>
          </section>
        </div>
        <p className="max-w-[75ch] border-t pt-6 text-muted-foreground">
          FlightLens helps you decide what to inspect. It cannot confirm that an aircraft is safe to fly, and it does not replace an inspection.
        </p>
      </div>
    </>
  );
}
