"use client";

import { useEffect, useRef } from "react";
import { fmtT } from "@/lib/flight";
import { useTime } from "@/lib/store";

/** The shared time cursor as a range input. Its value is written to the DOM, because it moves on every frame of a replay. */
export function TimeSlider({ label, min = 0, max, describe, className }: {
  label: string; min?: number; max: number; describe?: (t: number) => string; className: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const el = input.current!; // the ref is cleared before this effect ends
    const show = ({ cursor }: { cursor: number | null }) => {
      el.value = String(cursor ?? min);
      el.setAttribute("aria-valuetext", cursor === null ? "Not set" : [fmtT(cursor), describe?.(cursor)].filter(Boolean).join(", "));
    };
    show(useTime.getState());
    return useTime.subscribe(show);
  }, [min, max, describe]);
  return (
    <input
      ref={input} type="range" min={min} max={max} step="any" defaultValue={min} aria-label={label} className={className}
      onChange={(e) => useTime.getState().jump(e.target.valueAsNumber)}
    />
  );
}
