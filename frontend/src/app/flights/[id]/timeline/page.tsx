"use client";

import { useState } from "react";
import { CircleDot, CircleDotDashed } from "lucide-react";
import { STATUS, StatusLabel } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { Button } from "@/components/ui/button";
import { lastAt, STATUS_ORDER } from "@/lib/flight";
import { useAnalysis, useTime } from "@/lib/store";
import { cn } from "@/lib/utils";

const KINDS = {
  mode: "Mode changes", arming: "Arming", error: "Errors", failsafe: "Failsafes",
  message: "Messages", event: "Events", gps: "GPS", crash: "Crash detection", detected: "Detected by a rule",
};
const selectClass = "h-9 w-full rounded-sm border border-control bg-card px-2";

export default function TimelinePage() {
  const { events } = useAnalysis().analysis;
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [origin, setOrigin] = useState("");
  const shown = events.filter((e) =>
    (!status || e.status === status) && (!kind || e.kind === kind) && (!origin || e.confirmed === (origin === "recorded")));
  const current = useTime((s) => (s.cursor === null ? -1 : lastAt(shown.map((e) => e.t), s.cursor + 1e-6)));

  return (
    <div className="grid gap-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="grid gap-1">Severity
          <select className={selectClass} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All</option>
            {STATUS_ORDER.filter((s) => events.some((e) => e.status === s)).map((s) => <option key={s} value={s}>{STATUS[s].label}</option>)}
          </select>
        </label>
        <label className="grid gap-1">Kind
          <select className={selectClass} value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All</option>
            {Object.entries(KINDS).filter(([k]) => events.some((e) => e.kind === k)).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>
        <label className="grid gap-1">Origin
          <select className={selectClass} value={origin} onChange={(e) => setOrigin(e.target.value)}>
            <option value="">All</option>
            <option value="recorded">Recorded by the autopilot</option>
            <option value="inferred">Inferred by a rule</option>
          </select>
        </label>
      </div>
      <p className="text-muted-foreground" role="status">
        {shown.length} of {events.length} events. Recorded events were written by the autopilot. Inferred events were worked out from the data by a rule and may be wrong.
      </p>
      {events.length > 0 && shown.length === 0 && (
        <Button variant="outline" className="justify-self-start" onClick={() => { setStatus(""); setKind(""); setOrigin(""); }}>Clear filters</Button>
      )}
      <ol className="grid">
        {shown.map((e, i) => (
          <li
            key={i} aria-current={i === current ? "time" : undefined}
            className={cn(
              "grid gap-x-4 gap-y-0.5 border border-b-0 bg-card p-3 last:border-b sm:grid-cols-[5.5rem_9rem_1fr_7rem]",
              !e.confirmed && "bg-transparent [border-left-style:dashed] border-l-4 border-l-control",
              i === current && "bg-raised",
            )}
          >
            <span><TimeButton t={e.t} /></span>
            <StatusLabel status={e.status} className="self-start" />
            <span className="min-w-0 break-words">
              <b>{e.title}</b>
              {e.detail && <span className="block">{e.detail}</span>}
              <span className="block text-xs text-muted-foreground">{KINDS[e.kind]}{e.source && `, source: ${e.source}`}</span>
            </span>
            <span className={cn("inline-flex items-center gap-1.5 self-start text-xs", !e.confirmed && "italic")}>
              {e.confirmed ? <><CircleDot className="size-3.5" aria-hidden />Recorded</> : <><CircleDotDashed className="size-3.5" aria-hidden />Inferred</>}
            </span>
          </li>
        ))}
      </ol>
      {events.length === 0 && <p>No events were found in this log.</p>}
    </div>
  );
}
