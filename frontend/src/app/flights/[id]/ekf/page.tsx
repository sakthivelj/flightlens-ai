"use client";

import { Charts } from "@/components/charts";
import { Findings } from "@/components/findings";
import { OLD_ANALYSIS } from "@/components/origin";
import { Alert, Metrics, Section } from "@/components/status";
import { useAnalysis } from "@/lib/store";

export default function EkfPage() {
  const { analysis: { ekf, findings, charts }, old } = useAnalysis();
  if (old) return <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>;
  return (
    <>
      <Section title="Position estimator (EKF)">
        <p className="max-w-prose">
          The autopilot combines its sensors into one estimate of position, speed and attitude. These values show how well the sensors agreed with that estimate.
        </p>
        <Metrics items={ekf} />
      </Section>
      <Findings title="EKF checks" items={findings.filter((f) => f.category === "ekf")} />
      <Section title="Charts"><Charts specs={charts.filter((c) => c.group === "ekf")} /></Section>
    </>
  );
}
