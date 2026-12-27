"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { FlightList } from "@/components/flight-list";
import { Alert, Section } from "@/components/status";
import { Trend } from "@/components/trend";
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogTitle, AlertDialogTrigger } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { GROUPS } from "@/lib/compare";
import { useHistory, type Drone } from "@/lib/store";
import type { PerformanceGroup } from "@/lib/types";

export default function DronePage() {
  const { id } = useParams<{ id: string }>();
  const drone = useHistory((s) => s.drones.find((d) => d.id === id));
  if (!drone)
    return (
      <div className="mx-auto grid w-full max-w-xl gap-4 px-4 py-12">
        <h1 className="text-3xl">This drone profile is not in this browser</h1>
        <p>Profiles are stored only in the browser where they were made.</p>
        <Button asChild className="justify-self-start"><Link href="/drones">All drones</Link></Button>
      </div>
    );
  return <Profile key={id} drone={drone} />;
}

function Profile({ drone }: { drone: Drone }) {
  const router = useRouter();
  const { flights: all, figures, saveDrone, removeDrone } = useHistory();
  const [draft, setDraft] = useState(drone);
  const [group, setGroup] = useState<PerformanceGroup>("battery");
  const when = (f: (typeof all)[number]) => f.record?.started_at ?? f.created_at;
  const flights = useMemo(() => all.filter((f) => f.drone === drone.id).sort((a, b) => Date.parse(when(b)) - Date.parse(when(a))), [all, drone.id]);
  const measured = useMemo(() => flights.filter((f) => f.record).reverse(), [flights]);
  const changed = draft.name.trim() !== drone.name || draft.notes !== drone.notes;

  const has = (key: string) => measured.some((f) => f.record!.values[key] !== undefined);
  const groups = GROUPS.filter(([g]) => Object.entries(figures).some(([key, x]) => x.group === g && has(key)));
  const shown = groups.some(([g]) => g === group) ? group : groups[0]?.[0];
  const trends = useMemo(() => Object.entries(figures)
    .filter(([key, x]) => x.group === shown && measured.some((f) => f.record!.values[key] !== undefined))
    .map(([key, x]) => ({
      key, ...x,
      points: measured.map((f) => ({
        id: f.id, name: f.filename, value: f.record!.values[key] ?? null,
        when: `${new Date(when(f)).toLocaleString()}${f.record!.started_at ? "" : " (upload time)"}${f.record!.firmware ? `, ${f.record!.firmware}` : ""}`,
        apart: f.simulated || f.record!.basis === "armed",
        note: [f.simulated && "Simulated flight.", f.record!.basis === "armed" && "Includes armed time on the ground."].filter(Boolean).join(" "),
      })),
    })), [figures, measured, shown]);

  return (
    <div className="mx-auto grid w-full max-w-6xl gap-8 px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="min-w-0 text-3xl break-words">{drone.name}</h1>
        <AlertDialog>
          <AlertDialogTrigger asChild><Button variant="destructive">Delete profile</Button></AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogTitle>Delete this drone profile?</AlertDialogTitle>
            <AlertDialogDescription>The name and notes of {drone.name} will be removed from this browser. Its flights stay in your list of flights.</AlertDialogDescription>
            <div className="flex justify-end gap-2">
              <AlertDialogCancel asChild><Button variant="outline">Keep</Button></AlertDialogCancel>
              <Button variant="destructive" onClick={() => { router.push("/drones"); removeDrone(drone.id); }}>Delete profile</Button>
            </div>
          </AlertDialogContent>
        </AlertDialog>
      </div>

      <form className="grid max-w-xl gap-3" onSubmit={(e) => { e.preventDefault(); if (draft.name.trim()) saveDrone({ ...draft, name: draft.name.trim() }); }}>
        <label className="grid gap-1">Name<Input value={draft.name} maxLength={60} required onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
        <label className="grid gap-1">Notes, such as frame, motors, propellers and batteries
          <textarea value={draft.notes} maxLength={2000} rows={3} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} className="rounded-sm border border-control bg-card px-3 py-2" />
        </label>
        <Button type="submit" className="justify-self-start" disabled={!changed || !draft.name.trim()}>Save changes</Button>
      </form>

      <Section title="Performance over time">
        {measured.length < 2 ? (
          <Alert status="insufficient_data">
            At least two flights with figures are needed. {flights.length > measured.length && "Open each flight once to read its figures. Flights analysed by an earlier version must be uploaded again."}
          </Alert>
        ) : (
          <>
            <p className="max-w-prose">
              Flights are in order of date and evenly spaced. A change can come from wind, load, route, temperature or piloting. It does not prove wear or a fault.
            </p>
            <label className="flex items-center gap-2">Show
              <select value={shown} onChange={(e) => setGroup(e.target.value as PerformanceGroup)} className="h-9 rounded-sm border border-control bg-card px-2">
                {groups.map(([g, label]) => <option key={g} value={g}>{label}</option>)}
              </select>
            </label>
            <ol className="grid list-decimal gap-1 pl-6" aria-label="The flights in the graphs">
              {trends[0]?.points.map((p) => (
                <li key={p.id}><span className="break-all">{p.name}</span>, <span className="text-muted-foreground">{p.when}{p.note && `. ${p.note}`}</span></li>
              ))}
            </ol>
            {trends[0]?.points.some((p) => p.apart) && <p>A diamond marks a simulated flight, or one whose figures include time on the ground. It is not joined to the other flights.</p>}
            <div className="grid gap-4 md:grid-cols-2">
              {trends.map((t) => <Trend key={t.key} label={t.label} unit={t.unit} points={t.points} />)}
            </div>
            {flights.length > measured.length && <p className="text-unknown italic">{flights.length - measured.length} of these flights have no figures here. Open them once, or upload the log again if an earlier version analysed it.</p>}
          </>
        )}
      </Section>

      <Section title="Flights">
        {flights.length === 0
          ? <p>No flights yet. Choose this drone next to a flight in <Link href="/flights" className="text-primary underline underline-offset-4">your list of flights</Link>.</p>
          : <FlightList flights={flights} />}
      </Section>
    </div>
  );
}
