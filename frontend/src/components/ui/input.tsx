import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

export const Input = ({ className, ...props }: ComponentProps<"input">) => (
  <input className={cn("h-9 w-full rounded-sm border border-control bg-card px-3 placeholder:text-muted-foreground", className)} {...props} />
);
