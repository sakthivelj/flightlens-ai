"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { CircleCheck, CircleDashed, CircleX, Rotate3d, SearchAlert } from "lucide-react";
import { Findings } from "@/components/findings";
import { OLD_ANALYSIS, Origin } from "@/components/origin";
import { Alert, Metrics, Section, STATUS, StatusLabel } from "@/components/status";
import { SystemBoard } from "@/components/system-board";
import { TimeButton } from "@/components/time-button";
import { Button } from "@/components/ui/button";
import { bySeverity, fmtValue } from "@/lib/flight";
import { useAnalysis, useTime } from "@/lib/store";
import { headline, leadIncident, stateOf, SYSTEMS } from "@/lib/systems";

const link = "text-primary underline underline-offset-4";

const COVERAGE = {
  available: { label: "Available", icon: CircleCheck, color: "text-normal" },
  partial: { label: "Partial", icon: CircleDashed, color: "text-warning" },
  missing: { label: "Missing", icon: CircleX, color: "text-unknown" },
};

export default function OverviewPage() {
  const { id, analysis, old } = useAnalysis();
  const { source, overview, score, coverage, findings, limitations, incidents, engine_version, mission } = analysis;
  const router = useRouter();
  const base = `/flights/${id}`;
  const lead = leadIncident(incidents);
  const top = headline(analysis);
  const LeadIcon = STATUS[top.status].icon;
  const replay = (t: number) => {
    useTime.getState().jump(Math.max(0, t - 10));
    router.push(`${base}/replay`);
  };
  return (
    <>
      <div className="grid items-start gap-x-12 gap-y-6 xl:grid-cols-[1fr_auto]">
        <div className="grid gap-3">
          <h1 className="flex max-w-[32ch] gap-3 text-3xl text-balance sm:text-4xl">
            <LeadIcon className={`mt-1 size-8 shrink-0 ${STATUS[top.status].color}`} aria-label={STATUS[top.status].label} />
            <span>{top.text}</span>
          </h1>
          {lead ? <p className="max-w-prose text-base">{lead.summary}</p>
            : <p className="max-w-prose text-base">{old ? OLD_ANALYSIS : incidents.length
              ? `No critical incident or warning was detected. ${incidents.length} ${incidents.length === 1 ? "incident is" : "incidents are"} listed below for information.`
              : "No incident was detected. This does not prove that nothing happened."}</p>}
          {lead && (
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={() => replay(lead.t)}><Rotate3d />Replay from 10 s before</Button>
              <Button asChild variant="outline"><Link href={`${base}/incidents#${lead.id}`}><SearchAlert />Investigate</Link></Button>
              <Origin confirmed={lead.confirmed} />
            </div>
          )}
        </div>
        <dl className="grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1 rounded-sm border bg-card p-4 xl:min-w-72">
          <dt className="text-muted-foreground">Diagnostic score</dt>
          <dd className="text-right">{score.value === null ? <span className="text-unknown italic">Not scored</span> : <><b className="text-2xl">{fmtValue(score.value)}</b> of 100</>}</dd>
          <dt className="text-muted-foreground">Checks made</dt>
          <dd className="text-right"><b>{score.checks_evaluated}</b> of {score.checks_total}</dd>
          <dt className="text-muted-foreground">Data coverage</dt>
          <dd className="text-right"><b>{fmtValue(coverage.percent)}</b> %</dd>
        </dl>
      </div>

      <section className="grid gap-3">
        <h2 className="sr-only">State of each system</h2>
        <SystemBoard tiles={SYSTEMS.map(({ label, categories, path }) => ({ label, href: base + path, ...stateOf(findings, categories) }))} />
      </section>

      {source.warnings.length > 0 && (
        <Alert status="warning">
          <p className="font-bold">Notes about this log</p>
          <ul className="list-disc pl-5">{source.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
        </Alert>
      )}

      {incidents.length > (lead ? 1 : 0) && <WhatHappened />}

      <Findings items={findings} details={false} />

      <Section title="Flight summary"><Metrics items={overview} /></Section>

      {mission.items.length > 0 && (
        <p>
          The autopilot stored a mission with {mission.items.length} {mission.items.length === 1 ? "item" : "items"}{mission.flown.length || !mission.known ? "" : ", which was not flown in this log"}.{" "}
          <Link href={`${base}/mission`} className={link}>Open the mission</Link>
        </p>
      )}

      <div className="grid items-start gap-8 xl:grid-cols-2">
        <Section title="Diagnostic score">
          <div className="grid gap-3 rounded-sm border bg-card p-4">
            <p>
              {score.value === null
                ? <span className="text-2xl font-bold text-unknown">Not scored</span>
                : <><span className="text-4xl font-bold">{fmtValue(score.value)}</span> <span className="text-muted-foreground">out of 100</span></>}
            </p>
            <p>{score.checks_evaluated} of {score.checks_total} checks could be evaluated with this log.</p>
            <details>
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
            <p><b className="text-xl">{fmtValue(coverage.percent)} %</b> of the data these checks can use is in this log. Coverage is not part of the score.</p>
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

const SHOWN = 8;

/** The incidents as the story of the flight: in order of time, and only the most severe ones when there are many. */
function WhatHappened() {
  const { id, analysis: { incidents } } = useAnalysis();
  const page = `/flights/${id}/incidents`;
  const shown = incidents.toSorted(bySeverity).slice(0, SHOWN).sort((a, b) => a.t - b.t);
  return (
    <Section title="What happened, in order">
      <ol className="divide-y rounded-sm border bg-card">
        {shown.map((i) => (
          <li key={i.id} className="grid grid-cols-[5.5rem_1fr] items-center gap-x-4 gap-y-1 p-3 sm:grid-cols-[5.5rem_1fr_7.5rem_6rem]">
            <TimeButton t={i.t} />
            <Link href={`${page}#${i.id}`} className={`min-w-0 font-bold break-words ${link}`}>{i.title}</Link>
            <StatusLabel status={i.status} className="col-start-2 sm:col-start-auto" />
            <Origin confirmed={i.confirmed} className="col-start-2 text-xs sm:col-start-auto" />
          </li>
        ))}
      </ol>
      {incidents.length > SHOWN && <p>The {SHOWN} most severe are listed. <Link href={page} className={link}>Show all {incidents.length} incidents</Link></p>}
    </Section>
  );
}
