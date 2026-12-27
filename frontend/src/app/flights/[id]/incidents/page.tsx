"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ChartLine, Rotate3d } from "lucide-react";
import { ChartPanel } from "@/components/charts";
import { Detail, Evidence, List } from "@/components/findings";
import { OLD_ANALYSIS, Origin } from "@/components/origin";
import { Alert, STATUS, StatusLabel } from "@/components/status";
import { TimeButton } from "@/components/time-button";
import { Button } from "@/components/ui/button";
import { bySeverity, clampRange, fmtT } from "@/lib/flight";
import { useAnalysis, useTime } from "@/lib/store";
import type { Incident } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function IncidentsPage() {
  const { analysis: { incidents }, old } = useAnalysis();
  const [hash, setHash] = useState("");
  useEffect(() => {
    const read = () => setHash(decodeURIComponent(location.hash.slice(1)));
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  if (old) return <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>;
  if (!incidents.length) return <p>No incident was detected. This does not prove that nothing happened.</p>;
  const shown = incidents.find((i) => i.id === hash) ?? incidents.toSorted(bySeverity)[0];

  return (
    <div className="grid items-start gap-6 xl:grid-cols-[20rem_1fr]">
      <section className="grid gap-2">
        <h2 className="text-lg">Incidents ({incidents.length})</h2>
        <ol className="max-h-80 divide-y overflow-y-auto rounded-sm border bg-card xl:max-h-[70vh]">
          {incidents.map((i) => {
            const { icon: Icon, color, label } = STATUS[i.status];
            return (
              <li key={i.id}>
                <a
                  href={`#${encodeURIComponent(i.id)}`} aria-current={i === shown ? "true" : undefined}
                  onClick={(e) => { // no navigation, so the page does not jump
                    e.preventDefault();
                    history.replaceState(null, "", e.currentTarget.href);
                    setHash(i.id);
                  }}
                  className={cn("flex items-baseline gap-2.5 border-l-4 border-l-transparent px-3 py-2 -outline-offset-2 hover:bg-raised", i === shown && "border-l-primary bg-raised font-bold")}
                >
                  <Icon className={cn("size-4 shrink-0 self-center", color)} aria-label={label} />
                  <span className="tabular-nums">{fmtT(i.t)}</span>
                  <span className="min-w-0 break-words">{i.title}</span>
                </a>
              </li>
            );
          })}
        </ol>
      </section>
      <Investigation key={shown.id} incident={shown} />
    </div>
  );
}

function Investigation({ incident: i }: { incident: Incident }) {
  const { id, analysis } = useAnalysis();
  const router = useRouter();
  const charts = i.charts.flatMap((c) => analysis.charts.find((s) => s.id === c && s.kind === "time") ?? []);
  const replay = () => {
    useTime.getState().jump(Math.max(0, i.t - 10));
    useTime.setState({ playing: !matchMedia("(prefers-reduced-motion: reduce)").matches });
    router.push(`/flights/${id}/replay`);
  };
  const showCharts = () => {
    useTime.setState({ cursor: i.t, range: clampRange(i.window, analysis.duration_s) });
    router.push(`/flights/${id}/charts${charts[0] ? `#${charts[0].id}` : ""}`);
  };

  return (
    <article className="grid min-w-0 gap-6">
      <header className="grid gap-2">
        <h2 className="text-xl">{i.title}</h2>
        <p className="flex flex-wrap items-center gap-x-5 gap-y-1">
          <StatusLabel status={i.status} />
          <Origin confirmed={i.confirmed} />
          <span>Confidence that it happened: <b>{i.confidence}</b></span>
          <span className="flex gap-1.5"><TimeButton t={i.t} />{i.t_end > i.t && <>to {fmtT(i.t_end)}</>}</span>
        </p>
        <p className="max-w-prose">{i.summary}</p>
        <p className="max-w-prose text-muted-foreground">
          {i.confirmed ? "The autopilot recorded this incident." : "A rule inferred this incident from the data. It may be wrong."}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button onClick={replay}><Rotate3d />Replay from 10 s before</Button>
          <Button variant="outline" onClick={showCharts}><ChartLine />Show charts</Button>
        </div>
      </header>

      {i.evidence.length > 0 && <Detail title="Evidence"><Evidence items={i.evidence} /></Detail>}

      <Detail title="What happened before">
        {i.before.length === 0 ? <p>Nothing notable was found in the {Math.round(i.t - i.window[0])} s before it.</p> : (
          <ol className="divide-y rounded-sm border bg-card">
            {i.before.map((b, k) => (
              <li key={k} className="grid gap-x-4 gap-y-0.5 px-3 py-2 sm:grid-cols-[5rem_6.5rem_1fr_6rem]">
                <TimeButton t={b.t} />
                <span className="text-muted-foreground tabular-nums">{b.t <= i.t ? `${(i.t - b.t).toFixed(1)} s before` : `${(b.t - i.t).toFixed(1)} s after`}</span>
                <span className="min-w-0 break-words">{b.text}{b.source && <span className="text-muted-foreground"> ({b.source})</span>}</span>
                <Origin confirmed={b.confirmed} className="text-xs" />
              </li>
            ))}
          </ol>
        )}
      </Detail>

      {charts.length > 0 && (
        <Detail title={`Data from ${fmtT(i.window[0])} to ${fmtT(i.window[1])}`}>
          <div className="grid gap-3 2xl:grid-cols-2">{charts.map((spec) => <ChartPanel key={spec.id} spec={spec} window={i.window} />)}</div>
        </Detail>
      )}

      <Detail title="Possible contributing factors">
        <p className="max-w-prose text-muted-foreground">These are possibilities to check. None of them is proven to be the cause.</p>
        {i.factors.length === 0 ? <p>The data does not point to a possible factor.</p> : (
          <ul className="divide-y rounded-sm border border-dashed border-control">
            {i.factors.map((f, k) => (
              <li key={k} className="grid gap-1.5 p-3">
                <p><b>Possible: </b>{f.text} <span className="text-muted-foreground">(confidence: {f.confidence})</span></p>
                <Evidence items={f.evidence} />
              </li>
            ))}
          </ul>
        )}
      </Detail>
      {i.alternatives.length > 0 && <Detail title="Other explanations that fit the same data"><List items={i.alternatives} /></Detail>}
      {i.missing.length > 0 && <Detail title="Missing evidence"><List items={i.missing} /></Detail>}
      {i.inspection.length > 0 && <Detail title="What to inspect"><List items={i.inspection} /></Detail>}
    </article>
  );
}
