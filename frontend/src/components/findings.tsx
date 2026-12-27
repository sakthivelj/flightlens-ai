"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { Section, STATUS, StatusLabel } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { bySeverity, fmtT, fmtValue } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";
import type { Finding, Status } from "@/lib/types";
import { cn } from "@/lib/utils";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Results that need attention first. What passed and what could not be checked stay apart, because they mean different things. */
export function Findings({ items, title = "Checks", details = true }: { items: Finding[]; title?: string; details?: boolean }) {
  const [view, setView] = useState("simple");
  const of = (...status: Status[]) => items.filter((f) => status.includes(f.status)).toSorted(bySeverity);
  const rows = (list: Finding[]) => list.map((f, i) => <FindingRow key={`${f.rule_id}-${i}`} finding={f} engineering={view === "engineering"} open={details && (f.status === "critical" || f.status === "warning")} />);
  const [passed, unknown, unsupported] = [of("normal"), of("insufficient_data"), of("unsupported")];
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
        {rows(of("critical", "warning", "information"))}
        <Group status="normal" text={`${plural(passed.length, "check", "checks")} found nothing unusual`} open={items.length < 7}>{rows(passed)}</Group>
        <Group status="insufficient_data" text={`${plural(unknown.length, "check", "checks")} could not be made, because the log lacks the data. This is not a pass`} open={items.length < 7}>{rows(unknown)}</Group>
        <Group status="unsupported" text={`${plural(unsupported.length, "check has", "checks have")} no verified limit for this vehicle, so nothing was judged. This is not a pass`}>{rows(unsupported)}</Group>
      </div>
    </Section>
  );
}

function Group({ status, text, open, children }: { status: Status; text: string; open?: boolean; children: React.ReactNode[] }) {
  const { icon: Icon, color } = STATUS[status];
  return children.length > 0 && (
    <details className="group/more" open={open}>
      <summary className="flex list-none items-start gap-2 rounded-sm border border-transparent bg-raised px-3 py-2.5 font-bold [&::-webkit-details-marker]:hidden">
        <ChevronRight className="mt-0.5 size-4 shrink-0 text-muted-foreground group-open/more:rotate-90" aria-hidden />
        <Icon className={cn("mt-0.5 size-4 shrink-0", color)} aria-hidden />
        <span>{text}.</span>
      </summary>
      <div className="mt-2 grid gap-2">{children}</div>
    </details>
  );
}

/** The row itself says what was found. Opening it shows the evidence and what to inspect. */
function FindingRow({ finding: f, engineering, open }: { finding: Finding; engineering: boolean; open: boolean }) {
  const { id, analysis } = useAnalysis();
  const router = useRouter();
  const noData = f.status === "insufficient_data" || f.status === "unsupported";
  const chart = analysis.charts.find((c) => c.id === f.chart);
  const chartHref = `/flights/${id}/charts#${chart?.id}`;
  const showChart = chart ? () => router.push(chartHref) : undefined;

  return (
    <details
      open={open}
      className={cn("group rounded-sm border bg-card", noData && "border-dashed border-control bg-transparent")}
    >
      <summary className="grid list-none grid-cols-[auto_1fr] gap-x-2 p-3 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="mt-0.5 size-4 text-muted-foreground group-open:rotate-90" aria-hidden />
        <span className="flex flex-wrap items-center gap-x-3">
          <StatusLabel status={f.status} className="sm:w-36" />
          <span className="font-bold">{f.name}</span>
        </span>
        <span className="col-start-2 mt-1 max-w-prose">{engineering ? f.technical : f.simple}</span>
      </summary>
      <div className="grid gap-4 px-3 pb-4 sm:pl-9">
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
        {e.source && <span className="min-w-0 wrap-anywhere text-muted-foreground">({e.source})</span>}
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
