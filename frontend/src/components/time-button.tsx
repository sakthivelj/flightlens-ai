"use client";

import { Crosshair } from "lucide-react";
import { fmtT } from "@/lib/flight";
import { useTime } from "@/lib/store";

/** A timestamp that moves the shared time cursor. */
export function TimeButton({ t, onJump }: { t: number; onJump?: () => void }) {
  const jump = useTime((s) => s.jump);
  return (
    <button
      type="button" title="Move the time cursor here"
      className="inline-flex shrink-0 items-center gap-1 font-bold text-primary tabular-nums underline-offset-4 hover:underline"
      onClick={() => { jump(t); onJump?.(); }}
    >
      <Crosshair className="size-3.5" aria-hidden />{fmtT(t)}
    </button>
  );
}
