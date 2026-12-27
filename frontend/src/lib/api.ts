"use client";

import { useEffect, useState } from "react";
import type { Flight, SeriesResponse } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** The backend's own message when it sent one, otherwise a plain description. */
export function errorFrom(status: number, body: string): ApiError {
  try {
    const { detail } = JSON.parse(body);
    if (detail) return new ApiError(status, typeof detail === "string" ? detail : JSON.stringify(detail));
  } catch {
    // not JSON: the proxy answered, not the backend
  }
  return new ApiError(status, `The analysis server did not give a usable answer (HTTP ${status}). Check that it is running, then try again.`);
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(`/api/flights/${path}`, init);
  if (!res.ok) throw errorFrom(res.status, await res.text());
  return res;
}

export const getSeries = async (id: string, names: string[], range: [number, number] | null, signal: AbortSignal, points = 2000) => {
  const q = new URLSearchParams({ names: names.join(","), points: String(points) });
  if (range) {
    // Fetch just past both edges so lines run to the edge of the plot.
    const pad = Math.min(2, range[1] - range[0]);
    q.set("t0", String(range[0] - pad));
    q.set("t1", String(range[1] + pad));
  }
  return (await request(`${id}/series?${q}`, { signal })).json() as Promise<SeriesResponse>;
};

/** Permanent. A flight that is already gone counts as deleted. */
export async function deleteFlight(id: string) {
  try {
    await request(encodeURIComponent(id), { method: "DELETE" });
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404)) throw e;
  }
}

/** Loads a flight and polls until analysis has finished or failed. */
export function useFlight(id: string | null) {
  const [state, setState] = useState<{ flight: Flight | null; error: Error | null }>({ flight: null, error: null });

  useEffect(() => {
    if (!id) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const res = await request(encodeURIComponent(id), { signal: abort.signal, cache: "no-store" });
        const flight = (await res.json()) as Flight;
        setState({ flight, error: null });
        if (flight.status === "queued" || flight.status === "processing") timer = setTimeout(load, 1500);
      } catch (e) {
        if (abort.signal.aborted) return;
        setState((s) => ({ ...s, error: e as Error }));
        // Keep polling through a dropped connection or a rate limit, but not once the flight is gone.
        if (!(e instanceof ApiError && e.status === 404)) timer = setTimeout(load, 5000);
      }
    };
    load();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [id]);

  return state;
}
