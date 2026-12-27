"use client";

import { useEffect, useRef } from "react";
import { fmtT, modeAt } from "@/lib/flight";
import { useAnalysis, useTime } from "@/lib/store";

/** The shared time cursor as a range input. Its value is written to the DOM, because it moves on every frame of a replay. */
export function TimeSlider({ label, className }: { label: string; className: string }) {
  const { duration_s, modes } = useAnalysis().analysis;
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const el = input.current!; // the ref is cleared before this effect ends
    const show = ({ cursor }: { cursor: number | null }) => {
      el.value = String(cursor ?? 0);
      el.setAttribute("aria-valuetext", cursor === null ? "Not set" : `${fmtT(cursor)}, ${modeAt(modes, cursor) ?? "Mode not logged"}`);
    };
    show(useTime.getState());
    return useTime.subscribe(show);
  }, [modes]);
  return (
    <input
      ref={input} type="range" min={0} max={duration_s} step="any" defaultValue={0} aria-label={label} className={className}
      onChange={(e) => useTime.getState().jump(e.target.valueAsNumber)}
    />
  );
}
