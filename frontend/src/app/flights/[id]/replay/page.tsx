"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Maximize, Minimize, Pause, Play, Rewind, SkipBack, SkipForward } from "lucide-react";
import { ChartPanel } from "@/components/charts";
import { BasemapSwitch, FlightMap, ModeLegend } from "@/components/flight-map";
import { Instruments, REPLAY_CHANNELS } from "@/components/instruments";
import { Alert, Section, STATUS } from "@/components/status";
import { TimeSlider } from "@/components/time-slider";
import { TimeButton } from "@/components/time-button";
import { Button } from "@/components/ui/button";
import { Feed } from "@/lib/feed";
import { clampRange, fmtT, isMarker, lastAt, modeAt } from "@/lib/flight";
import { advance } from "@/lib/replay";
import { useAnalysis, useSlowCursor, useTime } from "@/lib/store";
import { cn } from "@/lib/utils";

const Scene3D = dynamic(() => import("@/components/scene-3d"), {
  ssr: false, loading: () => <p role="status" className="grid h-96 place-items-center rounded-sm border bg-card">Loading the 3D view</p>,
});
const SPEEDS = [0.25, 0.5, 1, 2, 5, 10];
const VIEW = "h-80 min-h-0 sm:h-96 in-[:fullscreen]:h-[58vh]";

export default function ReplayPage() {
  const { id, analysis } = useAnalysis();
  const { track, charts, channels, duration_s } = analysis;
  const [basemap, setBasemap] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const direction = useRef(1);
  const feed = useMemo(() => new Feed(id, REPLAY_CHANNELS.filter((n) => channels[n]), duration_s), [id, channels, duration_s]);
  const heading = useCallback((t: number) => feed.attitude(t)?.[2] ?? null, [feed]);

  useEffect(() => {
    if (useTime.getState().cursor === null) useTime.getState().jump(Math.max(0, (track.takeoff?.t ?? 0) - 5));
    const load = ({ cursor }: { cursor: number | null }) => {
      feed.want(cursor ?? 0, direction.current);
      setError(feed.error);
    };
    load(useTime.getState());
    const unsubscribe = useTime.subscribe(load);
    return () => {
      unsubscribe();
      feed.close();
      useTime.setState({ playing: false });
    };
  }, [feed, track]);

  return (
    <>
      <Player direction={direction}>
        {error && <Alert status="warning">Some instrument values could not be loaded. {error} Move the time cursor to try again.</Alert>}
        <div className="grid items-start gap-4 xl:grid-cols-[3fr_2fr]">
          <Scene3D feed={feed} className={VIEW} />
          {track.segments.some((s) => s.length)
            ? <FlightMap basemap={basemap} heading={heading} className={VIEW} />
            : <Alert status="insufficient_data">This log has no GPS positions, so there is no map.</Alert>}
        </div>
        <Instruments feed={feed} />
      </Player>
      <div className="grid gap-3">
        <ModeLegend />
        <BasemapSwitch checked={basemap} onChange={setBasemap} />
      </div>
      <div className="grid items-start gap-8 xl:grid-cols-2">
        <EventList />
        <Section title="Charts">
          {["altitude", "speed", "battery_voltage"].flatMap((name) => charts.find((c) => c.id === name) ?? []).map((spec) => <ChartPanel key={spec.id} spec={spec} />)}
        </Section>
      </div>
    </>
  );
}

/** The clock, its controls and the keyboard. Only this moves the shared time cursor during playback. */
function Player({ direction, children }: { direction: React.RefObject<number>; children: React.ReactNode }) {
  const { duration_s, events, incidents, modes } = useAnalysis().analysis;
  const describe = useCallback((t: number) => modeAt(modes, t) ?? "Mode not logged", [modes]);
  const playing = useTime((s) => s.playing);
  const [speed, setSpeed] = useState(1);
  const [reverse, setReverse] = useState(false);
  const [message, setMessage] = useState("");
  const [full, setFull] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const warnings = useMemo(() => events.filter((e) => e.status === "warning" || e.status === "critical").map((e) => e.t), [events]);

  useEffect(() => { direction.current = reverse ? -1 : 1; }, [direction, reverse]);

  useEffect(() => {
    if (!playing) return;
    let last = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const { cursor, range } = useTime.getState();
      const seconds = Math.min(0.25, Math.max(0, now - last) / 1000); // a hidden tab does not skip ahead
      last = now;
      const { t, ended } = advance(cursor ?? 0, seconds * speed * (reverse ? -1 : 1), duration_s);
      // A zoomed chart turns the page when the cursor reaches its edge.
      const width = range && range[1] - range[0];
      const next = range && (t < range[0] || t > range[1]) ? clampRange(reverse ? [t - width!, t] : [t, t + width!], duration_s) : range;
      useTime.setState({ cursor: t, range: next, playing: !ended });
      if (!ended) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [playing, speed, reverse, duration_s]);

  const toggle = useCallback(() => {
    const { cursor, playing: on, jump } = useTime.getState();
    const t = cursor ?? 0;
    if (!on && !reverse && t >= duration_s) jump(0);
    if (!on && reverse && t <= 0) jump(duration_s);
    useTime.setState({ playing: !on });
  }, [reverse, duration_s]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      const el = e.target as HTMLElement;
      const slider = el instanceof HTMLInputElement && el.type === "range";
      if (!slider && el.closest("input, select, textarea, .maplibregl-map, [role=radiogroup], [role=group] [role=radio]")) return;
      if (e.key === " ") {
        if (el.closest("button, a, summary")) return; // space already presses these
        toggle();
      } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        const { cursor, jump } = useTime.getState();
        jump(Math.min(duration_s, Math.max(0, (cursor ?? 0) + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 10 : 1))));
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [toggle, duration_s]);

  useEffect(() => {
    const change = () => setFull(document.fullscreenElement === box.current);
    document.addEventListener("fullscreenchange", change);
    return () => document.removeEventListener("fullscreenchange", change);
  }, []);

  const toWarning = (by: 1 | -1) => {
    const { cursor, jump } = useTime.getState();
    const now = cursor ?? 0;
    // While playing, "previous" needs a second of slack or it returns to the warning that was just passed.
    const t = by > 0 ? warnings.find((w) => w > now + 0.01) : warnings.findLast((w) => w < now - (playing ? 1 : 0.01));
    if (t !== undefined) jump(t);
    setMessage(t === undefined ? `No warning ${by > 0 ? "after" : "before"} this time.` : `Moved to the warning at ${fmtT(t)}.`);
  };

  const select = "h-9 rounded-sm border border-control bg-card px-2";
  return (
    <div ref={box} className={cn("grid content-start gap-4", full && "overflow-y-auto bg-background p-4")}>
      <div className="grid gap-2 rounded-sm border bg-card p-3">
        <TimeSlider label="Replay time" max={duration_s} describe={describe} className="h-6 w-full accent-primary" />
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={toggle} className="w-24">{playing ? <><Pause />Pause</> : <><Play />Play</>}</Button>
          <Button variant="outline" aria-pressed={reverse} onClick={() => setReverse(!reverse)} className={reverse ? "border-primary bg-raised text-primary" : ""}><Rewind />Reverse{reverse && ": on"}</Button>
          <label className="flex items-center gap-2">Speed
            <select className={select} value={speed} onChange={(e) => setSpeed(+e.target.value)}>
              {SPEEDS.map((s) => <option key={s} value={s}>{s}x</option>)}
            </select>
          </label>
          <Button variant="outline" disabled={!warnings.length} onClick={() => toWarning(-1)}><SkipBack /><span className="sr-only">Previous </span>Warning</Button>
          <Button variant="outline" disabled={!warnings.length} onClick={() => toWarning(1)}><span className="sr-only">Next </span>Warning<SkipForward /></Button>
          {incidents.length > 0 && (
            <select
              className={cn(select, "w-44")} aria-label="Jump to incident" defaultValue=""
              onChange={(e) => { const i = incidents.find((x) => x.id === e.target.value); if (i) useTime.getState().jump(i.t); }}
            >
              <option value="" disabled>Jump to incident</option>
              {incidents.map((i) => <option key={i.id} value={i.id}>{fmtT(i.t)} {i.title}</option>)}
            </select>
          )}
          <Button
            variant="outline" size="icon" className="ml-auto" aria-label={full ? "Leave full screen" : "Full screen"} title={full ? "Leave full screen" : "Full screen"}
            onClick={() => (full ? document.exitFullscreen() : box.current!.requestFullscreen()).catch(() => setMessage("This browser did not allow full screen."))}
          >
            {full ? <Minimize /> : <Maximize />}
          </Button>
        </div>
        <p className="text-muted-foreground">
          Space plays and pauses. Left and right arrows move 1 s, or 10 s with Shift. <span role="status" className="text-foreground">{message}</span>
        </p>
      </div>
      {children}
    </div>
  );
}

function EventList() {
  const { events } = useAnalysis().analysis;
  const cursor = useSlowCursor();
  const list = useRef<HTMLOListElement>(null);
  const shown = useMemo(() => events.filter((e) => isMarker(e) || e.kind === "mode"), [events]);
  const times = useMemo(() => shown.map((e) => e.t), [shown]);
  const current = cursor === null ? -1 : lastAt(times, cursor + 1e-6);

  useEffect(() => {
    const row = list.current?.children[current] as HTMLElement | undefined;
    if (row) list.current!.scrollTop = row.offsetTop - list.current!.clientHeight / 2; // not scrollIntoView, which would move the page
  }, [current]);

  return (
    <Section title="Events">
      {shown.length === 0 ? <p>No mode change, warning or arming event was found in this log.</p> : (
        <ol ref={list} tabIndex={0} aria-label="Events" className="relative max-h-96 divide-y overflow-y-auto rounded-sm border bg-card">
          {shown.map((e, i) => {
            const { icon: Icon, color, label } = STATUS[e.status];
            return (
              <li key={i} aria-current={i === current ? "time" : undefined} className={cn("flex items-baseline gap-3 border-l-4 border-l-transparent px-3 py-2", i === current && "border-l-primary bg-raised")}>
                <TimeButton t={e.t} />
                <span className="min-w-0 break-words">
                  <Icon className={cn("mr-1.5 inline size-4", color)} aria-label={label} />{e.title}
                  {!e.confirmed && <i className="text-muted-foreground"> (inferred)</i>}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </Section>
  );
}
