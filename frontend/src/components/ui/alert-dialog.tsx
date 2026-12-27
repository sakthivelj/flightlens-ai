"use client";

import type { ComponentProps } from "react";
import { AlertDialog as Primitive } from "radix-ui";

export const AlertDialog = Primitive.Root;
export const AlertDialogTrigger = Primitive.Trigger;
export const AlertDialogCancel = Primitive.Cancel;

export function AlertDialogContent(props: ComponentProps<typeof Primitive.Content>) {
  return (
    <Primitive.Portal>
      <Primitive.Overlay className="fixed inset-0 z-50 bg-black/60" />
      <Primitive.Content
        className="fixed top-1/2 left-1/2 z-50 grid w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 gap-4 rounded-md border bg-card p-5"
        {...props}
      />
    </Primitive.Portal>
  );
}

export const AlertDialogTitle = (props: ComponentProps<typeof Primitive.Title>) => (
  <Primitive.Title className="text-lg font-bold" {...props} />
);
export const AlertDialogDescription = (props: ComponentProps<typeof Primitive.Description>) => (
  <Primitive.Description className="break-words text-muted-foreground" {...props} />
);
