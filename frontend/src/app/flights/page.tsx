"use client";

import Link from "next/link";
import { FlightList } from "@/components/flight-list";
import { Button } from "@/components/ui/button";
import { useHistory } from "@/lib/store";

export default function FlightsPage() {
  const { flights, drones } = useHistory();
  return (
    <div className="mx-auto grid w-full max-w-5xl gap-6 px-4 py-8 sm:py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl">Flights</h1>
        <Button asChild><Link href="/upload">Upload a flight log</Link></Button>
      </div>
      <p className="max-w-prose text-muted-foreground">
        This list is stored only in this browser. Clearing site data empties it, and it does not appear on your other devices.
        The logs themselves stay on the server until they expire or you delete them.
      </p>
      {flights.length === 0
        ? <p className="py-8 text-center text-muted-foreground">No flights yet. Upload a log and it will be listed here.</p>
        : <FlightList flights={flights} />}
      {flights.length > 0 && drones.length === 0 && (
        <p><Link href="/drones" className="text-primary underline underline-offset-4">Create a drone profile</Link> to follow one aircraft over many flights.</p>
      )}
    </div>
  );
}
