"use client";

import { Charts } from "@/components/charts";
import { Findings } from "@/components/findings";
import { OLD_ANALYSIS } from "@/components/origin";
import { Outages } from "@/components/outages";
import { Alert, Metrics, Section } from "@/components/status";
import { useAnalysis } from "@/lib/store";

export default function GpsPage() {
  const { analysis: { gps, findings, charts }, older } = useAnalysis();
  return (
    <>
      <Section title="Figures">{older ? <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert> : <Metrics items={gps} />}</Section>
      <Findings title="GPS checks" items={findings.filter((f) => f.category === "gps")} />
      <Outages />
      <Section title="Charts"><Charts specs={charts.filter((c) => c.group === "gps")} /></Section>
    </>
  );
}
