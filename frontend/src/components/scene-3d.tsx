"use client";

import { useEffect, useRef, useState } from "react";
import { Minus, Plus, RotateCcw, RotateCw, ScanSearch } from "lucide-react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { Button } from "@/components/ui/button";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { Feed } from "@/lib/feed";
import { fmtT, modeRuns, modeSlots, positionAt } from "@/lib/flight";
import { attitudeQuat, localFrame, nearMission, noPosition, vehicleAt } from "@/lib/replay";
import { cssColor, slotVar, useAnalysis, useDark, useTime } from "@/lib/store";
import type { Analysis, Motors } from "@/lib/types";
import { cn } from "@/lib/utils";

const UP = new THREE.Vector3(0, 1, 0);

/** Nose along -z, right side along +x, about two metres across. Drawn from the vehicle type only, not from the real airframe. */
function buildVehicle(type: string | null, motors: Motors): THREE.Group {
  const group = new THREE.Group();
  const body = new THREE.MeshLambertMaterial({ color: "#8fa3b8" });
  const dark = new THREE.MeshLambertMaterial({ color: "#3a4d63" });
  const nose = new THREE.MeshLambertMaterial({ color: "#f47230" });
  const disc = new THREE.MeshLambertMaterial({ color: "#45a5d8", transparent: true, opacity: 0.55, side: THREE.DoubleSide, depthWrite: false });
  const add = (geometry: THREE.BufferGeometry, material: THREE.Material, x = 0, y = 0, z = 0) => {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(x, y, z);
    group.add(mesh);
    return mesh;
  };
  const box = (w: number, h: number, d: number, material: THREE.Material, x = 0, y = 0, z = 0) => add(new THREE.BoxGeometry(w, h, d), material, x, y, z);
  const cone = (radius: number, length: number, z: number) => { add(new THREE.ConeGeometry(radius, length, 16), nose, 0, 0, z).rotation.x = -Math.PI / 2; };
  const rotor = (radius: number, x: number, y: number, z: number) => add(new THREE.CylinderGeometry(radius, radius, 0.03, 24), disc, x, y, z);

  const plane = type === "Fixed-wing" || type === "VTOL";
  if (plane) {
    box(0.22, 0.24, 1.6, body);
    box(2.4, 0.05, 0.36, body, 0, 0.1, -0.1);
    box(0.8, 0.04, 0.22, body, 0, 0.05, 0.75);
    box(0.04, 0.4, 0.26, dark, 0, 0.27, 0.75);
    cone(0.13, 0.3, -0.95);
  } else if (type === "Helicopter") {
    add(new THREE.SphereGeometry(0.28, 20, 14), body).scale.set(1, 1, 1.7);
    box(0.09, 0.09, 1.1, dark, 0, 0.05, 0.9);
    box(0.04, 0.34, 0.16, dark, 0, 0.12, 1.4);
    box(0.06, 0.2, 0.06, dark, 0, 0.35, 0);
    rotor(1.2, 0, 0.46, 0);
    rotor(0.22, 0.07, 0.1, 1.4).rotation.z = Math.PI / 2;
    cone(0.13, 0.22, -0.55);
  } else if (type === "Rover") {
    box(0.7, 0.25, 1.2, body);
    for (const x of [-0.42, 0.42]) for (const z of [-0.4, 0.4]) add(new THREE.CylinderGeometry(0.2, 0.2, 0.14, 20), dark, x, -0.12, z).rotation.z = Math.PI / 2;
    cone(0.12, 0.25, -0.72);
  } else {
    box(0.42, 0.18, 0.56, body);
    cone(0.1, 0.24, -0.4);
  }
  if (motors.layout && !["Helicopter", "Rover"].includes(type ?? "")) {
    const placed = motors.motors.filter((m) => m.x !== null && m.y !== null);
    const gaps = placed.flatMap((a) => placed.map((b) => Math.hypot(a.x! - b.x!, a.y! - b.y!)).filter((d) => d > 0.05));
    const radius = Math.min(0.42, 0.46 * Math.min(...gaps, 1));
    for (const { x, y } of placed) {
      const arm = box(0.07, 0.05, Math.hypot(x!, y!) || 0.01, dark, x! / 2, 0.02, -y! / 2);
      arm.rotation.y = Math.atan2(x!, -y!);
      rotor(radius, x!, 0.12, -y!);
    }
  }
  return group;
}

/** Text in a circle that always faces the camera and keeps its size on screen. */
function label(text: string, fill: string, ink: string): THREE.Sprite {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 64;
  const c = canvas.getContext("2d")!;
  c.fillStyle = fill;
  c.strokeStyle = "#ffffff";
  c.lineWidth = 5;
  c.beginPath();
  c.arc(32, 32, 28, 0, 7);
  c.fill();
  c.stroke();
  c.fillStyle = ink;
  c.font = `bold ${text.length > 2 ? 22 : 32}px B612, sans-serif`;
  c.textAlign = "center";
  c.textBaseline = "middle";
  c.fillText(text, 32, 34);
  const map = new THREE.CanvasTexture(canvas);
  map.colorSpace = THREE.SRGBColorSpace;
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map, sizeAttenuation: false, depthTest: false }));
  sprite.scale.setScalar(0.05);
  sprite.center.set(0.5, -0.35); // above its place, so that it does not hide the vehicle
  return sprite;
}

function buildStage(analysis: Analysis) {
  const { track, modes, events } = analysis;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(cssColor("card"));
  scene.add(new THREE.HemisphereLight("#ffffff", "#8090a0", 2.4));
  const sun = new THREE.DirectionalLight("#ffffff", 1.6);
  sun.position.set(1, 2, 0.6);
  scene.add(sun);

  const origin = track.home ?? track.segments.find((s) => s.length)?.[0] ?? null;
  const local = origin && localFrame(origin);
  const place = (p: { lat: number; lon: number; alt?: number | null }) => {
    const [x, z] = local!(p);
    return new THREE.Vector3(x, p.alt ?? 0, z);
  };

  const box = new THREE.Box3();
  const vertices: number[] = [];
  const colors: number[] = [];
  const shadow: number[] = [];
  let flat = false;
  if (local) {
    const slots = modeSlots(modes);
    const known = track.segments.some((s) => s.some((p) => p.alt !== null));
    flat = !known;
    for (const run of modeRuns(track, modes)) {
      const color = new THREE.Color(cssColor(slotVar(run.mode ? slots.get(run.mode) : undefined)));
      for (let i = 1; i < run.points.length; i++) {
        const [a, b] = [run.points[i - 1], run.points[i]];
        const [va, vb] = [place(a), place(b)];
        box.expandByPoint(va).expandByPoint(vb);
        shadow.push(va.x, 0, va.z, vb.x, 0, vb.z);
        if (known && (a.alt === null || b.alt === null)) continue; // no height, so no line in the air
        vertices.push(...va, ...vb);
        colors.push(color.r, color.g, color.b, color.r, color.g, color.b);
      }
    }
  }
  if (box.isEmpty()) box.set(new THREE.Vector3(-3, 0, -3), new THREE.Vector3(3, 0, 3));
  const size = box.getSize(new THREE.Vector3());
  const extent = Math.max(size.x, size.y, size.z, 10);

  if (vertices.length) {
    const geometry = new LineSegmentsGeometry();
    geometry.setPositions(vertices);
    geometry.setColors(colors);
    scene.add(new LineSegments2(geometry, new LineMaterial({ vertexColors: true, linewidth: 3 })));
  }
  if (shadow.length && !flat) {
    const geometry = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(shadow, 3));
    scene.add(new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ color: cssColor("control"), transparent: true, opacity: 0.6 })));
  }

  // Squares of 1, 2 or 5 times a power of ten, about a tenth of the flight across.
  const raw = extent / 10;
  const power = 10 ** Math.floor(Math.log10(raw));
  const cell = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= raw)!;
  const cells = 2 * Math.ceil((Math.max(size.x, size.z) * 0.75) / cell + 2);
  const centre = box.getCenter(new THREE.Vector3());
  const grid = new THREE.GridHelper(cells * cell, cells, cssColor("control"), cssColor("border"));
  grid.position.set(Math.round(centre.x / cell) * cell, 0, Math.round(centre.z / cell) * cell);
  scene.add(grid);

  const mark = (text: string, fill: string, ink: string, at: THREE.Vector3) => {
    const s = label(text, fill, ink);
    s.position.copy(at);
    scene.add(s);
  };
  mark("N", cssColor("card"), cssColor("foreground"), new THREE.Vector3(grid.position.x, 0, grid.position.z - (cells / 2 + 0.4) * cell));
  if (local) {
    // ponytail: the first 300 of each kind, which is more than can be told apart on screen
    for (const w of nearMission(track).items.slice(0, 300)) mark(String(w.seq), "#ffffff", "#10233a", place({ lat: w.lat, lon: w.lon }));
    for (const e of events.filter((e) => e.status === "warning" || e.status === "critical").slice(0, 300)) {
      const p = positionAt(track, e.t);
      if (p) mark("!", e.status === "critical" ? "#b3261e" : "#fbb315", e.status === "critical" ? "#ffffff" : "#000000", place(p));
    }
    const on = (p: { t: number; lat: number; lon: number }) => place({ ...p, alt: positionAt(track, p.t)?.alt ?? 0 });
    if (track.home) mark("H", "#10233a", "#ffffff", place(track.home));
    if (track.takeoff) mark("T", "#10233a", "#ffffff", on(track.takeoff));
    if (track.landing) mark("L", "#10233a", "#ffffff", on(track.landing));
  }
  return { scene, place: local && place, centre, extent, cell, flat };
}

export default function Scene3D({ feed, className }: { feed: Feed; className?: string }) {
  const { analysis } = useAnalysis();
  const dark = useDark();
  const host = useRef<HTMLDivElement>(null);
  const position = useRef<HTMLParagraphElement>(null);
  const attitude = useRef<HTMLParagraphElement>(null);
  const [view, setView] = useState<"chase" | "free">("free");
  const chase = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<{ cell: number; flat: boolean } | null>(null);
  const act = useRef<{ zoom: (f: number) => void; turn: (rad: number) => void; reset: () => void } | null>(null);

  useEffect(() => {
    const el = host.current!;
    const [where, how] = [position.current!, attitude.current!]; // the refs are cleared before this effect ends
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, logarithmicDepthBuffer: true });
    } catch {
      setError("This browser cannot show 3D graphics (WebGL is not available). The instruments, charts and events still work.");
      return;
    }
    setError(null);
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    const canvas = renderer.domElement;
    canvas.className = "block size-full";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "3D view of the flight path and the vehicle at the time cursor. The instruments give the same values as text.");
    el.append(canvas);

    const { scene, place, centre, extent, cell, flat } = buildStage(analysis);
    setInfo({ cell, flat });
    const camera = new THREE.PerspectiveCamera(50, 1, 0.05, extent * 50 + 1000);
    const controls = new OrbitControls(camera, canvas);
    controls.maxDistance = extent * 6;
    controls.minDistance = 2;
    controls.enableZoom = false;
    canvas.style.touchAction = "pan-y"; // the page still scrolls when a finger moves up or down here
    // The wheel scrolls the page, and zooms only with Ctrl, like the map.
    const wheel = (e: WheelEvent) => { controls.enableZoom = e.ctrlKey || e.metaKey; };
    el.addEventListener("wheel", wheel, { capture: true, passive: true });
    const pinch = (e: PointerEvent) => { if (e.pointerType === "touch") controls.enableZoom = true; };
    el.addEventListener("pointerdown", pinch, { capture: true });

    const vehicle = new THREE.Group(); // position and size
    const model = buildVehicle(analysis.source.vehicle_type, analysis.motors); // attitude
    const ball = new THREE.Mesh(new THREE.SphereGeometry(0.45, 20, 14), new THREE.MeshLambertMaterial({ color: "#8fa3b8" }));
    vehicle.add(model, ball);
    const materials = new Set([model, ball].flatMap((o) => {
      const found: THREE.Material[] = [];
      o.traverse((c) => { if (c instanceof THREE.Mesh) found.push(c.material); });
      return found;
    }));
    const drop = new THREE.Line(
      new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(new Float32Array(6), 3)),
      new THREE.LineBasicMaterial({ color: cssColor("foreground") }),
    );
    drop.frustumCulled = false;
    scene.add(vehicle, drop);

    let yaw: number | null = null; // heading the chase camera is behind
    let following = false;
    const at = new THREE.Vector3();
    const offset = new THREE.Vector3();

    const draw = () => {
      queued = 0;
      const t = useTime.getState().cursor ?? 0;
      const held = vehicleAt(analysis.track, t);
      const a = feed.attitude(t);
      where.textContent = place ? noPosition(held?.since, fmtT) || (held?.p.alt === null && !flat ? "Altitude not recorded here, drawn on the grid" : "")
        : "This log has no GPS positions. Only the attitude is shown.";
      how.textContent = a === null ? "Attitude not recorded, so the vehicle is drawn as a ball" : a === undefined ? "Loading attitude" : "";
      for (const p of [where, how]) p.hidden = !p.textContent;

      vehicle.visible = !place || !!held;
      if (held && place) at.copy(place(held.p));
      else at.set(0, place ? 0 : 1.5, 0);
      vehicle.position.copy(at);
      model.visible = !!a;
      ball.visible = !a;
      if (a) model.quaternion.set(...attitudeQuat(...a));
      const stale = !!place && held?.since !== null;
      for (const m of materials) {
        m.userData.opacity ??= m.opacity;
        m.transparent = stale || m.userData.opacity < 1;
        m.opacity = stale ? 0.35 : m.userData.opacity;
      }

      if (chase.current && vehicle.visible) {
        const heading = a ? a[2] : yaw;
        if (!following) offset.set(0, 2.6, 7).applyAxisAngle(UP, -((heading ?? 0) * Math.PI) / 180);
        else {
          offset.copy(camera.position).sub(controls.target);
          if (heading !== null && yaw !== null) offset.applyAxisAngle(UP, -((heading - yaw) * Math.PI) / 180);
        }
        yaw = heading;
        following = true;
        controls.target.copy(at);
        camera.position.copy(at).add(offset);
      } else following = false;
      controls.update();
      // Never smaller than a few percent of the view, so that it can be found from far away.
      vehicle.scale.setScalar(Math.max(1, camera.position.distanceTo(at) * 0.035));

      const line = drop.geometry.getAttribute("position") as THREE.BufferAttribute;
      line.setXYZ(0, at.x, at.y, at.z);
      line.setXYZ(1, at.x, 0, at.z);
      line.needsUpdate = true;
      drop.visible = !!held && !!place && held.p.alt !== null;
      renderer.render(scene, camera);
    };
    let queued = 0;
    const request = () => { queued ||= requestAnimationFrame(draw); };

    const reset = () => {
      following = false;
      if (!chase.current) {
        controls.target.copy(centre);
        camera.position.set(centre.x + extent * 0.5, centre.y + extent * 0.65, centre.z + extent * 0.95);
      }
      request();
    };
    const move = (change: (v: THREE.Vector3) => void) => {
      offset.copy(camera.position).sub(controls.target);
      change(offset);
      offset.clampLength(controls.minDistance, controls.maxDistance);
      camera.position.copy(controls.target).add(offset);
      request();
    };
    act.current = { reset, zoom: (f) => move((v) => v.multiplyScalar(f)), turn: (r) => move((v) => v.applyAxisAngle(UP, r)) };
    reset();

    controls.addEventListener("change", request);
    const unsubscribe = useTime.subscribe(request);
    const resize = new ResizeObserver(() => {
      renderer.setSize(el.clientWidth, el.clientHeight, false);
      camera.aspect = el.clientWidth / Math.max(1, el.clientHeight);
      camera.updateProjectionMatrix();
      draw(); // at once: resizing clears the canvas
    });
    resize.observe(el);
    const lost = (e: Event) => { e.preventDefault(); setError("The browser stopped the 3D graphics. Reload the page to start them again."); };
    canvas.addEventListener("webglcontextlost", lost);

    return () => {
      cancelAnimationFrame(queued);
      unsubscribe();
      resize.disconnect();
      controls.dispose();
      el.removeEventListener("wheel", wheel, { capture: true });
      el.removeEventListener("pointerdown", pinch, { capture: true });
      canvas.removeEventListener("webglcontextlost", lost);
      scene.traverse((o) => {
        const { geometry, material } = o as Partial<THREE.Mesh>;
        geometry?.dispose();
        for (const m of [material ?? []].flat()) {
          (m as THREE.SpriteMaterial).map?.dispose();
          m.dispose();
        }
      });
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
      act.current = null;
    };
  }, [analysis, dark, feed]);

  const buttons = [
    ["Zoom in", Plus, () => act.current?.zoom(0.7)],
    ["Zoom out", Minus, () => act.current?.zoom(1.4)],
    ["Turn camera left", RotateCw, () => act.current?.turn(-0.4)],
    ["Turn camera right", RotateCcw, () => act.current?.turn(0.4)],
    ["Reset camera", ScanSearch, () => act.current?.reset()],
  ] as const;
  const note = "rounded-sm border border-control bg-card px-2 py-1 font-bold";

  return (
    <div className="grid content-start gap-2">
      <div className="relative">
        <div ref={host} className={cn("h-[55vh] min-h-72 overflow-hidden rounded-sm border bg-card", className)}>
          {error && <p role="alert" className="grid h-full place-items-center p-6 text-center">{error}</p>}
        </div>
        <div className="pointer-events-none absolute top-2 left-2 grid justify-items-start gap-1 pr-2">
          <p ref={position} hidden className={note} />
          <p ref={attitude} hidden className={note} />
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <ToggleGroup
          type="single" value={view} aria-label="Camera"
          onValueChange={(v) => {
            if (!v) return;
            setView(v as typeof view);
            chase.current = v === "chase";
            act.current?.reset();
          }}
        >
          <ToggleGroupItem value="free">Free camera</ToggleGroupItem>
          <ToggleGroupItem value="chase">Chase</ToggleGroupItem>
        </ToggleGroup>
        {buttons.map(([name, Icon, run]) => (
          <Button key={name} variant="outline" size="icon" aria-label={name} title={name} onClick={run}><Icon /></Button>
        ))}
      </div>
      <p className="text-muted-foreground">
        Drag to turn, Ctrl and wheel to zoom.
        {info && ` Grid squares are ${info.cell} m.`} The grid is at home altitude, not the real terrain. The vehicle is a simple model, not to scale.
        {info?.flat && " Altitude was not recorded, so the path is drawn on the grid."}
        {nearMission(analysis.track).items.length > 0 && " Mission items are drawn on the grid, because their altitude reference is not known."}
        {["Multicopter", "VTOL"].includes(analysis.source.vehicle_type ?? "") && !analysis.motors.layout && " The motor layout is not verified, so no arms are drawn."}
      </p>
    </div>
  );
}

