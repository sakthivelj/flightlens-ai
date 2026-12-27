"use client";

import type { ComponentProps } from "react";
import { ToggleGroup as Primitive } from "radix-ui";

export const ToggleGroup = (props: ComponentProps<typeof Primitive.Root>) => (
  <Primitive.Root className="inline-flex rounded-sm border border-control bg-card" {...props} />
);
export const ToggleGroupItem = (props: ComponentProps<typeof Primitive.Item>) => (
  <Primitive.Item
    className="h-9 px-3 hover:bg-raised data-[state=on]:bg-primary data-[state=on]:font-bold data-[state=on]:text-primary-foreground"
    {...props}
  />
);
