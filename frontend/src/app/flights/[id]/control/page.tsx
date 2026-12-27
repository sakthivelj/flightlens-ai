"use client";

import { Charts } from "@/components/charts";
import { OLD_ANALYSIS } from "@/components/origin";
import { Alert, Metrics, Section } from "@/components/status";
import { useAnalysis } from "@/lib/store";

export default function ControlPage() {
  const { analysis: { control, charts }, older } = useAnalysis();
  return (
    <>
      <Section title="Target against actual">
        {older ? <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert> : <Metrics items={control} />}
        <div className="grid max-w-prose gap-2">
          <p>
            A large difference shows that the vehicle did not do what the autopilot asked. Wind, load, a saturated motor, vibration, tuning and damage can all cause it,
            and these figures do not tell them apart.
          </p>
          <p>Overshoot, settling time and oscillation are not measured, and no PID values are suggested.</p>
        </div>
      </Section>
      <Section title="Charts"><Charts specs={charts.filter((c) => c.group === "attitude")} /></Section>
    </>
  );
}
