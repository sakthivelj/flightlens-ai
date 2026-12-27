"use client";

import { useState } from "react";
import Link from "next/link";
import { Alert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useHistory } from "@/lib/store";

export default function DronesPage() {
  const { drones, flights, saveDrone } = useHistory();
  const [name, setName] = useState("");
  const taken = drones.some((d) => d.name.toLowerCase() === name.trim().toLowerCase());
  return (
    <div className="mx-auto grid w-full max-w-4xl gap-5 px-4 py-8">
      <h1 className="text-2xl">Drones</h1>
      <p className="max-w-prose">Create a profile for each aircraft and add its flights to it. The profile shows how its figures change from flight to flight.</p>
      <Alert status="information">
        Profiles are stored only in this browser. They keep the figures of each flight after the server has deleted its log, but not the graphs.
      </Alert>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!name.trim() || taken) return;
          // randomUUID needs HTTPS, which a server on the local network may not have.
          saveDrone({ id: Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, "0")).join(""), name: name.trim(), notes: "" });
          setName("");
        }}
      >
        <label className="grid w-full max-w-xs gap-1">Name of the new drone
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="Survey quad 1" />
        </label>
        <Button type="submit" disabled={!name.trim() || taken}>Create profile</Button>
        {taken && <p role="alert" className="w-full text-critical">There is already a drone with this name.</p>}
      </form>
      {drones.length === 0 ? <p className="py-8 text-center text-muted-foreground">No drone profiles yet.</p> : (
        <ul className="divide-y rounded-sm border bg-card">
          {drones.map((d) => {
            const n = flights.filter((f) => f.drone === d.id).length;
            return (
              <li key={d.id} className="p-4">
                <Link href={`/drones/${d.id}`} className="font-bold break-words text-primary underline underline-offset-4">{d.name}</Link>
                <p className="text-muted-foreground">{n === 0 ? "No flights yet" : `${n} ${n === 1 ? "flight" : "flights"}`}</p>
                {d.notes && <p className="line-clamp-2 break-words">{d.notes}</p>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
