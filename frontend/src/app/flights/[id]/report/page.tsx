"use client";

import { useState } from "react";
import { FileJson, FileSpreadsheet, FileText } from "lucide-react";
import { OLD_ANALYSIS } from "@/components/origin";
import { Alert, Section } from "@/components/status";
import { Button } from "@/components/ui/button";
import { useAnalysis } from "@/lib/store";

const CONTENTS = [
  "Vehicle, firmware and log details", "Diagnostic score and data coverage", "Incidents with evidence, possible factors and other explanations",
  "Every check, including those that lacked data", "Flight path in metres from home", "Graphs", "Mission", "Battery, vibration, GPS, control, motor and EKF figures",
  "Timeline", "Inspection checklist", "Limits of this analysis",
];

export default function ReportPage() {
  const { id, older } = useAnalysis();
  const contents = older ? CONTENTS.filter((c) => c !== "Mission").map((c) => c.replace("GPS, control, ", "")) : CONTENTS;
  const [coords, setCoords] = useState(false);
  const files = [
    ["PDF report", "To read, print or attach to a maintenance record.", FileText, `report.pdf?coords=${+coords}`],
    ["JSON analysis", "Every result in a form that other software can read.", FileJson, `export.json?coords=${+coords}`],
    ["CSV of all channels", "The recorded values over time, for a spreadsheet. Never contains coordinates.", FileSpreadsheet, "export.csv"],
  ] as const;
  return (
    <>
      <div className="grid max-w-3xl gap-4">
        <ul className="divide-y rounded-sm border bg-card">
          {files.map(([label, text, Icon, path]) => (
            <li key={label} className="flex flex-wrap items-center gap-x-4 gap-y-3 p-4">
              <Icon className="size-7 shrink-0 text-primary" aria-hidden />
              <div className="min-w-0 flex-1 basis-60"><h2 className="text-base font-bold">{label}</h2><p>{text}</p></div>
              <Button asChild><a href={`/api/flights/${id}/${path}`} target="_blank" rel="noopener" aria-label={`Download ${label}`}>Download</a></Button>
            </li>
          ))}
        </ul>
        <label className="flex gap-2.5">
          <input type="checkbox" checked={coords} onChange={(e) => setCoords(e.target.checked)} className="mt-0.5 size-5 shrink-0 accent-primary" />
          <span><b>Include exact coordinates in the PDF and JSON.</b> They show where the aircraft took off. Leave this off if you plan to share the file.</span>
        </label>
      </div>
      <Section title="What the PDF contains">{older && <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>}<ul className="grid max-w-3xl list-disc gap-1 pl-5 sm:grid-cols-2 sm:gap-x-10">{contents.map((c) => <li key={c}>{c}</li>)}</ul></Section>
    </>
  );
}
