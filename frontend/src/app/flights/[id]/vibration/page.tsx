"use client";

import { Charts } from "@/components/charts";
import { Findings } from "@/components/findings";
import { Metrics, Section } from "@/components/status";
import { useAnalysis } from "@/lib/store";

const relevant = (g: string) => g === "vibration";

export default function VibrationPage() {
  const { vibration, findings, charts } = useAnalysis().analysis;
  return (
    <>
      <Section title="Vibration"><Metrics items={vibration} /></Section>
      <Findings title="Vibration checks" items={findings.filter((f) => relevant(f.category))} />
      <Section title="Charts"><Charts specs={charts.filter((c) => relevant(c.group))} /></Section>
    </>
  );
}
