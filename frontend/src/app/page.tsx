import Link from "next/link";
import { CircleCheck, CircleDashed } from "lucide-react";
import { Button } from "@/components/ui/button";

const READS = [
  ["Battery and power", "Voltage against your own limits, current, capacity used, internal resistance and the flight controller's supply."],
  ["Vibration", "Vibration levels and accelerometer clipping against ArduPilot's published limits."],
  ["GPS", "Satellites, accuracy and outages. The path is broken where the fix was lost, not filled in."],
  ["Motors, EKF and frequency", "Motor outputs and saturation, the health of the position estimator, and the vibration spectrum when the log has the data."],
  ["Incidents", "What happened before a crash, failsafe or loss of altitude, with possible factors and what else could explain it."],
  ["Several flights", "Up to six flights side by side: figures, graphs, warnings and changed settings. A drone profile follows one aircraft over time."],
  ["Events", "Modes, arming, errors, failsafes and messages in order, with recorded and inferred events kept apart."],
];

const SUPPORT = [
  [true, "ArduPilot DataFlash, binary (.bin)"],
  [true, "ArduPilot DataFlash, text (.log)"],
  [true, "PX4 ULog (.ulg)"],
  [true, "MAVLink telemetry (.tlog)"],
  [true, "3D flight replay"],
  [true, "Flight comparison and drone profiles"],
  [false, "AI assistant"],
  [false, "User accounts"],
] as const;

const PRIVACY = [
  "Your log is sent to the server that runs this site. It usually contains exact locations. The uploaded file is removed after analysis, and the extracted data stays until the flight is deleted.",
  "There are no accounts. Anyone who has a flight's address can open it, so share that address with care.",
  "You can delete a flight at any time. The Flights page shows when each one is deleted automatically.",
  "Your list of flights and your drone profiles are stored in this browser, not on the server.",
  "There is no analytics. The background map is off until you turn it on, because it contacts a map tile provider.",
];

export default function HomePage() {
  return (
    <div className="mx-auto grid w-full max-w-6xl gap-14 px-4 py-10 sm:px-6 sm:py-16">
      <div className="grid items-start gap-10 lg:grid-cols-[1fr_24rem] lg:gap-16">
        <div className="grid gap-6">
          <h1 className="max-w-[18ch] text-4xl sm:text-5xl">Find out what your flight log recorded</h1>
          <p className="max-w-[60ch] text-lg">
            Upload an ArduPilot or PX4 log. FlightLens checks battery, vibration, GPS, motors and failsafes, and shows the time,
            the data and the limit behind every finding. When the log lacks the data for a check, it says so.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button asChild size="lg"><Link href="/upload">Upload a flight log</Link></Button>
            <Button asChild size="lg" variant="outline"><Link href="/flights">Open a previous flight</Link></Button>
          </div>
        </div>
        <section className="rounded-md border bg-card p-5">
          <h2 className="mb-2 text-lg">What works today</h2>
          <ul className="divide-y">
            {SUPPORT.map(([ready, name]) => (
              <li key={name} className="flex items-center justify-between gap-3 py-2">
                <span className={ready ? "" : "text-muted-foreground"}>{name}</span>
                <span className={`flex shrink-0 items-center gap-1.5 ${ready ? "font-bold text-normal" : "text-muted-foreground"}`}>
                  {ready ? <CircleCheck className="size-4" aria-hidden /> : <CircleDashed className="size-4" aria-hidden />}
                  {ready ? "Supported" : "Planned"}
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <div className="grid gap-10 border-t pt-10 lg:grid-cols-2 lg:gap-16">
        <section className="grid content-start gap-4">
          <h2 className="text-2xl">What it looks at</h2>
          <dl className="grid gap-4">
            {READS.map(([name, text]) => (
              <div key={name}><dt className="text-base font-bold">{name}</dt><dd className="max-w-[60ch]">{text}</dd></div>
            ))}
          </dl>
        </section>
        <section className="grid content-start gap-4">
          <h2 className="text-2xl">What happens to your data</h2>
          <ul className="grid max-w-[60ch] list-disc gap-3 pl-5">{PRIVACY.map((p) => <li key={p}>{p}</li>)}</ul>
        </section>
      </div>
      <p className="max-w-[75ch] border-t pt-6 text-muted-foreground">
        FlightLens helps you decide what to inspect. It cannot confirm that an aircraft is safe to fly, and it does not replace an inspection.
      </p>
    </div>
  );
}
