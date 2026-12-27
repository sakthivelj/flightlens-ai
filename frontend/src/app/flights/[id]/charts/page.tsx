"use client";

import { useState } from "react";
import { Charts } from "@/components/charts";
import { useAnalysis } from "@/lib/store";

export default function ChartsPage() {
  const { charts } = useAnalysis().analysis;
  const [group, setGroup] = useState("all");
  return (
    <div className="grid gap-4">
      <label className="flex items-center gap-2">
        Show
        <select value={group} onChange={(e) => setGroup(e.target.value)} className="h-9 rounded-sm border border-control bg-card px-2">
          <option value="all">All charts</option>
          {[...new Set(charts.map((c) => c.group))].map((g) => <option key={g} value={g}>{g === "gps" || g === "ekf" ? g.toUpperCase() : g[0].toUpperCase() + g.slice(1)}</option>)}
        </select>
      </label>
      <Charts specs={group === "all" ? charts : charts.filter((c) => c.group === group)} />
    </div>
  );
}
