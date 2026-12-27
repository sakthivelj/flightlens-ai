"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { X } from "lucide-react";
import { CompareCharts, Swatch } from "@/components/compare-charts";
import { Alert, Section, StatusLabel } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError, useFlight } from "@/lib/api";
import { cautions, change, GROUPS, metricRows, parameterChanges, parseIds, warningRows, type Compared, type Row } from "@/lib/compare";
import { fmtValue } from "@/lib/flight";
import { complete, useHistory } from "@/lib/store";
import type { Flight } from "@/lib/types";

export default function ComparePage() {
  return <Suspense fallback={<p role="status" className="p-8">Opening the comparison.</p>}><Compare /></Suspense>;
}

function Compare() {
  const search = useSearchParams();
  const router = useRouter();
  const ids = useMemo(() => parseIds(search.get("ids")), [search]);
  const reference = Math.max(0, ids.indexOf(search.get("ref") ?? ""));
  const [loaded, setLoaded] = useState<Record<string, Flight>>({});
  const onLoad = useCallback((f: Flight) => setLoaded((all) => ({ ...all, [f.id]: f })), []);
  useEffect(() => { document.title = "Compare flights | FlightLens AI"; }, []);

  const go = (next: string[], ref: string) => router.replace(`/compare?ids=${next.join(",")}${ref !== next[0] ? `&ref=${ref}` : ""}`, { scroll: false });
  const flights = useMemo(
    () => ids.flatMap((id): Compared[] => (loaded[id]?.analysis ? [{ id, filename: loaded[id].filename, analysis: complete(loaded[id].analysis!) }] : [])),
    [ids, loaded],
  );
  const ready = ids.length > 1 && flights.length === ids.length;

  return (
    <div className="mx-auto grid w-full max-w-7xl gap-8 px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl">Compare flights</h1>
        <Button asChild variant="outline"><Link href="/flights">Choose other flights</Link></Button>
      </div>
      {ids.length < 2 && <Alert status="information">A comparison needs at least two flights. Tick them in the list of flights.</Alert>}
      {!ready && ids.length > 1 && (
        <ul className="grid gap-2">{ids.map((id) => <Loader key={id} id={id} onLoad={onLoad} onRemove={() => go(ids.filter((x) => x !== id), ids[reference])} />)}</ul>
      )}
      {ready && (
        <Comparison
          flights={flights} reference={reference} onReference={(id) => go(ids, id)}
          onRemove={(id) => { const next = ids.filter((x) => x !== id); go(next, id === ids[reference] ? next[0] : ids[reference]); }}
        />
      )}
    </div>
  );
}

/** Loads one flight, and waits for its analysis when needed. */
function Loader({ id, onLoad, onRemove }: { id: string; onLoad: (f: Flight) => void; onRemove: () => void }) {
  const { flight, error } = useFlight(id);
  const { save, markGone } = useHistory();
  const name = useHistory((s) => s.flights.find((f) => f.id === id)?.filename) ?? flight?.filename ?? "Flight";
  const gone = error instanceof ApiError && error.status === 404;
  const failed = flight?.status === "failed";
  useEffect(() => {
    if (!flight?.analysis) return;
    save(flight);
    onLoad(flight);
  }, [flight, save, onLoad]);
  useEffect(() => { if (gone) markGone(id); }, [gone, id, markGone]);
  return (
    <li className="flex flex-wrap items-center gap-3 rounded-sm border bg-card p-3">
      <p role="status" className="min-w-0 flex-1 basis-60 break-words">
        <b className="break-all">{name}</b>: {gone || (error && !flight) ? error!.message : failed ? flight.error ?? "The analysis failed." : flight?.analysis ? "ready" : flight ? "is being analysed" : "loading"}
      </p>
      {(gone || failed) && <Button variant="outline" onClick={onRemove}>Leave it out</Button>}
    </li>
  );
}

const date = (iso: string | null) => iso && `${new Date(iso).toLocaleString(undefined, { timeZone: "UTC", dateStyle: "medium", timeStyle: "short" })} UTC`;
const heading = "sticky left-0 z-10 w-36 border-r bg-card px-3 py-2 text-left align-top font-normal break-words sm:w-64";
const cell = "px-3 py-2 align-top break-words";
/** Fixed columns, so that a flight stays in the same place in every table. */
const Table = ({ label, flights, children }: { label: string; flights: number; children: React.ReactNode }) => (
  <div className="overflow-x-auto rounded-sm border bg-card" tabIndex={0} role="region" aria-label={label}>
    <table className="w-full table-fixed text-left tabular-nums" style={{ minWidth: `${9 + flights * 10.5}rem` }}>{children}</table>
  </div>
);

function Comparison({ flights, reference, onReference, onRemove }: {
  flights: Compared[]; reference: number; onReference: (id: string) => void; onRemove: (id: string) => void;
}) {
  const notes = useMemo(() => cautions(flights), [flights]);
  const checks = useMemo(() => warningRows(flights), [flights]);
  const facts: [string, (string | null | undefined)[]][] = [
    ["Date", flights.map((f) => date(f.analysis.source.started_at))],
    ["Vehicle", flights.map(({ analysis: { source: s } }) => [s.vehicle_type, s.frame].filter(Boolean).join(", "))],
    ["Firmware", flights.map(({ analysis: { source: s } }) => [s.firmware, s.firmware_version, s.firmware_hash && `(${s.firmware_hash})`].filter(Boolean).join(" "))],
    ["Flight controller", flights.map((f) => f.analysis.source.board)],
    ["Log format", flights.map((f) => f.analysis.source.format)],
    ["Diagnostic score", flights.map(({ analysis: { score: s } }) => (s.value === null ? null : `${s.value} of 100, from ${s.checks_evaluated} of ${s.checks_total} checks`))],
    ["Data coverage", flights.map((f) => `${f.analysis.coverage.percent} %`)],
  ];
  const header = (
    <thead>
      <tr className="border-b">
        <td className={heading} />
        {flights.map((f, i) => <th key={f.id} scope="col" className={cell}><span className="flex items-center gap-2"><Swatch slot={i} /><span className="break-all">{f.filename}</span></span></th>)}
      </tr>
    </thead>
  );

  return (
    <>
      {notes.length > 0 && (
        <Alert status="warning">
          <p className="font-bold">Before you compare</p>
          <ul className="list-disc pl-5">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </Alert>
      )}
      <Section title="Flights">
        <Table label="The flights" flights={flights.length}>
          <thead>
            <tr className="border-b align-top">
              <td className={heading}>Differences are measured from the reference flight.</td>
              {flights.map((f, i) => (
                <th key={f.id} scope="col" className={cell}>
                  <span className="flex items-center gap-2"><Swatch slot={i} /><Link href={`/flights/${f.id}`} className="break-all text-primary underline underline-offset-4">{f.filename}</Link></span>
                  <span className="mt-2 flex flex-wrap items-center gap-2 font-normal">
                    <label className="flex items-center gap-1.5"><input type="radio" name="reference" className="size-4 accent-primary" checked={i === reference} onChange={() => onReference(f.id)} />Reference</label>
                    {flights.length > 2 && <Button variant="ghost" size="icon" aria-label={`Leave out ${f.filename}`} title="Leave out" onClick={() => onRemove(f.id)}><X /></Button>}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {facts.map(([label, values]) => (
              <tr key={label} className="border-b last:border-0">
                <th scope="row" className={heading}>{label}</th>
                {values.map((v, i) => (
                  <td key={flights[i].id} className={cell}>
                    {v || <span className="text-unknown italic">Not in this log</span>}
                    {label === "Firmware" && v && values[reference] && v !== values[reference] && <span className="block text-xs text-muted-foreground">Not the same as the reference</span>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </Table>
      </Section>

      <Section title="Figures">
        <p className="max-w-prose">
          These figures cover the flight only, not the time on the ground. A difference can come from wind, load, route, temperature or piloting.
          It does not prove wear or a fault.
        </p>
        {GROUPS.map(([group, title]) => {
          const { rows, missing } = metricRows(flights, group);
          if (!rows.length && !missing.length) return null;
          return (
            <div key={group} className="grid gap-2">
              <h3>{title}</h3>
              {rows.length > 0 && (
                <Table label={title} flights={flights.length}>
                  {header}
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.key} className="border-b last:border-0">
                        <th scope="row" className={heading}>{row.label}{row.unit && <span className="text-muted-foreground"> ({row.unit})</span>}</th>
                        {flights.map((f, i) => <td key={f.id} className={cell}><Value row={row} index={i} reference={reference} why={f.analysis.performance?.missing} /></td>)}
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
              {missing.length > 0 && <p className="text-unknown italic">Not available for any of these flights: {missing.join(", ")}.</p>}
            </div>
          );
        })}
      </Section>

      <Section title="Checks with a warning">
        {checks.length === 0 ? <p>No check gave a warning in any of these flights. Checks without enough data are listed on each flight&apos;s own page.</p> : (
          <Table label="Checks with a warning" flights={flights.length}>
            {header}
            <tbody>
              {checks.map((r) => (
                <tr key={r.rule_id} className="border-b last:border-0">
                  <th scope="row" className={heading}>{r.name}</th>
                  {r.statuses.map((s, i) => <td key={flights[i].id} className={cell}>{s ? <StatusLabel status={s} /> : <span className="text-unknown italic">Not part of that analysis</span>}</td>)}
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Graphs"><CompareCharts flights={flights} /></Section>
      <Section title="Parameter changes"><Parameters flights={flights} header={header} /></Section>
    </>
  );
}

function Value({ row, index, reference, why }: { row: Row; index: number; reference: number; why?: string }) {
  const m = row.cells[index];
  if (!m || m.value === null)
    return (
      <span className="text-unknown">
        <span className="italic">Not available</span>
        <span className="block text-xs">{m?.note || why || "Not measured for this vehicle or log."}</span>
      </span>
    );
  const diff = index === reference ? null : change(m, row.cells[reference]);
  const percent = (p: number) => p.toFixed(p < -99 && p > -100 ? 1 : 0); // do not round a small rest to -100 %
  const signed = (v: number) => `${v > 0 ? "+" : ""}${fmtValue(v)}`;
  return (
    <span title={[m.note, m.source && `Source: ${m.source}`].filter(Boolean).join(" ")}>
      <b>{fmtValue(m.value)}</b>{m.unit !== row.unit && m.unit && ` ${m.unit}`}
      {diff && <span className="ml-2 whitespace-nowrap text-muted-foreground">{diff.by === 0 ? "same" : signed(diff.by)}{diff.by !== 0 && diff.percent !== null && ` (${diff.percent > 0 ? "+" : ""}${percent(diff.percent)} %)`}</span>}
      {m.label !== row.label && <span className="block text-xs text-muted-foreground">{m.label}</span>}
    </span>
  );
}

const PAGE = 200;

function Parameters({ flights, header }: { flights: Compared[]; header: React.ReactNode }) {
  const { changes, listed, comparable } = useMemo(() => parameterChanges(flights), [flights]);
  const [query, setQuery] = useState("");
  const [counters, setCounters] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const unlisted = flights.filter((_, i) => !listed[i]).map((f) => f.filename);
  if (!comparable)
    return (
      <Alert status="insufficient_data">
        {listed.filter(Boolean).length < 2 ? "At least two of these logs must contain a parameter list." : "These logs come from different autopilot firmware, where the same parameter name can mean something else."}
      </Alert>
    );
  const hidden = changes.filter((c) => c.counter).length;
  const found = changes.filter((c) => (counters || !c.counter) && c.name.toUpperCase().includes(query.trim().toUpperCase()));
  return (
    <div className="grid gap-3">
      {unlisted.length > 0 && <p className="text-unknown italic">No parameter list in {unlisted.join(", ")}.</p>}
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <label className="grid w-full max-w-xs gap-1">Search changed parameters
          <Input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="ATC_RAT" spellCheck={false} />
        </label>
        {hidden > 0 && (
          <label className="flex h-9 items-center gap-2">
            <input type="checkbox" className="size-4 accent-primary" checked={counters} onChange={(e) => setCounters(e.target.checked)} />
            Show {hidden} that the autopilot changes itself, such as flight counters
          </label>
        )}
      </div>
      <p role="status">{found.length === 0 ? (query ? "No changed parameter has this name." : "No setting differs between these flights.") : `${found.length} parameters differ.`}</p>
      {found.length > 0 && (
        <Table label="Parameters that differ" flights={flights.length}>
          {header}
          <tbody>
            {found.slice(0, limit).map((c) => (
              <tr key={c.name} className="border-b last:border-0">
                <th scope="row" className={`${heading} break-all`}>{c.name}</th>
                {c.values.map((v, i) => <td key={flights[i].id} className={cell}>{v ?? <span className="text-unknown italic">{listed[i] ? "Does not exist" : "No list"}</span>}</td>)}
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {found.length > limit && <Button variant="outline" className="justify-self-start" onClick={() => setLimit(limit + PAGE)}>Show more ({found.length - limit} left)</Button>}
    </div>
  );
}
