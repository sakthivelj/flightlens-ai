import { Ban, CircleCheck, CircleHelp, Info, OctagonAlert, TriangleAlert } from "lucide-react";
import type { Metric, Status } from "@/lib/types";
import { fmtValue } from "@/lib/flight";
import { cn } from "@/lib/utils";

export const STATUS = {
  normal: { label: "Normal", icon: CircleCheck, color: "text-normal" },
  information: { label: "Information", icon: Info, color: "text-information" },
  warning: { label: "Warning", icon: TriangleAlert, color: "text-warning" },
  critical: { label: "Critical", icon: OctagonAlert, color: "text-critical" },
  insufficient_data: { label: "Not enough data", icon: CircleHelp, color: "text-unknown" },
  unsupported: { label: "Not supported", icon: Ban, color: "text-unknown" },
} satisfies Record<Status, unknown>;

export function StatusLabel({ status, className }: { status: Status; className?: string }) {
  const { label, icon: Icon, color } = STATUS[status];
  return (
    <span className={cn("inline-flex shrink-0 items-center gap-1.5 font-bold whitespace-nowrap", color, className)}>
      <Icon className="size-4" aria-hidden />
      {label}
    </span>
  );
}

export const Alert = ({ status, children }: { status: Status; children: React.ReactNode }) => {
  const { icon: Icon, color } = STATUS[status];
  return (
    <div role={status === "critical" ? "alert" : undefined} className="flex gap-2.5 rounded-sm border border-current/40 bg-card p-3">
      <Icon className={cn("mt-0.5 size-4 shrink-0", color)} aria-hidden />
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
};

export function Metrics({ items }: { items: Metric[] }) {
  if (!items.length) return <p className="text-muted-foreground">This log has no values for this section.</p>;
  return (
    <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-sm border bg-card sm:grid-cols-3 xl:grid-cols-4">
      {items.map((m) => (
        <div key={m.key} className="flex min-w-0 flex-col p-3 outline outline-border">
          <dt className="text-muted-foreground">{m.label}</dt>
          <dd className="break-words">
            {m.value === null ? (
              <span className="inline-flex items-center gap-1.5 text-unknown"><CircleHelp className="size-4" aria-hidden />Not available</span>
            ) : (
              <span className={cn("font-bold", typeof m.value === "number" ? "text-2xl" : "text-base")}>
                {fmtValue(m.value)}
                {m.unit && <span className="ml-1 text-sm font-normal text-muted-foreground">{m.unit}</span>}
              </span>
            )}
            <span className="mt-1 block text-xs text-muted-foreground">{[m.note, m.source && `Source: ${m.source}`].filter(Boolean).join(" ")}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

export const Section = ({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) => (
  <section className="grid gap-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-xl">{title}</h2>
      {aside}
    </div>
    {children}
  </section>
);
