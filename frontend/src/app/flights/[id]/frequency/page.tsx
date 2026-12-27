"use client";

import { OLD_ANALYSIS } from "@/components/origin";
import { SpectrumPanel } from "@/components/spectrum";
import { Alert } from "@/components/status";
import { useAnalysis } from "@/lib/store";

export default function FrequencyPage() {
  const { analysis: { spectrum }, old } = useAnalysis();
  if (old) return <Alert status="insufficient_data">{OLD_ANALYSIS}</Alert>;
  if (!spectrum.sources.length)
    return <Alert status="insufficient_data">{spectrum.note || "Frequency analysis is not possible for this log."}</Alert>;
  return (
    <>
      {spectrum.note && <p className="max-w-prose">{spectrum.note}</p>}
      {spectrum.sources.map((s) => <SpectrumPanel key={s.id} s={s} />)}
    </>
  );
}
