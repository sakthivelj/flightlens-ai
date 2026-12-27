"use client";

import Link from "next/link";
import { CircleCheck, CircleDashed, CircleX } from "lucide-react";
import { Findings } from "@/components/findings";
import { OLD_ANALYSIS, Origin } from "@/components/origin";
import { Alert, Metrics, Section, StatusLabel } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { bySeverity, fmtValue } from "@/lib/flight";
import { useAnalysis } from "@/lib/store";

const COVERAGE = {
  available: { label: "Available", icon: CircleCheck, color: "text-normal" },
  partial: { label: "Partial", icon: CircleDashed, color: "text-warning" },
  missing: { label: "Missing", icon: CircleX, color: "text-unknown" },
};

export default function OverviewPage() {
  const { source, overview, score, coverage, findings, limitations, incidents, engine_version } = useAnalysis().analysis;
  const count = (s: string) => findings.filter((f) => f.status === s).length;
  const [critical, warning] = [count("critical"), count("warning")];
  return (
    <>
      <p className="text-lg">
        <b>{critical} critical</b> and <b>{warning} {warning === 1 ? "warning" : "warnings"}</b>{incidents.length > 0 && <>, <b>{incidents.length} {incidents.length === 1 ? "incident" : "incidents"}</b></>}.
        {" "}Score {score.value === null ? "not available" : `${score.value} out of 100`}, data coverage {coverage.percent}%.
      </p>

      {source.warnings.length > 0 && (
        <Alert status="warning">
          <p className="font-bold">Problems reading this log</p>
          <ul className="list-disc pl-5">{source.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
        </Alert>
      )}

      <Incidents />

      <Findings items={findings} />

      <div className="grid items-start gap-8 xl:grid-cols-2">
        <Section title="Diagnostic score">
          <div className="grid gap-3 rounded-sm border bg-card p-4">
            <p>
              {score.value === null
                ? <span className="text-2xl font-bold text-unknown">Not scored</span>
                : <><span className="text-4xl font-bold">{fmtValue(score.value)}</span> <span className="text-muted-foreground">out of 100</span></>}
            </p>
            <p>{score.checks_evaluated} of {score.checks_total} checks could be evaluated with this log.</p>
            <details open>
              <summary className="font-bold text-primary">How it is calculated</summary>
              <div className="mt-2 grid gap-3">
                <p>{score.explanation}</p>
                {score.deductions.length > 0 ? (
                  <ul className="divide-y border-y">
                    {score.deductions.map((d, i) => (
                      <li key={i} className="flex flex-wrap items-baseline gap-x-3 py-1.5">
                        <StatusLabel status={d.status} />
                        <span className="flex-1">{d.name} <span className="text-muted-foreground">({d.rule_id})</span></span>
                        <span className="font-bold tabular-nums">−{fmtValue(Math.abs(d.points))}</span>
                      </li>
                    ))}
                  </ul>
                ) : <p>No points were deducted by the checks that ran.</p>}
              </div>
            </details>
            <p className="border-t pt-3 text-muted-foreground">{score.disclaimer}</p>
          </div>
        </Section>

        <Section title="Data coverage">
          <div className="grid gap-3 rounded-sm border bg-card p-4">
            <p><b className="text-xl">{fmtValue(coverage.percent)}%</b> of the data these checks can use is in this log. Coverage is not part of the score.</p>
            <ul className="divide-y border-t">
              {coverage.items.map((c) => {
                const { label, icon: Icon, color } = COVERAGE[c.status];
                return (
                  <li key={c.key} className="grid gap-x-3 py-1.5 sm:grid-cols-[7rem_1fr]">
                    <span className={`flex items-center gap-1.5 font-bold ${color}`}><Icon className="size-4" aria-hidden />{label}</span>
                    <span>{c.label}{c.detail && <span className="text-muted-foreground">: {c.detail}</span>}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        </Section>
      </div>

      <Section title="Flight summary"><Metrics items={overview} /></Section>

      {limitations.length > 0 && (
        <Section title="Limits of this analysis">
          <ul className="grid max-w-prose list-disc gap-1 pl-5">{limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </Section>
      )}

      <Section title="About this log">
        <dl className="grid gap-x-4 gap-y-1.5 rounded-sm border bg-card p-4 sm:grid-cols-[10rem_1fr]">
          {[
            ["Format", source.format],
            ["Board", source.board],
            ["Firmware hash", source.firmware_hash],
            ["Analysis engine", engine_version],
            ...source.sensors.map((s) => [s.name, s.detail]),
          ].map(([label, value], i) => (
            <div key={i} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="break-words">{value || <span className="text-unknown italic">not in this log</span>}</dd>
            </div>
          ))}
        </dl>
        <details>
          <summary className="font-bold text-primary">Message counts</summary>
          <ul className="mt-2 columns-2 sm:columns-4 lg:columns-6">
            {Object.entries(source.message_counts).sort().map(([name, n]) => (
              <li key={name} className="flex justify-between gap-2 pr-4"><span>{name}</span><span className="tabular-nums">{n.toLocaleString("en-US")}</span></li>
            ))}
          </ul>
        </details>
      </Section>
    </>
  );
}

/** The most severe incidents. The full investigation has its own page. */
function Incidents() {
  const { id, analysis: { incidents }, old } = useAnalysis();
  const page = `/flights/${id}/incidents`;
  const link = "text-primary underline underline-offset-4";
  return (
    <Section title={incidents.length ? `Incidents (${incidents.length})` : "Incidents"}>
      {incidents.length === 0 ? <p>{old ? OLD_ANALYSIS : "No incident was detected. This does not prove that nothing happened."}</p> : (
        <ul className="divide-y rounded-sm border bg-card">
          {incidents.toSorted(bySeverity).slice(0, 3).map((i) => (
            <li key={i.id} className="flex flex-wrap items-baseline gap-x-4 gap-y-1 p-3">
              <StatusLabel status={i.status} className="sm:w-28" />
              <TimeButton t={i.t} />
              <Link href={`${page}#${i.id}`} className={`min-w-0 font-bold break-words ${link}`}>{i.title}</Link>
              <Origin confirmed={i.confirmed} className="text-xs" />
            </li>
          ))}
        </ul>
      )}
      {incidents.length > 3 && <p><Link href={page} className={link}>Show all {incidents.length} incidents</Link></p>}
    </Section>
  );
}
