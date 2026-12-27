"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import {
  Activity, AudioWaveform, BatteryMedium, ChartLine, Compass, Crosshair, Download, Fan, FlaskConical, Gauge, ListOrdered, Map, Menu, PanelLeftClose, PanelLeftOpen,
  Rotate3d, Route, Satellite, SearchAlert, SlidersHorizontal, type LucideIcon,
} from "lucide-react";
import { DeleteFlight } from "@/components/delete-flight";
import { FlightStrip } from "@/components/flight-strip";
import { Alert, STATUS } from "@/components/status";
import { Button } from "@/components/ui/button";
import { ApiError, useFlight } from "@/lib/api";
import { fmtSize, fmtT } from "@/lib/flight";
import { complete, FlightContext, useAnalysis, useHistory, useTime } from "@/lib/store";
import type { Flight } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Path, name, icon, what the page shows, and the categories of checks whose result is marked in the menu. */
const GROUPS: [string, [string, string, LucideIcon, string, string[]][]][] = [
  ["Flight", [
    ["", "Overview", Gauge, "", []],
    ["/incidents", "Incidents", SearchAlert, "What went wrong, what came before it, and what could explain it.", []],
    ["/mission", "Mission", Route, "The plan stored in the autopilot, and how closely the vehicle flew it.", []],
    ["/replay", "Replay", Rotate3d, "The recorded flight in 3D, on the map and on the instruments.", []],
    ["/map", "Map", Map, "The recorded path, coloured by flight mode.", []],
    ["/timeline", "Timeline", ListOrdered, "Every mode change, warning and message in order.", ["sensors", "log"]],
  ]],
  ["Systems", [
    ["/battery", "Battery", BatteryMedium, "Voltage, current and charge, against the limits set on this vehicle.", ["battery", "power"]],
    ["/gps", "GPS", Satellite, "Whether the receiver had a position, and how good it was.", ["gps"]],
    ["/vibration", "Vibration", Activity, "How much the frame shook the sensors.", ["vibration"]],
    ["/frequency", "Frequency", AudioWaveform, "Which frequencies the vibration contains.", []],
    ["/ekf", "EKF", Compass, "How well the sensors agreed with the autopilot's estimate of position and attitude.", ["ekf"]],
    ["/motors", "Motors", Fan, "What the autopilot asked of each motor, and what the ESCs reported.", ["motors"]],
    ["/control", "Control", Crosshair, "How closely the vehicle followed its target attitude and altitude.", []],
  ]],
  ["Data", [
    ["/charts", "Charts", ChartLine, "Every recorded value over time. Drag across a chart to zoom all of them.", []],
    ["/parameters", "Parameters", SlidersHorizontal, "The settings stored in this log.", []],
    ["/report", "Report", Download, "Download the analysis as a PDF, JSON or CSV file.", []],
  ]],
];

export default function FlightLayout({ children }: { children: React.ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const { flight, error } = useFlight(id);
  const { save, markGone } = useHistory();
  const gone = error instanceof ApiError && error.status === 404;

  useEffect(() => { if (flight) save(flight); }, [flight, save]);
  useEffect(() => { if (gone) markGone(id); }, [gone, id, markGone]);
  useEffect(() => () => useTime.setState({ cursor: null, range: null, playing: false }), [id]);

  const analysis = flight?.analysis;
  const context = useMemo(() => analysis && { id, analysis: complete(analysis), old: !("incidents" in analysis), older: !("mission" in analysis) }, [id, analysis]);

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
  const { source, duration_s, findings, incidents } = useAnalysis().analysis;
  const pathname = usePathname();
  const base = `/flights/${flight.id}`;
  const [collapsed, setCollapsed] = useState(false);
  const [menu, setMenu] = useState(false); // small screens only
  const current = GROUPS.flatMap(([, sections]) => sections).find(([path]) => pathname === base + path);
  useEffect(() => { document.title = `${current?.[1] ?? "Flight"}, ${flight.filename} | FlightLens AI`; }, [current, flight.filename]);
  const facts = [
    ["Firmware", [source.firmware, source.firmware_version].filter(Boolean).join(" ")],
    ["Vehicle", [source.vehicle_type, source.frame].filter(Boolean).join(", ")],
    ["Date", source.started_at && `${new Date(source.started_at).toLocaleString(undefined, { timeZone: "UTC", dateStyle: "medium", timeStyle: "short" })} UTC`],
    ["Duration", fmtT(duration_s, 0)],
  ];
  const mark = (path: string, categories: string[]) => {
    const seen = path === "/incidents" ? incidents.map((i) => i.status) : findings.filter((f) => categories.includes(f.category)).map((f) => f.status);
    return seen.includes("critical") ? "critical" : seen.includes("warning") ? "warning" : null;
  };

  return (
    // Height of the bar that stays on top, for everything that has to stay below it.
    <div className="flex flex-1 flex-col" style={{ "--strip": source.simulated ? "9.7rem" : "7.4rem" } as React.CSSProperties}>
      <div className="panel flex flex-wrap items-start justify-between gap-x-6 gap-y-3 px-4 pt-3 pb-1">
        <div className="min-w-0">
          <p className="text-lg font-bold break-all">{flight.filename}</p>
          <dl className="flex flex-wrap gap-x-5 gap-y-0.5">
            {facts.map(([label, value]) => (
              <div key={label} className="flex gap-1.5">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className={value ? "" : "text-unknown italic"}>{value || "not in this log"}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div className="flex gap-2">
          <Button asChild variant="outline"><Link href={`${base}/report`}><Download />Download report</Link></Button>
          <Delete flight={flight} />
        </div>
      </div>

      <div className="panel sticky top-0 z-30 border-b">
        {source.simulated && (
          <p className="flex items-center gap-2 bg-[#fbb315] px-4 py-1.5 font-bold text-[#201500]">
            <FlaskConical className="size-4 shrink-0" aria-hidden />Simulated flight. No real aircraft produced this data.
          </p>
        )}
        <FlightStrip />
      </div>

      <div className="flex flex-1 flex-col md:flex-row">
        <div className="panel shrink-0 border-b md:border-r md:border-b-0">
          <nav
            aria-label="Flight sections"
            className={cn("grid grid-cols-2 md:sticky md:top-(--strip) md:block md:max-h-[calc(100dvh-var(--strip))] md:overflow-y-auto md:p-2", collapsed ? "md:w-14" : "md:w-46")}
          >
            <button
              type="button" aria-expanded={menu} onClick={() => setMenu(!menu)}
              className="col-span-2 flex h-11 items-center gap-2.5 px-4 font-bold -outline-offset-2 hover:bg-raised md:hidden"
            >
              <Menu className="size-4 shrink-0" aria-hidden />Section: {current?.[1]}
            </button>
            {GROUPS.map(([title, sections]) => (
              <div key={title} className="contents">
                <h2 className={cn("col-span-2 px-3 pt-2 pb-0.5 text-xs font-normal text-muted-foreground md:block", !menu && "max-md:hidden", collapsed && "md:sr-only")}>{title}</h2>
                {sections.map(([path, label, Icon, , categories]) => {
                  const active = pathname === base + path;
                  const problem = mark(path, categories);
                  const Mark = problem && STATUS[problem].icon;
                  return (
                    <Link
                      key={path} href={base + path} aria-current={active ? "page" : undefined} title={collapsed ? label : undefined} onClick={() => setMenu(false)}
                      className={cn(
                        "relative h-11 items-center gap-2.5 border-l-4 border-transparent px-3 -outline-offset-2 hover:bg-raised md:flex md:h-8 md:rounded-sm md:border-l-0",
                        menu ? "flex" : "hidden",
                        active && "border-primary bg-raised font-bold text-primary",
                      )}
                    >
                      <Icon className="size-4 shrink-0" aria-hidden />
                      <span className={collapsed ? "md:sr-only" : ""}>{label}</span>
                      {Mark && (
                        <span className={cn("ml-auto", STATUS[problem].color, collapsed && "md:absolute md:top-0.5 md:right-0.5")}>
                          <Mark className={cn("size-4", collapsed && "md:size-3")} aria-hidden /><span className="sr-only">has a {problem} result</span>
                        </span>
                      )}
                    </Link>
                  );
                })}
              </div>
            ))}
            <button
              type="button" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}
              className="mt-3 hidden h-9 w-full items-center gap-2.5 rounded-sm px-3 text-muted-foreground -outline-offset-2 hover:bg-raised md:flex"
            >
              {collapsed ? <PanelLeftOpen className="size-4 shrink-0" aria-hidden /> : <PanelLeftClose className="size-4 shrink-0" aria-hidden />}
              <span className={collapsed ? "sr-only" : ""}>{collapsed ? "Expand menu" : "Collapse menu"}</span>
            </button>
          </nav>
        </div>
        <div className="grid min-w-0 flex-1 grid-cols-1 content-start gap-8 p-4 lg:p-6">
          {current?.[3] && (
            <div className="grid gap-1">
              <h1 className="text-3xl">{current[1]}</h1>
              <p className="max-w-prose text-base text-muted-foreground">{current[3]}</p>
            </div>
          )}
          {children}
        </div>
      </div>
    </div>
  );
}
