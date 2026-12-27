"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import {
  Activity, AudioWaveform, BatteryMedium, ChartLine, Compass, Download, Fan, FlaskConical, Gauge, ListOrdered, Map, Menu, PanelLeftClose, PanelLeftOpen,
  Rotate3d, SearchAlert, SlidersHorizontal,
} from "lucide-react";
import { DeleteFlight } from "@/components/delete-flight";
import { FlightStrip } from "@/components/flight-strip";
import { Alert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { ApiError, useFlight } from "@/lib/api";
import { fmtSize, fmtT } from "@/lib/flight";
import { complete, FlightContext, useHistory, useTime } from "@/lib/store";
import type { Flight } from "@/lib/types";
import { cn } from "@/lib/utils";

const SECTIONS = [
  ["", "Overview", Gauge],
  ["/incidents", "Incidents", SearchAlert],
  ["/replay", "Replay", Rotate3d],
  ["/charts", "Charts", ChartLine],
  ["/map", "Map", Map],
  ["/battery", "Battery", BatteryMedium],
  ["/vibration", "Vibration", Activity],
  ["/ekf", "EKF", Compass],
  ["/motors", "Motors", Fan],
  ["/frequency", "Frequency", AudioWaveform],
  ["/timeline", "Timeline", ListOrdered],
  ["/parameters", "Parameters", SlidersHorizontal],
] as const;

export default function FlightLayout({ children }: { children: React.ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const { flight, error } = useFlight(id);
  const { save, markGone } = useHistory();
  const gone = error instanceof ApiError && error.status === 404;

  useEffect(() => { if (flight) save(flight); }, [flight, save]);
  useEffect(() => { if (gone) markGone(id); }, [gone, id, markGone]);
  useEffect(() => () => useTime.setState({ cursor: null, range: null, playing: false }), [id]);

  const analysis = flight?.analysis;
  const context = useMemo(() => analysis && { id, analysis: complete(analysis), old: !("incidents" in analysis) }, [id, analysis]);

  if (gone)
    return (
      <Notice title="This flight is no longer available">
        <Alert status="critical">{error.message}</Alert>
        <p>Flights are removed from the server when they expire or are deleted. Upload the log again to analyse it.</p>
        <UploadLink />
      </Notice>
    );
  if (!flight)
    return (
      <Notice title="Opening flight">
        {error ? <Alert status="warning">{error.message} Trying again every few seconds.</Alert> : <p role="status">Loading the analysis.</p>}
      </Notice>
    );
  if (flight.status === "failed")
    return (
      <Notice title="This log could not be analysed">
        <p className="break-all">{flight.filename}, {fmtSize(flight.size_bytes)}</p>
        <Alert status="critical">{flight.error ?? "The analysis failed without giving a reason."}</Alert>
        <div className="flex gap-2"><UploadLink /><Delete flight={flight} /></div>
      </Notice>
    );
  if (!context)
    return (
      <Notice title={flight.status === "queued" ? "Waiting for analysis to start" : "Analysing the log"}>
        <p className="break-all">{flight.filename}, {fmtSize(flight.size_bytes)}</p>
        <progress className="h-2 w-full accent-primary" aria-label="Analysis in progress" />
        <p role="status">{error ? `${error.message} Still checking.` : "The results open here when they are ready. You can leave and return from Flights."}</p>
      </Notice>
    );

  return (
    <FlightContext value={context}>
      <Dashboard flight={flight}>{children}</Dashboard>
    </FlightContext>
  );
}

const Notice = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div className="mx-auto grid w-full max-w-xl gap-4 px-4 py-12">
    <h1 className="text-2xl">{title}</h1>
    {children}
  </div>
);
const UploadLink = () => <Button asChild><Link href="/upload">Upload a flight log</Link></Button>;

function Delete({ flight }: { flight: Flight }) {
  const router = useRouter();
  return <DeleteFlight id={flight.id} filename={flight.filename} onDeleted={() => router.push("/flights")} />;
}

function Dashboard({ flight, children }: { flight: Flight; children: React.ReactNode }) {
  const { source, duration_s } = flight.analysis!;
  const pathname = usePathname();
  const base = `/flights/${flight.id}`;
  const [collapsed, setCollapsed] = useState(false);
  const [menu, setMenu] = useState(false); // small screens only
  const current = SECTIONS.find(([path]) => pathname === base + path)?.[1];
  useEffect(() => { document.title = `${flight.filename} | FlightLens AI`; }, [flight.filename, pathname]);
  const facts = [
    ["Firmware", [source.firmware, source.firmware_version].filter(Boolean).join(" ")],
    ["Vehicle", [source.vehicle_type, source.frame].filter(Boolean).join(", ")],
    ["Date", source.started_at && `${new Date(source.started_at).toLocaleString(undefined, { timeZone: "UTC", dateStyle: "medium", timeStyle: "short" })} UTC`],
    ["Duration", fmtT(duration_s, 0)],
  ];

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 bg-card px-4 pt-4 pb-2">
        <div className="min-w-0">
          <h1 className="text-xl break-all">{flight.filename}</h1>
          <dl className="mt-1 flex flex-wrap gap-x-5 gap-y-0.5">
            {facts.map(([label, value]) => (
              <div key={label} className="flex gap-1.5">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className={value ? "" : "text-unknown italic"}>{value || "not in this log"}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div className="flex gap-2"><Downloads flight={flight} /><Delete flight={flight} /></div>
      </div>

      <div className="sticky top-0 z-30 border-b bg-card">
        {source.simulated && (
          <p className="flex items-center gap-2 bg-[#fbb315] px-4 py-1.5 font-bold text-[#201500]">
            <FlaskConical className="size-4 shrink-0" aria-hidden />Simulated flight (SITL). No real aircraft produced this data.
          </p>
        )}
        <FlightStrip />
      </div>

      <div className="flex flex-1 flex-col md:flex-row">
        <nav
          aria-label="Flight sections"
          className={cn("grid shrink-0 grid-cols-2 border-b bg-card md:sticky md:top-22 md:block md:self-start md:border-b-0 md:bg-transparent md:p-2", collapsed ? "md:w-14" : "md:w-44")}
        >
          <button
            type="button" aria-expanded={menu} onClick={() => setMenu(!menu)}
            className="col-span-2 flex h-11 items-center gap-2.5 px-4 font-bold -outline-offset-2 hover:bg-raised md:hidden"
          >
            <Menu className="size-4 shrink-0" aria-hidden />Section: {current}
          </button>
          {SECTIONS.map(([path, label, Icon]) => {
            const active = pathname === base + path;
            return (
              <Link
                key={path} href={base + path} aria-current={active ? "page" : undefined} title={collapsed ? label : undefined} onClick={() => setMenu(false)}
                className={cn(
                  "h-11 items-center gap-2.5 border-l-4 border-transparent px-3 -outline-offset-2 hover:bg-raised md:flex md:h-9 md:rounded-sm md:border-l-0",
                  menu ? "flex" : "hidden",
                  active && "border-primary bg-raised font-bold text-primary",
                )}
              >
                <Icon className="size-4 shrink-0" aria-hidden />
                <span className={collapsed ? "md:sr-only" : ""}>{label}</span>
              </Link>
            );
          })}
          <button
            type="button" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}
            className="mt-2 hidden h-9 items-center gap-2.5 rounded-sm px-3 text-muted-foreground hover:bg-raised md:flex"
          >
            {collapsed ? <PanelLeftOpen className="size-4 shrink-0" aria-hidden /> : <PanelLeftClose className="size-4 shrink-0" aria-hidden />}
            <span className={collapsed ? "sr-only" : ""}>{collapsed ? "Expand menu" : "Collapse menu"}</span>
          </button>
        </nav>
        <div className="grid min-w-0 flex-1 content-start gap-8 p-4 md:border-l lg:p-6">{children}</div>
      </div>
    </>
  );
}

function Downloads({ flight }: { flight: Flight }) {
  const [coords, setCoords] = useState(false);
  const links = [
    ["PDF report", `report.pdf?coords=${+coords}`],
    ["JSON analysis", `export.json?coords=${+coords}`],
    ["CSV of all channels", "export.csv"],
  ];
  return (
    <details className="relative">
      <summary className="flex h-9 list-none items-center gap-2 rounded-sm border border-control px-3 font-bold hover:bg-raised">
        <Download className="size-4" aria-hidden />Download
      </summary>
      <div className="absolute left-0 z-40 mt-1 grid w-72 gap-1 rounded-sm border bg-card p-2 shadow-lg sm:right-0 sm:left-auto">
        {links.map(([label, path]) => (
          <a key={label} href={`/api/flights/${flight.id}/${path}`} target="_blank" rel="noopener" className="rounded-sm px-2 py-2 font-bold hover:bg-raised">{label}</a>
        ))}
        <label className="flex gap-2 border-t px-2 pt-3 pb-1">
          <input type="checkbox" checked={coords} onChange={(e) => setCoords(e.target.checked)} className="mt-1 accent-primary" />
          <span>Include exact coordinates in PDF and JSON. Leave this off if you plan to share the file. CSV never contains coordinates.</span>
        </label>
      </div>
    </details>
  );
}
