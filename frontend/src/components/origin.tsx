import { CircleDot, CircleDotDashed } from "lucide-react";
import { cn } from "@/lib/utils";

/** Whether the autopilot recorded something or a rule worked it out. */
export const Origin = ({ confirmed, className }: { confirmed: boolean; className?: string }) => (
  <span className={cn("inline-flex shrink-0 items-center gap-1.5", !confirmed && "italic", className)}>
    {confirmed ? <><CircleDot className="size-3.5" aria-hidden />Recorded</> : <><CircleDotDashed className="size-3.5" aria-hidden />Inferred</>}
  </span>
);

export const OLD_ANALYSIS = "This flight was analysed by an earlier version that did not do this check. Upload the log again to get it.";
