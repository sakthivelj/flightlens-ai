"use client";

import { useDeferredValue, useState } from "react";
import { Alert } from "@/components/status";
import { Input } from "@/components/ui/input";
import { useAnalysis } from "@/lib/store";

export default function ParametersPage() {
  const { parameters } = useAnalysis().analysis;
  const [query, setQuery] = useState("");
  const needle = useDeferredValue(query.trim().toUpperCase());
  const all = Object.entries(parameters).sort(([a], [b]) => a.localeCompare(b));
  if (!all.length) return <Alert status="insufficient_data">This log does not contain the parameter list.</Alert>;
  const shown = all.filter(([name]) => name.toUpperCase().includes(needle));

  return (
    <div className="grid max-w-2xl gap-3">
      <label className="grid gap-1">Search parameters
        <Input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="BATT_LOW_VOLT" spellCheck={false} />
      </label>
      <p role="status" className="text-muted-foreground">{shown.length} of {all.length} parameters</p>
      <table className="w-full border bg-card text-left">
        <thead><tr className="border-b"><th scope="col" className="px-3 py-2">Name</th><th scope="col" className="px-3 py-2 text-right">Value</th></tr></thead>
        <tbody>
          {shown.map(([name, value]) => (
            <tr key={name} className="border-b last:border-0">
              <th scope="row" className="px-3 py-1.5 font-normal break-all">{name}</th>
              <td className="px-3 py-1.5 text-right tabular-nums">{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
