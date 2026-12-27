"use client";

import Link from "next/link";
import { FlaskConical } from "lucide-react";
import { DeleteFlight } from "@/components/delete-flight";
import { Alert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { fmtT } from "@/lib/flight";
import { useHistory, type HistoryEntry } from "@/lib/store";

const isExpired = (f: HistoryEntry) => f.gone || (!!f.expires_at && Date.parse(f.expires_at) < Date.now());

export default function FlightsPage() {
  const { flights, remove } = useHistory();
  return (
    <div className="mx-auto grid w-full max-w-4xl gap-5 px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl">Flights</h1>
        <Button asChild><Link href="/upload">Upload a flight log</Link></Button>
      </div>
      <Alert status="information">
        This list is stored only in this browser. Clearing site data empties it, and it does not appear on your other devices.
        The logs themselves stay on the server until they expire or you delete them.
      </Alert>
      {flights.length === 0 ? (
        <p className="py-8 text-center text-muted-foreground">No flights yet. Upload a log and it will be listed here.</p>
      ) : (
        <ul className="divide-y rounded-sm border bg-card">
          {flights.map((f) => {
            const expired = isExpired(f);
            return (
              <li key={f.id} className="flex flex-wrap items-center gap-x-4 gap-y-3 p-4">
                <div className="min-w-0 flex-1 basis-60">
                  <p className="font-bold break-all">
                    {expired ? f.filename : <Link href={`/flights/${f.id}`} className="text-primary underline underline-offset-4">{f.filename}</Link>}
                  </p>
                  <p className="text-muted-foreground">
                    Uploaded {new Date(f.created_at).toLocaleString()}
                    {f.vehicle && `, ${f.vehicle}`}
                    {f.duration_s !== null && `, ${fmtT(f.duration_s, 0)} logged`}
                  </p>
                  {f.simulated && <p className="flex items-center gap-1.5 font-bold text-warning"><FlaskConical className="size-4" aria-hidden />Simulated flight (SITL)</p>}
                  <p className="text-muted-foreground">
                    {expired ? "Expired: no longer on the server." : f.expires_at && `Deleted automatically ${new Date(f.expires_at).toLocaleString()}`}
                  </p>
                </div>
                {expired
                  ? <Button variant="outline" onClick={() => remove(f.id)}>Remove from list</Button>
                  : <DeleteFlight id={f.id} filename={f.filename} />}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
