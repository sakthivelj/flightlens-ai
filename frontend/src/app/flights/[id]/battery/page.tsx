"use client";

import { Charts } from "@/components/charts";
import { Findings } from "@/components/findings";
import { Metrics, Section } from "@/components/status";
import { useAnalysis } from "@/lib/store";

const relevant = (g: string) => g === "battery" || g === "power";

export default function BatteryPage() {
  const { battery, findings, charts } = useAnalysis().analysis;
  return (
    <>
      <Section title="Battery"><Metrics items={battery} /></Section>
      <Findings title="Battery checks" items={findings.filter((f) => relevant(f.category))} />
      <Section title="Charts"><Charts specs={charts.filter((c) => relevant(c.group))} /></Section>
    </>
  );
}
