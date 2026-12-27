import { getSeries } from "./api";
import { sampleAt } from "./replay";
import { useTime } from "./store";
import { valueAt } from "./flight";
import type { SeriesResponse } from "./types";

// 80 s in 4000 points: everything up to 50 Hz arrives as recorded, and faster attitude keeps a sample every 40 ms.
const CHUNK = 60;
const PAD = 10; // so that slow channels have a sample before the start
const POINTS = 4000;
const KEEP = 8;

/** Recorded values around the time cursor, loaded in chunks. Reads never wait: undefined means still loading. */
export class Feed {
  private chunks = new Map<number, { data?: SeriesResponse; abort: AbortController; failed?: number }>();
  error: string | null = null;

  constructor(private id: string, private names: string[], private duration: number) {}

  /** Load what is needed at t and the chunk that comes next in the direction of play. */
  want(t: number, direction: number) {
    const k = Math.floor(t / CHUNK);
    for (const [key, c] of this.chunks)
      if (!c.data && Math.abs(key - k) > 1) { // the cursor has moved on
        c.abort.abort();
        this.chunks.delete(key);
      }
    this.load(k);
    this.load(k + direction);
  }

  private load(k: number) {
    if (!this.names.length || k < 0 || k * CHUNK > this.duration) return;
    const old = this.chunks.get(k);
    if (old && !(old.failed && Date.now() - old.failed > 5000)) return;
    const chunk: { data?: SeriesResponse; abort: AbortController; failed?: number } = { abort: new AbortController() };
    this.chunks.set(k, chunk);
    if (this.chunks.size > KEEP) {
      const far = [...this.chunks.keys()].reduce((a, b) => (Math.abs(b - k) > Math.abs(a - k) ? b : a));
      this.chunks.get(far)!.abort.abort();
      this.chunks.delete(far);
    }
    getSeries(this.id, this.names, [k * CHUNK - PAD, (k + 1) * CHUNK + PAD], chunk.abort.signal, POINTS).then(
      (data) => { chunk.data = data; this.error = null; },
      (e: Error) => { if (!chunk.abort.signal.aborted) { chunk.failed = Date.now(); this.error = e.message; } },
    ).then(() => { if (!chunk.abort.signal.aborted) useTime.setState((s) => ({ cursor: s.cursor })); }); // redraw every view
  }

  private at<T>(name: string, t: number, read: (s: SeriesResponse[string]) => T): T | null | undefined {
    if (!this.names.includes(name)) return null;
    const data = this.chunks.get(Math.floor(t / CHUNK))?.data;
    if (!data) return undefined;
    return data[name] ? read(data[name]) : null;
  }

  /** The last recorded sample. */
  value = (name: string, t: number) => this.at(name, t, (s) => valueAt(s, t));

  /** Roll, pitch and yaw in degrees between two recorded samples. null when any of them was not recorded. */
  // ponytail: each angle is interpolated on its own. Use quaternion interpolation if tail-sitters near 90 degrees pitch flicker.
  attitude = (t: number): [number, number, number] | null | undefined => {
    const a = ["roll", "pitch", "yaw"].map((n) => this.at(n, t, (s) => sampleAt(s, t, true)));
    if (a.includes(null)) return null;
    return a.includes(undefined) ? undefined : (a as [number, number, number]);
  };

  close() {
    for (const c of this.chunks.values()) c.abort.abort();
    this.chunks.clear();
  }
}
