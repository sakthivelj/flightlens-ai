"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { FileUp } from "lucide-react";
import { Alert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { errorFrom, useFlight } from "@/lib/api";
import { fmtSize } from "@/lib/flight";
import { useHistory } from "@/lib/store";
import type { Flight } from "@/lib/types";
import { cn } from "@/lib/utils";

const MAX_BYTES = 200 * 1024 * 1024;

function problemWith(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!/\.(bin|log|ulg|tlog)$/.test(name)) return "This file type is not supported. Choose a .bin, .log, .ulg or .tlog file.";
  if (file.size === 0) return "This file is empty. Copy it from the autopilot again.";
  if (file.size > MAX_BYTES) return `This file is ${fmtSize(file.size)}. The limit is ${fmtSize(MAX_BYTES)}.`;
  return null;
}

export default function UploadPage() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const xhr = useRef<XMLHttpRequest | null>(null);
  const [dragging, setDragging] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [upload, setUpload] = useState<{ name: string; sent: number } | null>(null); // sent: 0 to 1
  const [id, setId] = useState<string | null>(null);
  const { flight, error } = useFlight(id);
  const failed = flight?.status === "failed";
  const lost = error && "status" in error && error.status === 404;
  const busy = !!upload && !failed && !lost;

  useEffect(() => () => xhr.current?.abort(), []);
  useEffect(() => {
    if (flight?.status === "done") router.push(`/flights/${flight.id}`);
  }, [flight, router]);

  const start = (file: File | undefined) => {
    if (!file || busy) return;
    setId(null);
    setUpload(null);
    const issue = problemWith(file);
    setProblem(issue);
    if (issue) return;

    const body = new FormData();
    body.append("file", file);
    const req = new XMLHttpRequest(); // fetch cannot report upload progress
    xhr.current = req;
    const fail = (message: string) => {
      setUpload(null);
      setProblem(message);
    };
    req.upload.onprogress = (e) => setUpload({ name: file.name, sent: e.loaded / e.total });
    req.onerror = () => fail("The upload was interrupted. Check your connection and try again.");
    req.onload = () => {
      if (req.status < 200 || req.status >= 300) return fail(errorFrom(req.status, req.responseText).message);
      const created = JSON.parse(req.responseText) as Flight;
      useHistory.getState().save(created);
      setId(created.id);
    };
    req.open("POST", "/api/flights");
    req.send(body);
    setUpload({ name: file.name, sent: 0 });
  };

  const percent = Math.round((upload?.sent ?? 0) * 100);
  const stage = id ? (flight?.status === "processing" ? "Analysing the log" : "Waiting for analysis to start")
    : percent < 100 ? `Uploading, ${percent}%` : "Upload sent, waiting for the server";

  return (
    <div className="mx-auto grid w-full max-w-2xl gap-5 px-4 py-8 sm:py-12">
      <h1 className="text-3xl">Upload a flight log</h1>
      {busy ? (
        <div className="grid gap-3 rounded-md border bg-card p-5">
          <p className="font-bold break-all">{upload.name}</p>
          <progress
            className="h-2 w-full accent-primary" aria-label={stage}
            {...(id || percent === 100 ? {} : { value: percent, max: 100 })}
          />
          <div className="flex min-h-9 items-center justify-between gap-3">
            <p role="status">{stage}</p>
            {!id && <Button variant="outline" onClick={() => { xhr.current?.abort(); setUpload(null); }}>Cancel</Button>}
          </div>
          {error && <p className="text-warning">{error.message} Still checking.</p>}
        </div>
      ) : (
        <div
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); start(e.dataTransfer.files[0]); }}
          className={cn("grid justify-items-center gap-4 rounded-md border-2 border-dashed border-control bg-card px-5 py-14 text-center", dragging && "border-primary bg-raised")}
        >
          <FileUp className="size-8 text-primary" aria-hidden />
          <p className="text-lg">Drop a flight log here, or choose a file.</p>
          <input
            ref={input} type="file" accept=".bin,.log,.ulg,.tlog" hidden
            onChange={(e) => { start(e.target.files?.[0]); e.target.value = ""; }}
          />
          <Button size="lg" onClick={() => input.current?.click()}>Choose file</Button>
          <ul className="text-muted-foreground">
            <li>ArduPilot DataFlash: .bin or .log</li>
            <li>PX4 ULog: .ulg</li>
            <li>MAVLink telemetry from a ground station: .tlog</li>
            <li>Up to {fmtSize(MAX_BYTES)}</li>
          </ul>
        </div>
      )}
      {problem && <Alert status="critical">{problem}</Alert>}
      {failed && <Alert status="critical">{flight.error ?? "The analysis failed without giving a reason."}</Alert>}
      {lost && <Alert status="critical">{error.message}</Alert>}
      <div className="grid gap-2 text-muted-foreground">
        <p>
          On a vehicle running ArduPilot, logs are in the APM/LOGS folder of the SD card. With PX4, they are in the log folder.
          You can also download them with Mission Planner or QGroundControl. A log from the vehicle holds more data than a .tlog.
        </p>
        <p>
          The log is sent to the server that runs this site and usually contains the exact flight location.
          You can delete it at any time from the flight page.
        </p>
      </div>
    </div>
  );
}
