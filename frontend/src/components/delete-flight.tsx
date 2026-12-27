"use client";

import { useState } from "react";
import { Trash2 } from "lucide-react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { deleteFlight } from "@/lib/api";
import { useHistory } from "@/lib/store";

export function DeleteFlight({ id, filename, onDeleted }: { id: string; filename: string; onDeleted?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteFlight(id);
      useHistory.getState().remove(id);
      onDeleted?.();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <AlertDialog onOpenChange={() => setError(null)}>
      <AlertDialogTrigger asChild>
        <Button variant="ghost" aria-label={`Delete ${filename}`}><Trash2 aria-hidden />Delete</Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogTitle>Delete this flight?</AlertDialogTitle>
        <AlertDialogDescription>
          {filename} and its analysis will be removed from the server, and its figures from any drone profile. This cannot be undone.
        </AlertDialogDescription>
        {error && <p role="alert" className="text-critical">{error}</p>}
        <div className="flex justify-end gap-2">
          <AlertDialogCancel asChild><Button variant="outline">Keep</Button></AlertDialogCancel>
          <Button variant="destructive" disabled={busy} onClick={confirm}>{busy ? "Deleting" : "Delete"}</Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
