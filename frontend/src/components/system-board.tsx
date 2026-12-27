import Link from "next/link";
import { STATUS } from "@/components/status";
import type { SystemState } from "@/lib/systems";
import { cn } from "@/lib/utils";

const LAMP = {
  critical: "bg-critical text-[#2b0405]",
  warning: "bg-warning text-[#201500]",
  normal: "bg-card",
  information: "bg-card",
  insufficient_data: "bg-background text-unknown",
};

/** Like the caution panel of an aircraft: a system with a problem lights up, a system without data stays dark. */
export function SystemBoard({ tiles }: { tiles: (SystemState & { label: string; href?: string })[] }) {
  return (
    <ul className="panel grid grid-cols-2 gap-px overflow-hidden rounded-sm border bg-border sm:grid-cols-4 2xl:grid-cols-7">
      {tiles.map(({ label, status, title, detail, href }) => {
        const Icon = STATUS[status].icon;
        const lit = status === "critical" || status === "warning";
        const body = (
          <>
            <span className="font-bold">{label}</span>
            <span className={cn("flex items-center gap-1.5 text-base font-bold", status === "normal" && "text-normal")}><Icon className="size-4 shrink-0" aria-hidden />{title}</span>
            <span className={cn("text-xs break-words", !lit && "text-muted-foreground")}>{detail}</span>
          </>
        );
        const tile = cn("flex h-full min-h-28 min-w-0 flex-col gap-1 p-3", LAMP[status]);
        return (
          <li key={label} className="min-w-0 last:col-span-2 last:sm:col-span-1">
            {href ? <Link href={href} className={cn(tile, "-outline-offset-4 hover:underline", lit && "outline-black")}>{body}</Link> : <div className={tile}>{body}</div>}
          </li>
        );
      })}
    </ul>
  );
}
