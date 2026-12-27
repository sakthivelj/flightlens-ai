"use client";

import { useState } from "react";
import Link from "next/link";
import { FlaskConical } from "lucide-react";
import { DeleteFlight } from "@/components/delete-flight";
import { STATUS } from "@/components/status";
import { Button } from "@/components/ui/button";
import { MAX_FLIGHTS } from "@/lib/compare";
import { fmtT } from "@/lib/flight";
import { useHistory, type HistoryEntry } from "@/lib/store";

const isExpired = (f: HistoryEntry) => f.gone || (!!f.expires_at && Date.parse(f.expires_at) < Date.now());

/** Flights from this browser's list, with boxes to choose which ones to compare. */
export function FlightList({ flights }: { flights: HistoryEntry[] }) {
  const { drones, assign, remove } = useHistory();
  const [chosen, setChosen] = useState<string[]>([]);
  // A flight can be deleted or moved to another drone after it was chosen.
  const ids = chosen.filter((id) => flights.some((f) => f.id === id && !isExpired(f)));
  const toggle = (id: string) => setChosen(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);

  return (
    <div className="grid gap-3">
      {flights.length > 1 && (
        <div className="sticky top-0 z-20 flex flex-wrap items-center gap-3 rounded-sm border bg-card p-3">
          <p role="status" className="mr-auto">
            {ids.length < 2 ? `Tick 2 to ${MAX_FLIGHTS} flights to compare them.` : `${ids.length} flights chosen. The first one you ticked is the reference.`}
          </p>
          {ids.length > 0 && <Button variant="outline" onClick={() => setChosen([])}>Clear</Button>}
          {ids.length < 2 ? <Button disabled>Compare</Button> : <Button asChild><Link href={`/compare?ids=${ids.join(",")}`}>Compare {ids.length} flights</Link></Button>}
        </div>
      )}
      <ul className="divide-y rounded-sm border bg-card">
        {flights.map((f) => {
          const expired = isExpired(f);
          const picked = ids.includes(f.id);
          return (
            <li key={f.id} className="flex flex-wrap items-center gap-x-4 gap-y-3 p-4">
              {flights.length > 1 && (
                <input
                  type="checkbox" className="size-5 accent-primary disabled:opacity-40" aria-label={`Compare ${f.filename}`}
                  checked={picked} disabled={expired || (!picked && ids.length >= MAX_FLIGHTS)} onChange={() => toggle(f.id)}
                />
              )}
              <div className="min-w-0 flex-1 basis-60">
                <p className="text-base font-bold break-all">
                  {expired ? f.filename : <Link href={`/flights/${f.id}`} className="text-primary underline underline-offset-4">{f.filename}</Link>}
                </p>
                {f.result && <Result {...f.result} />}
                <p className="text-muted-foreground">
                  {f.record?.started_at ? `Flown ${new Date(f.record.started_at).toLocaleString()}` : `Uploaded ${new Date(f.created_at).toLocaleString()}`}
                  {f.vehicle && `, ${f.vehicle}`}
                  {f.duration_s !== null && `, ${fmtT(f.duration_s, 0)} logged`}
                </p>
                {f.simulated && <p className="flex items-center gap-1.5 font-bold text-warning"><FlaskConical className="size-4" aria-hidden />Simulated flight</p>}
                <p className="text-xs text-muted-foreground">
                  {expired
                    ? `Expired: no longer on the server.${f.record ? " Its figures are kept here for the drone profile." : ""}`
                    : f.expires_at && `Deleted automatically ${new Date(f.expires_at).toLocaleString()}`}
                </p>
              </div>
              {drones.length > 0 && (
                <label className="flex items-center gap-2">Drone
                  <select value={f.drone ?? ""} onChange={(e) => assign(f.id, e.target.value || undefined)} className="h-9 max-w-44 rounded-sm border border-control bg-card px-2">
                    <option value="">None</option>
                    {drones.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                  </select>
                </label>
              )}
              {expired
                ? <Button variant="outline" onClick={() => remove(f.id)}>Remove from list</Button>
                : <DeleteFlight id={f.id} filename={f.filename} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Result({ status, text }: NonNullable<HistoryEntry["result"]>) {
  const { icon: Icon, color, label } = STATUS[status];
  return <p className="flex items-start gap-1.5"><Icon className={`mt-0.5 size-4 shrink-0 ${color}`} aria-label={label} />{text}</p>;
}
