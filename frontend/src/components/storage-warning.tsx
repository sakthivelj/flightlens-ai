"use client";

import { Alert } from "@/components/status";
import { useStorageFull } from "@/lib/store";

/** Shown on every page, because the list of flights and the drone profiles are written from several of them. */
export function StorageWarning() {
  return useStorageFull() && (
    <div role="alert" className="p-4"><Alert status="warning">This browser could not store the last change to your flights or drone profiles, so it will be lost when you close the page. Remove some flights from the list, or allow this site to store data.</Alert></div>
  );
}
