"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { Section, StatusLabel } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { bySeverity, fmtT, fmtValue } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";
import type { Finding } from "@/lib/types";
import { cn } from "@/lib/utils";

export function Findings({ items, title = "Findings" }: { items: Finding[]; title?: string }) {
  const [view, setView] = useState("simple");
  // Checks without a verified limit for this vehicle say nothing about the flight, so they share one closed row.
  const other = items.filter((f) => f.status === "unsupported");
  const rows = (list: Finding[]) => list.toSorted(bySeverity).map((f, i) => <FindingRow key={`${f.rule_id}-${i}`} finding={f} engineering={view === "engineering"} />);
  return (
    <Section
      title={title}
      aside={
        <ToggleGroup type="single" value={view} onValueChange={(v) => v && setView(v)} aria-label="Level of detail">
          <ToggleGroupItem value="simple">Simple</ToggleGroupItem>
          <ToggleGroupItem value="engineering">Engineering</ToggleGroupItem>
        </ToggleGroup>
      }
    >
      {items.length === 0 && <p className="text-muted-foreground">No checks apply to this section.</p>}
      <div className="grid gap-2">
        {rows(items.filter((f) => f.status !== "unsupported"))}
        {other.length > 0 && (
          <details className="group/other">
            <summary className="flex list-none items-start gap-2 py-3 [&::-webkit-details-marker]:hidden">
              <ChevronRight className="mt-0.5 size-4 shrink-0 text-muted-foreground group-open/other:rotate-90" aria-hidden />
              <span>{other.length} {other.length === 1 ? "check was" : "checks were"} not made, because {other.length === 1 ? "it has" : "they have"} no verified limit for this vehicle. This is not a pass.</span>
            </summary>
            <div className="grid gap-2">{rows(other)}</div>
          </details>
        )}
      </div>
    </Section>
  );
}

function FindingRow({ finding: f, engineering }: { finding: Finding; engineering: boolean }) {
  const { id, analysis } = useAnalysis();
  const router = useRouter();
  const noData = f.status === "insufficient_data" || f.status === "unsupported";
  const chart = analysis.charts.find((c) => c.id === f.chart);
  const chartHref = `/flights/${id}/charts#${chart?.id}`;
  const showChart = chart ? () => router.push(chartHref) : undefined;

  return (
    <details
      open={f.status === "critical" || f.status === "warning"}
      className={cn("group rounded-sm border bg-card", noData && "border-dashed border-control bg-transparent")}
    >
      <summary className="grid list-none grid-cols-[auto_1fr] gap-x-2 p-3 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="mt-0.5 size-4 text-muted-foreground group-open:rotate-90" aria-hidden />
        <span className="flex flex-wrap items-center gap-x-3">
          <StatusLabel status={f.status} className="sm:w-36" />
          <span className="font-bold">{f.name}</span>
          {noData && <span className="text-muted-foreground">Not checked. This is not a pass.</span>}
        </span>
      </summary>
      <div className="grid gap-4 px-3 pb-4 sm:pl-9">
        <p className="max-w-prose">{engineering ? f.technical : f.simple}</p>

        {f.evidence.length > 0 && (
          <Detail title="Evidence">
            <Evidence items={f.evidence} onJump={showChart} />
          </Detail>
        )}
        {f.missing.length > 0 && <Detail title="Missing from this log"><List items={f.missing} /></Detail>}
        {f.inspection.length > 0 && <Detail title="What to inspect"><List items={f.inspection} /></Detail>}
        {engineering && f.thresholds.length > 0 && (
          <Detail title="Thresholds">
            <ul className="grid gap-1.5">
              {f.thresholds.map((t, i) => (
                <li key={i}>
                  {t.label}: <b>{fmtValue(t.value)} {t.unit}</b>, from{" "}
                  {t.url ? <a href={t.url} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-4">{t.source}</a> : t.source}
                </li>
              ))}
            </ul>
          </Detail>
        )}
        {engineering && f.intervals.length > 0 && (
          <Detail title="Time intervals">
            <ul className="flex flex-wrap gap-x-5 gap-y-1">
              {f.intervals.map(([a, b], i) => (
                <li key={i} className="flex gap-1.5"><TimeButton t={a} onJump={showChart} /> to {fmtT(b)}</li>
              ))}
            </ul>
          </Detail>
        )}
        <p className="flex flex-wrap gap-x-5 gap-y-1 text-muted-foreground">
          {f.confidence && <span>Confidence: {f.confidence}</span>}
          {engineering && <span>Rule {f.rule_id}, version {f.rule_version}</span>}
          {chart && <Link href={chartHref} className="text-primary underline underline-offset-4">Show chart: {chart.title}</Link>}
        </p>
      </div>
    </details>
  );
}

export const Evidence = ({ items, onJump }: { items: Finding["evidence"]; onJump?: () => void }) => (
  <ul className="grid gap-1.5">
    {items.map((e, i) => (
      <li key={i} className="flex flex-wrap gap-x-2.5">
        {e.t !== null && <TimeButton t={e.t} onJump={onJump} />}
        <span className="min-w-0 break-words">{e.text}</span>
        {e.source && <span className="text-muted-foreground">({e.source})</span>}
      </li>
    ))}
  </ul>
);
export const Detail = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div className="grid gap-1"><h3>{title}</h3>{children}</div>
);
export const List = ({ items }: { items: string[] }) => (
  <ul className="grid list-disc gap-1 pl-5">{items.map((s, i) => <li key={i}>{s}</li>)}</ul>
);
